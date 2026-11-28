import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC, datetime
from threading import RLock
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from .engine import build_answer, investigate
from .signals import ANALYSIS_VERSION, analyze, assess_stances, earliest_on_claim, infer_published_at
from .models import InvestigationRequest, Report
from .providers import LiveProvider, ProviderError
from .storage import Store
from .workflow import workflow_graph


# A repository-local .env is a development convenience only. Environment values
# supplied by the shell or deployment keep precedence and provider keys never go
# to the browser.
load_dotenv(override=False)


class JobRegistry:
    """Small process-local progress registry for the interactive prototype."""

    def __init__(self, capacity: int = 50):
        self.capacity = capacity
        self.lock = RLock()
        self.jobs: dict[str, dict] = {}

    def create(self, identifier: str, claim: str):
        with self.lock:
            if len(self.jobs) >= self.capacity:
                completed = [key for key, value in self.jobs.items() if value["status"] in ("complete", "failed")]
                if completed:
                    self.jobs.pop(completed[0], None)
            self.jobs[identifier] = {
                "id": identifier,
                "claim": claim,
                "status": "queued",
                "created_at": datetime.now(UTC).isoformat(),
                "updated_at": datetime.now(UTC).isoformat(),
                "events": [],
                "sources": [],
                "edges": [],
                "report": None,
                "error": None,
            }
            return deepcopy(self.jobs[identifier])

    def running(self, identifier: str):
        with self.lock:
            self.jobs[identifier]["status"] = "running"
            self.jobs[identifier]["updated_at"] = datetime.now(UTC).isoformat()

    def progress(self, identifier: str, event, sources, edges):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "running"
            job["updated_at"] = datetime.now(UTC).isoformat()
            job["events"] = [*job["events"], event.model_dump(mode="json")][-200:]
            job["sources"] = [{
                "id": source.id,
                "title": source.title,
                "url": str(source.url),
                "published_at": source.published_at.isoformat() if source.published_at else None,
                "source_kind": source.source_kind.value,
            } for source in sources]
            job["edges"] = [edge.model_dump(mode="json") for edge in edges]

    def complete(self, identifier: str, report: Report):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "complete"
            job["updated_at"] = datetime.now(UTC).isoformat()
            job["report"] = report.model_dump(mode="json")

    def fail(self, identifier: str, message: str):
        with self.lock:
            job = self.jobs[identifier]
            job["status"] = "failed"
            job["updated_at"] = datetime.now(UTC).isoformat()
            job["error"] = message

    def get(self, identifier: str):
        with self.lock:
            job = self.jobs.get(identifier)
            return deepcopy(job) if job else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = Store(os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    app.state.jobs = JobRegistry()
    app.state.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="claimgraph-job")
    try:
        yield
    finally:
        app.state.executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="ClaimGraph API", version="0.1.0", lifespan=lifespan,
              description="Evidence-backed source lineage. No truth verdict. Live mode requires configured providers.")

cors_origins = [origin.strip() for origin in os.environ.get(
    "CLAIMGRAPH_CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173"
).split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


def authorize(authorization: str | None = Header(default=None)):
    token = os.environ.get("CLAIMGRAPH_TOKEN")
    if token and not secrets.compare_digest(authorization or "", "Bearer " + token):
        raise HTTPException(401, "Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})


@app.get("/health")
def health():
    return {"status": "ok", "live_configured": all(os.environ.get(k) for k in
            ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL", "TAVILY_API_KEY"))}


@app.get("/v1/workflow")
def workflow():
    return workflow_graph()


@app.post("/v1/investigations", response_model=Report, status_code=201, dependencies=[Depends(authorize)])
def create(payload: InvestigationRequest, request: Request):
    try:
        provider = LiveProvider() if payload.mode == "live" else None
        report = investigate(payload, provider)
    except ProviderError as error:
        raise HTTPException(503, str(error)) from None
    request.app.state.store.save(report)
    return report


def execute_job(app: FastAPI, identifier: str, payload: InvestigationRequest):
    app.state.jobs.running(identifier)
    try:
        provider = LiveProvider() if payload.mode == "live" else None
        report = investigate(
            payload,
            provider,
            progress_callback=lambda event, sources, edges: app.state.jobs.progress(
                identifier, event, sources, edges
            ),
        )
        app.state.store.save(report)
        app.state.jobs.complete(identifier, report)
    except ProviderError as error:
        app.state.jobs.fail(identifier, str(error))
    except Exception:
        app.state.jobs.fail(identifier, "The investigation failed unexpectedly; provider details were redacted.")


@app.post("/v1/investigation-jobs", status_code=202, dependencies=[Depends(authorize)])
def create_job(payload: InvestigationRequest, request: Request):
    identifier = str(uuid4())
    snapshot = request.app.state.jobs.create(identifier, payload.claim)
    request.app.state.executor.submit(execute_job, request.app, identifier, payload)
    return snapshot


@app.get("/v1/investigation-jobs/{identifier}", dependencies=[Depends(authorize)])
def get_job(identifier: UUID, request: Request):
    job = request.app.state.jobs.get(str(identifier))
    if job is None:
        raise HTTPException(404, "Investigation job not found")
    return job


@app.get("/v1/investigations", dependencies=[Depends(authorize)])
def listing(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": request.app.state.store.list(limit, offset), "limit": limit, "offset": offset}


def find(identifier: UUID, request: Request):
    report = request.app.state.store.get(str(identifier))
    if report is None:
        raise HTTPException(404, "Investigation not found")
    # Older saved reports predate the claim-facing answer field. Derive the
    # same exact-quote summary at read time so history remains useful.
    if not report.answer.evidence:
        report.answer = build_answer(
            report.claim, report.sources, report.edges, report.finding.sensitive_claim
        )
    # Reports saved by an older analysis are re-analysed at read time from their
    # stored article text, so history gains the same graph layers (signals,
    # trails, claim statements, figure differences). Live reports saved before
    # the claim check get it once. The refreshed report is stored.
    needs_stance = report.mode == "live" and any(s.claim_stance is None for s in report.sources)
    stale = not report.brief.headline or report.analysis_version < ANALYSIS_VERSION
    if report.sources and (stale or needs_stance):
        if needs_stance:
            try:
                provider = LiveProvider()
            except ProviderError:
                provider = None
            assess_stances(report.claim, report.sources, provider)
        for source in report.sources:
            if not source.published_at:
                inferred, basis = infer_published_at(source.url, source.text)
                if inferred:
                    source.published_at, source.date_basis = inferred, basis
        report.earliest_available = earliest_on_claim(report.sources)
        analysis = analyze(report.claim, report.sources, report.edges, report.warnings)
        report.connections, report.upstreams, report.trails = analysis.connections, analysis.upstreams, analysis.trails
        report.brief, report.statements, report.differences = analysis.brief, analysis.statements, analysis.differences
        report.analysis_version = ANALYSIS_VERSION
        try:
            request.app.state.store.update(report)
        except Exception:  # serving the enriched report matters more than caching it
            pass
    return report


@app.get("/v1/investigations/{identifier}", response_model=Report, dependencies=[Depends(authorize)])
def get(identifier: UUID, request: Request):
    return find(identifier, request)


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
            "direction": "earlier_or_first_observed_source_to_later_or_next_observed_source"}
