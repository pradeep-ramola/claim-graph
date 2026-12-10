import json
import logging
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, date, datetime
from threading import RLock
from typing import Literal
from uuid import UUID, uuid4

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .engine import investigate
from .guards import claim_scope_problem
from .intake import preview
from .logs import configure_logging
from .migrate import refresh, stale
from .models import InvestigationRequest, Report
from .providers import LiveProvider, ProviderError
from .storage import Store
from .workflow import workflow_graph

# A repository-local .env is a development convenience only. Environment values
# supplied by the shell or deployment keep precedence and provider keys never go
# to the browser.
load_dotenv(override=False)
logger = logging.getLogger("claimgraph")
TERMINAL = ("complete", "failed", "cancelled")


class JobRegistry:
    """Investigation progress, kept in memory and saved to SQLite so a restart never loses a job."""

    def __init__(self, store: Store | None = None, capacity: int = 50):
        self.capacity = capacity
        self.store = store
        self.lock = RLock()
        self.jobs: dict[str, dict] = {}
        self._saved: dict[str, float] = {}

    def _now(self):
        return datetime.now(UTC).isoformat()

    def _save(self, identifier: str, force: bool = False):
        """Persist a snapshot; progress updates are throttled to one write per second."""
        if self.store is None:
            return
        if not force and time.monotonic() - self._saved.get(identifier, 0) < 1.0:
            return
        self._saved[identifier] = time.monotonic()
        try:
            self.store.save_job(self.jobs[identifier])
        except Exception:  # progress must never fail because the database is busy
            logger.warning("Could not save job progress", extra={"fields": {"job": identifier}})

    @staticmethod
    def public(job: dict) -> dict:
        """A job as clients see it: everything but the stored request."""
        return {key: value for key, value in deepcopy(job).items() if key != "request"}

    def create(self, identifier: str, claim: str, request: dict | None = None):
        with self.lock:
            if len(self.jobs) >= self.capacity:
                finished = [key for key, value in self.jobs.items() if value["status"] in TERMINAL]
                if finished:
                    self.jobs.pop(finished[0], None)
            self.jobs[identifier] = {
                "id": identifier,
                "claim": claim,
                "status": "queued",
                "created_at": self._now(),
                "updated_at": self._now(),
                "events": [],
                "sources": [],
                "edges": [],
                "report": None,
                "report_id": None,
                "error": None,
                "cancel_requested": False,
                # Kept so the job can start again if the server restarts before it finishes.
                "request": request,
                "resumed": 0,
            }
            self._save(identifier, force=True)
            return self.public(self.jobs[identifier])

    def resume(self, job: dict):
        """Take back a job the server was running when it stopped; it starts again from the beginning."""
        with self.lock:
            self.jobs[job["id"]] = {**job, "status": "queued", "updated_at": self._now(), "events": [],
                                    "sources": [], "edges": [], "error": None, "cancel_requested": False,
                                    "resumed": int(job.get("resumed") or 0) + 1}
            self._save(job["id"], force=True)

    def running(self, identifier: str):
        with self.lock:
            self.jobs[identifier]["status"] = "running"
            self.jobs[identifier]["updated_at"] = self._now()
            self._save(identifier, force=True)

    def progress(self, identifier: str, event, sources, edges):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "running"
            job["updated_at"] = self._now()
            job["events"] = [*job["events"], event.model_dump(mode="json")][-200:]
            job["sources"] = [{
                "id": source.id,
                "title": source.title,
                "url": str(source.url),
                "published_at": source.published_at.isoformat() if source.published_at else None,
                "source_kind": source.source_kind.value,
                "claim_stance": source.claim_stance,
            } for source in sources]
            job["edges"] = [edge.model_dump(mode="json") for edge in edges]
            self._save(identifier)

    def complete(self, identifier: str, report: Report):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "complete"
            job["updated_at"] = self._now()
            job["report"] = report.model_dump(mode="json")
            job["report_id"] = report.id
            self._save(identifier, force=True)

    def fail(self, identifier: str, message: str):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "failed"
            job["updated_at"] = self._now()
            job["error"] = message
            self._save(identifier, force=True)

    def cancelled_empty(self, identifier: str):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "cancelled"
            job["updated_at"] = self._now()
            job["error"] = "Cancelled before any relevant source was found."
            self._save(identifier, force=True)

    def cancel(self, identifier: str):
        with self.lock:
            job = self.jobs.get(identifier)
            if job is None:
                return None
            if job["status"] not in TERMINAL:
                job["cancel_requested"] = True
                job["updated_at"] = self._now()
                self._save(identifier, force=True)
            return self.public(job)

    def cancel_requested(self, identifier: str) -> bool:
        with self.lock:
            job = self.jobs.get(identifier)
            return bool(job and job.get("cancel_requested"))

    def get(self, identifier: str):
        with self.lock:
            job = self.jobs.get(identifier)
            if job is not None:
                return self.public(job)
        if self.store is None:
            return None
        job = self.store.get_job(identifier)
        if job:
            job.pop("request", None)
        if job and job.get("report_id") and job.get("status") == "complete":
            report = self.store.get(job["report_id"])
            job["report"] = report.model_dump(mode="json") if report else None
        return job


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    app.state.store = Store(os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    resumable = []
    for job in app.state.store.resumable_jobs():
        try:
            resumable.append((job, InvestigationRequest.model_validate(job["request"])))
        except ValueError:
            continue  # saved by an older version that no longer validates; marked failed below
    interrupted = app.state.store.interrupt_jobs(keep={job["id"] for job, _ in resumable})
    if interrupted:
        logger.warning("Marked investigations interrupted by a restart as failed",
                       extra={"fields": {"jobs": interrupted}})
    app.state.jobs = JobRegistry(app.state.store)
    app.state.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="claimgraph-job")
    for job, payload in resumable:
        app.state.jobs.resume(job)
        app.state.executor.submit(execute_job, app, job["id"], payload)
    if resumable:
        logger.warning("Started investigations again after a restart", extra={"fields": {"jobs": len(resumable)}})
    try:
        yield
    finally:
        app.state.executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="ClaimGraph API", version="0.2.0", lifespan=lifespan,
              description="Evidence-backed source lineage. No truth verdict. Live mode requires configured providers.")



