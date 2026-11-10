# ClaimGraph — News Claim Lineage Agent

ClaimGraph is an agentic AI system that investigates **where a news claim came from and how reports share evidence**. It searches accessible web sources, follows discovered attribution signals, compares reports, and produces an evidence-backed source-lineage graph without issuing a truth verdict.

When the same claim appears across many outlets, article count alone does not establish independent confirmation. ClaimGraph distinguishes verified dependency, supported independence, updates, contradictions, and unresolved relationships while preserving the evidence and investigation trace behind every accepted result.

## Core goals

- Identify the earliest available dated source within the retrieved evidence.
- Distinguish independent reporting from repeated or syndicated reporting.
- Trace citation and source dependencies between articles.
- Detect contradictions, corrections, and meaningful updates.
- Represent source relationships through a claim-lineage graph.
- Produce an evidence-backed report and explicitly preserve uncertainty.

## Current implementation

| Capability | Status |
|---|---|
| Buffalo BullsAI structured action planner | Implemented |
| Bounded search, extraction, comparison, and stop loop | Implemented |
| Tavily web search and URL extraction | Implemented |
| Buffalo BullsAI structured source comparison | Implemented |
| Buffalo-only classifier endpoint enforcement | Implemented |
| URL normalization and source deduplication | Implemented |
| Exact-quote evidence validation | Implemented |
| Five relationship labels | Implemented |
| SQLite report persistence and investigation trace | Implemented |
| FastAPI and graph JSON endpoints | Implemented |
| Human-labelled real-news evaluation | Planned |
| Configurable React lineage workbench | Implemented |

## Agent workflow

```text
User claim
    ↓
Buffalo BullsAI selects a structured search, extract, or stop action
    ↓
Python validates budgets, queries, and permitted URLs
    ↓
Tavily searches the web or extracts supplied/discovered URLs
    ↓
Inspect full text, links, dates, and attribution
    ↓
Compare source pairs with Buffalo BullsAI
    ↓
Validate source IDs and verbatim evidence
    ↓
Replan from discovered citations or unresolved evidence
    ↓
Build the source-lineage graph
    ↓
Persist an evidence-backed report and audit trace
```

Each planning decision depends on the accumulated sources, relationships, discovered URLs, trace, and remaining budgets. The LLM may propose only schema-validated actions, extraction is limited to URLs supplied by the user or observed in retrieved evidence, and a conservative deterministic policy takes over if planning fails.

## Relationship labels

- `dependent`: the target relies on evidence from the source.
- `independent`: both sources provide explicitly distinct primary evidence.
- `update`: the target explicitly revises earlier information.
- `contradiction`: the sources make incompatible statements about the same event and time.
- `unclear`: the available evidence cannot establish a relationship safely.

`unclear` is an intentional result, not an error. Different publishers and similar wording are not sufficient evidence of independence.

## Run locally

Python 3.11 or newer is required.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e '.[test]'
.\.venv\Scripts\python -m uvicorn claimgraph.api:app --host 127.0.0.1 --port 8000
```

Open the interactive API at http://127.0.0.1:8000/docs.

The server automatically reads a repository-local `.env` for development while
preserving values already set in the shell. Provider credentials remain on the
backend and are never exposed to the browser.

### Web interface

The UI is a separate React/Vite application in `frontend/`. Keep the API running in one terminal, then start the frontend in a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173. The workbench provides claim entry, configurable investigation limits, recent reports, a directed lineage graph, relationship evidence, warnings, agent trace, and JSON export.

By default the UI calls `http://127.0.0.1:8000`. Change the API URL at runtime through **API settings**, or copy `frontend/.env.example` to `frontend/.env.local` and set:

```dotenv
VITE_CLAIMGRAPH_API_URL=https://your-api.example.com
VITE_CLAIMGRAPH_TOKEN=
```

`VITE_CLAIMGRAPH_TOKEN` is optional and should only be used for a shared prototype token. Tavily and Buffalo BullsAI keys always stay on the API server; never place provider keys in frontend environment files. For a deployed frontend, add its exact origin to the server's comma-separated `CLAIMGRAPH_CORS_ORIGINS` value.

### Offline example

Offline mode uses supplied article text, requires no provider credentials, and conservatively recognizes explicit URL attribution.

```powershell
$payload = Get-Content examples/offline.json -Raw
$report = Invoke-RestMethod http://127.0.0.1:8000/v1/investigations `
  -Method Post -ContentType application/json -Body $payload
$report | ConvertTo-Json -Depth 20
Invoke-RestMethod "http://127.0.0.1:8000/v1/investigations/$($report.id)/graph"
```

### Live configuration

Create the ignored local configuration file and add the keys issued to your team:

```powershell
Copy-Item .env.example .env
code .env
```

The configuration must use the Buffalo BullsAI gateway; public OpenAI endpoints
are rejected by code.

```dotenv
TAVILY_API_KEY=...
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://gateway.bullsai.buffalo.edu/v1
OPENAI_MODEL=openai/gpt-oss-20b
```

Despite the compatibility variable names, classification is restricted to the Buffalo BullsAI HTTPS gateway. The provider rejects public OpenAI, insecure HTTP, credential-bearing URLs, and other hosts; it never falls back to `api.openai.com`.

```powershell
$payload = @{
  claim = 'Your specific news claim here'
  mode = 'live'
  max_sources = 4
  max_searches = 2
  max_extractions = 2
  max_steps = 6
  max_seconds = 90
} | ConvertTo-Json

