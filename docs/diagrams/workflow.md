# ClaimGraph diagrams

## 1. The investigation loop

The model proposes the next action, reads pages and labels pairs. Code decides every transition: which links may be opened, whether a quote is really in the page, and when a budget ends the run. The states are the ones defined in `claimgraph/workflow.py` (`WORKFLOW_GRAPH`), which the API also serves at `GET /v1/workflow`.

```mermaid
flowchart TD
    ENTRY([ENTRY: request arrives]) -->|invalid request, private link or out-of-scope input| FV[[FAILURE_VALIDATION: HTTP 422, logged]]
    ENTRY -->|valid request| INIT[INITIALIZE]
    INIT -->|bad provider configuration| FC[[FAILURE_CONFIGURATION]]
    INIT -->|live mode| PLAN
    INIT -->|articles supplied| INSPECT
    PLAN["PLAN<br/>model proposes search, extract or stop"] -->|search| SEARCH[SEARCH: Tavily search]
    PLAN -->|extract an observed link| EXTRACT[EXTRACT: Tavily extract]
    PLAN -->|invalid or unsafe action| RECOVER
    PLAN -->|accepted stop| FINALIZE
    SEARCH -->|pages| INSPECT
    EXTRACT -->|pages| INSPECT
    SEARCH -->|failure| RECOVER
    EXTRACT -->|failure| RECOVER
    INSPECT["INSPECT<br/>claim check: about the claim? reports, disputes or mentions?<br/>code drops listings, duplicates, other occasions"] -->|new source| COMPARE
    INSPECT -->|duplicate or left out| BUDGET
    COMPARE["COMPARE<br/>model labels a pair of sources"] -->|edge proposed| VALIDATE
    COMPARE -->|text decides it| UPDATE
    VALIDATE{"VALIDATE_EDGE<br/>quotes word for word in both pages?"} -->|yes| UPDATE
    VALIDATE -->|no| REPAIR[REPAIR_EDGE: one retry]
    REPAIR --> VALIDATE
    REPAIR -->|still invalid| RECOVER
    RECOVER -->|label stays unclear| UPDATE
    RECOVER -->|continue| PLAN
    UPDATE[UPDATE_GRAPH] --> BUDGET
    BUDGET{"BUDGET_CHECK<br/>sources, searches, extractions, steps, seconds"} -->|budget left| PLAN
    BUDGET -->|queued page| INSPECT
    BUDGET -->|budget or evidence exhausted| FINALIZE
    FINALIZE["FINALIZE<br/>answer, summary, evidence map"] -->|valid report| STORE
    FINALIZE -->|invalid report| FR[[FAILURE_REPORT]]
    STORE -->|saved| OK([SUCCESS_REPORT_SAVED])
    STORE -->|database error| FS[[FAILURE_STORAGE]]
```

## 2. Where each part runs

```mermaid
flowchart LR
    U[Browser: React workbench<br/>frontend/src/App.tsx] -->|POST /v1/investigations| API[FastAPI<br/>claimgraph/api.py]
    API -->|schema and link checks<br/>models.py, guards.py| JOB[Background job<br/>storage.py jobs table]
    JOB --> ENG[Agent loop<br/>engine.py investigate]
    ENG -->|plan, claim check, pair labels| BULLS[BullsAI gateway<br/>openai/gpt-oss-20b]
    ENG -->|search, extract| TAV[Tavily API]
    ENG -->|answer, summary, map| SIG[signals.py, statements.py]
    SIG --> DB[(SQLite reports<br/>data/claimgraph.sqlite3)]
    API -->|progress stream, report| U
```

The model and search calls go through `claimgraph/providers.py`, which only accepts the BullsAI gateway as a model host, and through the provider cache (`claimgraph/cache.py`).