@app.exception_handler(RequestValidationError)
async def refused(request: Request, error: RequestValidationError):
    """Every request refused by validation, including a hard limit such as a private seed link, is logged."""
    reasons = [str(item.get("msg", ""))[:300] for item in error.errors()][:5]
    logger.warning("Request refused", extra={"fields": {"path": request.url.path, "reasons": reasons}})
    return await request_validation_exception_handler(request, error)


cors_origins = [origin.strip() for origin in os.environ.get(
    "CLAIMGRAPH_CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173"
).split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


def authorize(authorization: str | None = Header(default=None)):
    token = os.environ.get("CLAIMGRAPH_TOKEN")
    if token and not secrets.compare_digest(authorization or "", "Bearer " + token):
        raise HTTPException(401, "Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})


class ReviewIn(BaseModel):
    """A person's judgement of one link in a report. It never changes the report."""
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=20)
    target: str = Field(min_length=1, max_length=20)
    verdict: Literal["correct", "incorrect", "unsure"]
    label: Literal["independent", "dependent", "update", "contradiction", "unclear", "no_link"] | None = None
    note: str = Field(default="", max_length=500)
    reviewer: str = Field(default="", max_length=80)


class ClaimReviewIn(BaseModel):
    """A person's judgement of one claim check. It never changes the report."""
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)
    # Is the page about the claim? If so, does it report it as stated, dispute it, or only mention it?
    about: Literal["yes", "no", "unsure"]
    position: Literal["supports", "disputes", "neutral"] | None = None
    note: str = Field(default="", max_length=500)
    reviewer: str = Field(default="", max_length=80)


class ClaimPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(min_length=1, max_length=1500)
    context: str = Field(default="", max_length=2000)
    approximate_date: date | None = None


def log_finished(report: Report, started: float, job: str | None = None):
    logger.info("Investigation finished", extra={"fields": {
        "job": job, "report": report.id, "mode": report.mode, "stop": report.stop_reason,
        "sources": len(report.sources), "edges": len(report.edges), "seconds": round(time.monotonic() - started, 1),
        "usage": report.usage}})


@app.get("/health")
def health():
    return {"status": "ok", "live_configured": all(os.environ.get(k) for k in
            ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "TAVILY_API_KEY"))}


@app.get("/v1/workflow")
def workflow():
    return workflow_graph()


def refuse_out_of_scope(payload: InvestigationRequest) -> None:
    """Designed refusal: a question or a request to the assistant is not a claim (guards.claim_scope_problem).

    Raised as a validation error, so it is answered with HTTP 422 and logged by `refused` like every other
    refusal, before a job is created or any provider is called.
    """
    if problem := claim_scope_problem(payload.claim):
        raise RequestValidationError([{"type": "value_error", "loc": ("body", "claim"),
                                       "msg": f"Value error, Refused: {problem}", "input": payload.claim}])


