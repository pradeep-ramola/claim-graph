import os
import secrets
from contextlib import asynccontextmanager
from uuid import UUID

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from .engine import investigate
from .models import InvestigationRequest, Report
from .providers import LiveProvider, ProviderError
from .storage import Store
from .workflow import workflow_graph


# A repository-local .env is a development convenience only. Environment values
# supplied by the shell or deployment keep precedence and provider keys never go
# to the browser.
load_dotenv(override=False)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = Store(os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    yield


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


@app.get("/v1/investigations", dependencies=[Depends(authorize)])
def listing(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
    return {"items": request.app.state.store.list(limit, offset), "limit": limit, "offset": offset}


def find(identifier: UUID, request: Request):
    report = request.app.state.store.get(str(identifier))
    if report is None:
        raise HTTPException(404, "Investigation not found")
    return report


@app.get("/v1/investigations/{identifier}", response_model=Report, dependencies=[Depends(authorize)])
def get(identifier: UUID, request: Request):
    return find(identifier, request)


@app.get("/v1/investigations/{identifier}/graph", dependencies=[Depends(authorize)])
def graph(identifier: UUID, request: Request):
    report = find(identifier, request)
    return {"nodes": [{"id": s.id, "label": s.title, "url": str(s.url)} for s in report.sources],
            "edges": [e.model_dump(mode="json") for e in report.edges],
            "direction": "earlier_or_first_observed_source_to_later_or_next_observed_source"}