Invoke-RestMethod http://127.0.0.1:8000/v1/investigations `
  -Method Post -ContentType application/json -Body $payload
```

Optional request fields include `context`, `approximate_date` (`YYYY-MM-DD`), and `seed_urls`. The planner can send seed URLs and links discovered in retrieved sources to Tavily Extract. It cannot invent extraction targets, and ClaimGraph never directly fetches arbitrary URLs.

## API

| Method | Endpoint | Result |
|---|---|---|
| `GET` | `/health` | Liveness and live-configuration presence |
| `GET` | `/v1/workflow` | Code-defined workflow states, transitions, and loop limits |
| `POST` | `/v1/investigations` | Run and persist an investigation |
| `GET` | `/v1/investigations?limit=20&offset=0` | Paginated report identifiers |
| `GET` | `/v1/investigations/{id}` | Complete report |
| `GET` | `/v1/investigations/{id}/graph` | Nodes and annotated relationship edges |

Set `CLAIMGRAPH_TOKEN` before exposing the service beyond localhost and send `Authorization: Bearer <token>` to investigation endpoints. The current shared-token and shared-store design is intended for a local team prototype, not a multi-tenant deployment.

## Test and evaluate

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m claimgraph.evaluate
cd frontend
npm run build
```

The checked-in evaluation data is synthetic and validates the harness, not real-world accuracy. The proposal's performance targets require a held-out, human-reviewed news dataset.

## Five-minute checkpoint demo

Before the check-off, keep the API and UI running in two VS Code terminals. The
checked-in input below is the team's reproducible live example. Run it in a third
terminal from the repository root:

```powershell
$payload = Get-Content examples/checkpoint-live.json -Raw
$report = Invoke-RestMethod http://127.0.0.1:8000/v1/investigations `
  -Method Post -ContentType application/json -Body $payload
$report.summary
$report.trace | Format-Table sequence, action, state, next_state
```

The trace explicitly shows planner, Tavily search/extract, source inspection,
comparison, evidence validation, recovery, and stop events that actually occur.
Open the same saved report in the UI to show the run log and lineage graph.

Show the workflow graph and test count with:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/v1/workflow | ConvertTo-Json -Depth 5
.\.venv\Scripts\python -m pytest -q
```

If `CLAIMGRAPH_TOKEN` is configured, add
`-Headers @{Authorization="Bearer $env:CLAIMGRAPH_TOKEN"}` to the investigation
request. Never display `.env` or provider keys during the demo.

### Checkpoint evidence map

| Check | What to show |
|---|---|
| Live end-to-end run | `examples/checkpoint-live.json`, the saved report summary, and its Trace tab |
| Two or more called and tested tools | `plan_action`, `search`, `extract`, and `compare` events in the trace; provider/planner/engine tests in `tests/test_claimgraph.py` |
| Workflow graph in code | `claimgraph/workflow.py` or `GET /v1/workflow` |
| At least 10 tests | `python -m pytest -q` (currently 20 passing tests) |
| Setup from repository | The PowerShell commands in **Run locally**, followed by `/health` |
| Clean repository | `.env`, virtual environments, caches, SQLite files, `node_modules`, and build output are covered by `.gitignore`; no notebook is required |

## Current limitations and roadmap

- Investigations are synchronous; long live runs currently keep the browser request open rather than streaming progress from a background job.
- Publication dates, authors, source types, and named attribution may be missing from retrieved material.
- Supplied and discovered links can be extracted through Tavily, but inaccessible and paywalled pages remain unavailable.
- Exact-quote validation can reject non-unclear model evidence when readable text differs from raw Markdown formatting; optional invalid evidence is dropped from `unclear` results while preserving the rationale.
- Earliest available means earliest dated source in the retrieval scope, not a guaranteed global origin.
- Independent reporting is accepted only with explicit evidence of distinct primary sourcing.
- Real-news accuracy, contradiction/update performance, latency, and provider cost still require formal evaluation.

The next product milestone is a durable job queue with cancellation and progress streaming, followed by human-reviewed real-news evaluation.

## Documentation

- [Original Milestone 1 proposal](docs/proposal.md)
- [Architecture and design decisions](docs/architecture.md)
- [Requirements traceability](docs/requirements.md)
- [Evaluation protocol](docs/evaluation.md)
- [Local validation record](docs/validation.md)

The original proposal remains unchanged as the project baseline. This README tracks the evolving implementation.

## Team

### Pradeep Singh Ramola

- **UB NetID:** `pramola`
- **GitHub:** `pradeep-ramola`
- **Focus:** Agent architecture and orchestration, search and source retrieval, provenance reasoning, and system integration.

### Swati Bhatt

- **UB NetID:** `swatisan`
- **GitHub:** `swatibhatt-ub`
- **Focus:** News-source processing, claim and citation extraction, dataset creation, and source-relation validation.

### Shreyas Jaiswal

- **UB NetID:** `jaiswal8`
- **GitHub:** `shreyas671`
- **Focus:** Lineage graph construction and visualization, contradiction/update detection, testing, and evaluation.

## Project scope

ClaimGraph does not determine truth from article counts, treat repeated reporting as independent confirmation, invent missing relationships, bypass access restrictions, or present uncertainty as fact.

## Status

🚧 **In development** — the agent backend and configurable end-user workbench are operational; durable background execution and human-reviewed evaluation remain in progress.