@app.post("/v1/claim-preview", dependencies=[Depends(authorize)])
def claim_preview(payload: ClaimPreviewIn, request: Request):
    """What ClaimGraph will look for, warnings about the wording, and earlier runs of the same claim."""
    result = preview(payload.claim, payload.context, payload.approximate_date)
    result["previous"] = request.app.state.store.find_by_claim(payload.claim)
    return result


@app.post("/v1/investigations", response_model=Report, status_code=201, dependencies=[Depends(authorize)])
def create(payload: InvestigationRequest, request: Request):
    refuse_out_of_scope(payload)
    started = time.monotonic()
    try:
        provider = LiveProvider() if payload.mode == "live" else None
        report = investigate(payload, provider)
    except ProviderError as error:
        raise HTTPException(503, str(error)) from None
    request.app.state.store.save(report)
    log_finished(report, started)
    return report


def execute_job(app: FastAPI, identifier: str, payload: InvestigationRequest):
    jobs: JobRegistry = app.state.jobs
    jobs.running(identifier)
    started = time.monotonic()
    logger.info("Investigation started", extra={"fields": {"job": identifier, "mode": payload.mode}})
    try:
        provider = LiveProvider() if payload.mode == "live" else None
        report = investigate(
            payload,
            provider,
            progress_callback=lambda event, sources, edges: jobs.progress(identifier, event, sources, edges),
            cancel_check=lambda: jobs.cancel_requested(identifier),
        )
        if report.stop_reason == "cancelled" and not report.sources:
            jobs.cancelled_empty(identifier)
            logger.info("Investigation cancelled before any source", extra={"fields": {"job": identifier}})
            return
        app.state.store.save(report)
        jobs.complete(identifier, report)
        log_finished(report, started, identifier)
    except ProviderError as error:
        logger.warning("Investigation failed at a provider", extra={"fields": {"job": identifier, "reason": str(error)}})
        jobs.fail(identifier, str(error))
    except Exception:
        logger.exception("Investigation failed unexpectedly", extra={"fields": {"job": identifier}})
        jobs.fail(identifier, "The investigation failed unexpectedly; provider details were redacted.")


@app.post("/v1/investigation-jobs", status_code=202, dependencies=[Depends(authorize)])
def create_job(payload: InvestigationRequest, request: Request):
    refuse_out_of_scope(payload)
    identifier = str(uuid4())
    snapshot = request.app.state.jobs.create(identifier, payload.claim, payload.model_dump(mode="json"))
    request.app.state.executor.submit(execute_job, request.app, identifier, payload)
    return snapshot


@app.get("/v1/investigation-jobs/{identifier}", dependencies=[Depends(authorize)])
def get_job(identifier: UUID, request: Request):
    job = request.app.state.jobs.get(str(identifier))
    if job is None:
        raise HTTPException(404, "Investigation job not found")
    return job


@app.post("/v1/investigation-jobs/{identifier}/cancel", dependencies=[Depends(authorize)])
def cancel_job(identifier: UUID, request: Request, response: Response):
    """Ask a running investigation to stop; it finalizes and saves what it has found so far."""
    job = request.app.state.jobs.cancel(str(identifier))
    if job is None:
        raise HTTPException(404, "Investigation job not found")
    response.status_code = 200 if job["status"] in TERMINAL else 202
    return job


@app.get("/v1/investigation-jobs/{identifier}/events", dependencies=[Depends(authorize)])
def job_events(identifier: UUID, request: Request):
    """Server-sent events: one job snapshot whenever it changes, ending when the job finishes."""
    jobs: JobRegistry = request.app.state.jobs
    key = str(identifier)
    if jobs.get(key) is None:
        raise HTTPException(404, "Investigation job not found")

    def stream():
        last, quiet = None, 0.0
        while True:
            job = jobs.get(key)
            if job is None:
                return
            stamp = (job["updated_at"], job["status"], len(job["events"]), job.get("cancel_requested"))
            if stamp != last:
                last, quiet = stamp, 0.0
                yield f"data: {json.dumps(job)}\n\n"
            if job["status"] in TERMINAL:
                return
            time.sleep(0.3)
            quiet += 0.3
            if quiet >= 15:
                quiet = 0.0
                yield ": keep-alive\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/v1/investigations", dependencies=[Depends(authorize)])
def listing(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": request.app.state.store.list(limit, offset), "limit": limit, "offset": offset}


def find(identifier: UUID, request: Request):
    report = request.app.state.store.get(str(identifier))
    if report is None:
        raise HTTPException(404, "Investigation not found")
    # Reports saved by an older analysis are re-analysed in memory from their stored
    # article text, so history gains every current layer. Reading never writes to the
    # database or calls a model; `python -m claimgraph.migrate` stores the result.
    return refresh(report) if stale(report) else report


@app.get("/v1/investigations/{identifier}", response_model=Report, dependencies=[Depends(authorize)])
def get(identifier: UUID, request: Request):
    return find(identifier, request)


@app.delete("/v1/investigations/{identifier}", status_code=204, dependencies=[Depends(authorize)])
def delete(identifier: UUID, request: Request):
    """Delete a saved report and the reviews of it."""
    if not request.app.state.store.delete(str(identifier)):
        raise HTTPException(404, "Investigation not found")
    logger.info("Report deleted", extra={"fields": {"report": str(identifier)}})
    return Response(status_code=204)


@app.get("/v1/investigations/{identifier}/reviews", dependencies=[Depends(authorize)])
def list_reviews(identifier: UUID, request: Request):
    find(identifier, request)
    return {"items": request.app.state.store.reviews(str(identifier))}


@app.post("/v1/investigations/{identifier}/reviews", status_code=201, dependencies=[Depends(authorize)])
def add_review(identifier: UUID, payload: ReviewIn, request: Request):
    """Record a person's judgement of one link; the report itself is never changed."""
    report = find(identifier, request)
    known = {source.id for source in report.sources} | {upstream.id for upstream in report.upstreams}
    if payload.source not in known or payload.target not in known:
        raise HTTPException(422, "Both ends of a reviewed link must be sources in this report")
    return request.app.state.store.add_review(str(identifier), payload.model_dump())


@app.get("/v1/investigations/{identifier}/claim-reviews", dependencies=[Depends(authorize)])
def list_claim_reviews(identifier: UUID, request: Request):
    find(identifier, request)
    return {"items": request.app.state.store.claim_reviews(str(identifier))}


@app.post("/v1/investigations/{identifier}/claim-reviews", status_code=201, dependencies=[Depends(authorize)])
def add_claim_review(identifier: UUID, payload: ClaimReviewIn, request: Request):
    """Record whether a kept or left-out page is really about the claim; the report itself is never changed."""
    report = find(identifier, request)
    kept = {str(source.url): source for source in report.sources}
    left_out = {str(item.url): item for item in report.discarded_sources}
    if payload.url in kept:
        source = kept[payload.url]
        title, position = source.title, source.claim_position
        predicted = "no" if source.claim_stance in ("related", "unrelated") else "yes"
    elif payload.url in left_out:
        title, predicted, position = left_out[payload.url].title, "no", None
    else:
        raise HTTPException(422, "The reviewed page must be a source or a left-out result of this report")
    if payload.position and payload.about != "yes":
        raise HTTPException(422, "Only a page about the claim can report or dispute it")
    return request.app.state.store.add_claim_review(str(identifier), {
        **payload.model_dump(), "title": title, "claim": report.claim,
        "predicted_about": predicted, "predicted_position": position})


@app.get("/v1/investigations/{identifier}/graph", dependencies=[Depends(authorize)])
def graph(identifier: UUID, request: Request):
    report = find(identifier, request)
    membership = {source_id: lineage for lineage in report.lineages for source_id in lineage.source_ids}
    return {"nodes": [{
                "id": source.id,
                "label": source.title,
                "url": str(source.url),
                "lineage_id": membership[source.id].id if source.id in membership else None,
                "lineage_name": membership[source.id].name if source.id in membership else None,
            } for source in report.sources],
            "edges": [e.model_dump(mode="json") for e in report.edges],
            "lineages": [lineage.model_dump(mode="json") for lineage in report.lineages],
            # Links between the sources' statements of the claim, beyond classified edges.
            "upstreams": [u.model_dump(mode="json") for u in report.upstreams],
            "connections": [c.model_dump(mode="json") for c in report.connections],
            "trails": [t.model_dump(mode="json") for t in report.trails],
            "statements": [s.model_dump(mode="json") for s in report.statements],
            "differences": [d.model_dump(mode="json") for d in report.differences],
            # Edges run from the earlier (or first observed) source to the later one; a dependency
            # runs from the source relied upon to the one that relies on it.
            "direction": "earlier_or_relied_upon_source_to_later_or_relying_source"}
