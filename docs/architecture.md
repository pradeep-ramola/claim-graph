# ClaimGraph Architecture Review

ClaimGraph helps news readers, journalists, and researchers trace how a claim moves between accessible sources. One bounded agent searches, inspects attribution, compares evidence, and produces a lineage graph with cited quotations and uncertainty. It identifies the earliest **observed** dated source, not a guaranteed original source. Repeated reporting is not counted as independent confirmation. The relationship labels are `independent`, `dependent`, `update`, `contradiction`, and `unclear`. `dependent` identifies attributed reuse (child report → cited source), `independent` requires affirmative evidence of separate sourcing, `update` identifies later information extending an earlier report, and `contradiction` requires incompatible statements about the same claim. Missing links or different wording alone do not establish independence; insufficient evidence is `unclear`.

This document specifies the proposed architecture and its operating rules. Limits, transitions, and controls below are design requirements. Named **open risk** entries identify unresolved design dependencies. The system does not publish content, contact people, purchase anything, bypass access controls, or modify external sources.

## 1. Component list

### System diagram

Where each part runs. The browser talks only to the API; the agent loop is the only code that calls BullsAI and Tavily, through `claimgraph/providers.py`, which accepts no model host other than the BullsAI gateway. The same diagram, with the investigation loop, is in [`docs/diagrams/workflow.md`](diagrams/workflow.md).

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

“Writes” identifies application-owned state changes; returned values appear in section 3. A read-only component writes “nothing.” Remote-provider retention is treated separately in section 5.

| Name | What it does, in one sentence | What it reads | What it writes |
|---|---|---|---|
| React/Vite workbench — user entry point | Accepts claims and budgets and displays named lineage lanes, labelled source graphs, each source's claim statement and figure differences, quotations, warnings, and traces. | User input; health/report/list/graph responses | Request messages, browser view state, connection settings |
| FastAPI HTTP API | Validates requests, applies authentication and CORS, and routes investigation and report operations. | Request JSON, path/query/header fields, configuration | HTTP responses and request audit events |
| ClaimGraph bounded agent | Chooses search, extraction, comparison, recovery, and stopping actions within controller-owned limits. | Validated request, source evidence, counters, planner output | Request working state, graph, warnings, decision events |
| Run-investigation tool | Coordinates one bounded investigation and saves its final validated report. | Investigation request and provider adapters | One report and its bounded trace |
| Plan-next-action tool | Proposes one typed search, extract, or stop action. | Claim, bounded summaries, permitted URLs, budgets, recent events | nothing |
| Health-check tool | Returns API availability status. | Health request and process status | nothing |
| Tavily Search tool | Retrieves full-text candidates for a permitted query. | Query, source budget, provider credential | nothing |
| Tavily Extract tool | Retrieves full text for supplied or discovered public URLs. | Permitted URLs, claim, provider credential | nothing |
| Compare/classify-pair tool | Proposes a relationship and quotations for one source pair. | Claim and two source records | nothing |
| Normalize/deduplicate tool | Canonicalizes a candidate URL and calculates its content hash. | Candidate URL and article text | nothing |
| Validate-relationship tool | Checks IDs, labels, quotation matches, and required evidence coverage. | Candidate edge and named source texts | nothing |
| Build-lineage-graph tool | Builds dependency components, assigns deterministic evidence-backed lineage names, and preserves unresolved relationships and date uncertainty. | Validated sources, edges, titles, timestamps | nothing |
| Save-report tool | Inserts one validated immutable report in a transaction. | Report JSON and UUID | SQLite `reports` row |
| Get/list/graph-report tool | Returns a saved report, bounded metadata page, or graph projection; older reports are re-analysed in memory, never written on read. | Report UUID or pagination; SQLite reports | nothing |
| Claim-preview tool | Shows the terms, date and figures a claim will be searched for, wording warnings, split suggestions and earlier runs of the same claim. | Claim, context, approximate date; SQLite reports | nothing |
| Job store | Saves background investigation progress so a restart reports unfinished jobs as interrupted; supports cancellation and streamed progress. | Job snapshots and cancel requests | SQLite `jobs` table |
| Provider cache | Reuses identical search, extraction and model responses within their expiry so reruns are cheap and repeatable. | Request hashes with API keys removed | `data/cache.sqlite3` (`CLAIMGRAPH_CACHE=0` disables) |
| Delete-report operation | Deletes one saved report and its reviews at the user's explicit, confirmed request. | Report UUID | Removes the SQLite `reports` row and its `reviews` rows |
| Save-connection-settings tool | Tests and saves the explicitly selected API URL and optional bearer token. | Settings form and API health response | Browser `localStorage` URL and `sessionStorage` token |
| Export-report-JSON tool | Downloads the report currently visible to the user. | Visible report | One user-requested local JSON file |
| Record-review-outcome operation — human only | Records a person's judgement of one link (right, wrong or unsure, with an optional corrected label and note) through the API and the workbench. | Report and link IDs, verdict, label, note, reviewer name | SQLite `reviews` table; never changes the original report; exported as evaluation labels |
| Buffalo BullsAI gateway — external service | Supplies model responses for planning and pair classification. | HTTPS chat-completion payload | nothing in application-owned storage |
| Tavily API — external service | Supplies search results and extracted public-page content. | Fixed-host HTTPS search/extract payload | nothing in application-owned storage |
| Decision audit sink | Emits bounded, redacted runtime and failure events to operator logs (`claimgraph.audit` for each trace event, `claimgraph` for job starts, finishes and failures). | Controller/provider/validation events | JSON Lines on the server's standard error stream |
| User-request data source | Supplies the claim, context, date, seed URLs, article bodies, and limits. | User knowledge and supplied text | nothing |
| Public-web data source | Supplies accessible news, wire stories, press releases, and primary statements. | Public page content | nothing |
| Tavily Search-result data source | Supplies search metadata and raw full text. | Search-response JSON | nothing |
| Tavily Extract-result data source | Supplies extracted Markdown and metadata. | Extract-response JSON | nothing |
| Model-response data source | Supplies untrusted candidate actions, labels, rationale, and quotations. | BullsAI response JSON | nothing |
| Saved-report data source | Supplies completed reports and creation timestamps. | SQLite `reports` table | nothing |
| Connection-settings data source | Supplies the selected API URL and token to the frontend. | Browser storage and settings form | nothing |
| Process-configuration data source | Supplies provider configuration, keys, database location, and allowed origins. | Backend environment variables | nothing |
| Decision-audit data source | Supplies redacted decision/failure events for operator diagnosis. | Server JSON Lines logging stream | nothing |
| Human-review register data source | Supplies reviews separately from the original report. | SQLite `reviews` table | nothing |
| Human reviewer — downstream policy actor | Checks source evidence before a relationship is relied on externally. | Report, source pages, quotations, proposed correction | Review request/outcome through the human-only registration operation |

## 2. Environment

### Data sources and access boundaries

| Data source | Format | Means of access | Access boundary |
|---|---|---|---|
| User request | Pydantic-validated JSON; supplied article bodies are UTF-8 text | Workbench → `POST /v1/investigations` | Claim 10–1,500 characters; context ≤2,000; ≤5 seed URLs; ≤20 supplied articles; each article ≤50,000 characters |
| Public news and primary pages | HTML/content normalized to text or Markdown | Tavily for content; backend does not fetch submitted URLs. For URLs Tavily already returned, one guarded request reads only the publish-date metadata (HTTPS, public IPs, re-validated redirects, 5 s, 256 KB; `CLAIMGRAPH_FETCH_DATES=0` disables) | Accessible full text only; snippet-only results cannot support edges |
| Tavily Search results | HTTPS JSON: title, URL, optional date, raw text | `https://api.tavily.com/search` | Response schema, candidate cap, public-URL checks, text-size cap |
| Tavily Extract results | HTTPS JSON: URL, metadata, extracted Markdown | `https://api.tavily.com/extract` | ≤5 supplied/discovered URLs per call; failed/inaccessible pages remain unresolved |
| Planner/classifier responses | HTTPS JSON parsed into action/edge schemas | BullsAI chat-completion adapter | Untrusted proposals; controller validates authority and evidence |
| Saved reports | SQLite rows containing validated JSON and timestamps | Parameterized local queries; API report/list/graph routes | Report UUID validation, authenticated access in shared deployments, list limit 1–100 |
| Browser connection settings | URL and optional token strings | Settings form, `localStorage`, `sessionStorage` | Frontend only; token is excluded from model context and reports |
| Backend configuration | Environment-variable strings | Process initialization/provider adapters | Keys stay server-side; model input never includes environment values |
| Decision audit | JSON Lines events | Server logging stream; operator access only | Up to 5,000 events/request; no secret headers or raw provider errors |
| Human-review register | SQLite rows: report and link IDs, verdict, optional label and note, reviewer | `GET`/`POST /v1/investigations/{id}/reviews`, keyed by report and link IDs | Written only by people through the API; the agent cannot review its own results |
| Paywalled, login-only, private, robots-blocked, or inaccessible pages | Restricted pages, account data, private documents | No supported access path | Excluded: no login connector, paywall bypass, private-data connector, or direct browsing tool |

The request field for supplied articles may be named `offline_articles`; architecturally this is **supplied-source mode**: it disables Tavily retrieval but still uses the configured BullsAI classifier. A completely disconnected local-model mode is outside this design. Missing classifier configuration therefore fails before supplied-source processing begins.

### External services

| Service | Authentication | Application limit | External dependency |
|---|---|---|---|
| Buffalo BullsAI OpenAI-compatible gateway | `Authorization: Bearer $OPENAI_API_KEY`; HTTPS hostname must be `gateway.bullsai.buffalo.edu`; model from `$OPENAI_MODEL` | ≤20 planner operations; ≤190 initial pair classifications and ≤190 evidence repairs; ≤2 attempts/operation; ≤20 seconds/attempt within remaining investigation time | **open risk:** account rate/token quotas and provider retention are controlled externally; availability and quota cannot be guaranteed |
| Tavily Search | `TAVILY_API_KEY` in fixed-host API payload | ≤5 search operations including ≤3 query refinements; ≤20 candidates/response; ≤2 network attempts/operation; ≤20 seconds/attempt | **open risk:** account credit/rate quota and retention are provider-controlled |
| Tavily Extract | `TAVILY_API_KEY` in fixed-host API payload | ≤10 calls, ≤5 URLs/call, ≤5 requested chunks/source; ≤2 retrieval attempts per canonical URL across the investigation | **open risk:** provider retrieval behavior, redirects, rate quota, and retention are external dependencies |

All retries and repairs consume the common time budget. Provider calls may incur usage charges; no payment/purchase tool exists.

## 3. Tool inventory

The inventory includes agent tools and supporting API, browser, and human-operated operations. Risk denotes persistent application effects: `read`, `write`, or `irreversible`. There are no irreversible tools in scope. Model-based repair is a bounded second use of the same classifier, not an additional autonomous agent.

| Tool | Input | Output | Error cases | Risk | Gate or hard limit |
|---|---|---|---|---|---|
| Run investigation | Validated claim, mode, source inputs, budgets | Saved report/HTTP 201, or safe error | Invalid request, missing configuration, exhausted time, final-schema/storage failure | write | Authenticated shared deployment; one report/UUID; all limits in section 4; no automatic request replay |
| Plan next action | Claim, bounded summaries, allowed URLs, counters, last six events | Typed `search`, `extract`, or `stop` action | Timeout, rate limit, malformed JSON/schema, unauthorized URL/action | read | ≤20 logical decisions; ≤2 network attempts/decision; controller fallback cannot reset counters |
| Health check | Health request | Availability JSON | Unreachable API, server fault | read | One response/request; no provider call |
| Tavily Search | Approved query and remaining candidate budget | Validated full-text candidates | Missing key, timeout, 429/5xx, malformed response, no full text | read | ≤5 calls; ≤3 refinements; ≤20 candidates/call; ≤2 attempts/call |
| Tavily Extract | Claim and permitted canonical URLs | Full-text candidates and retrieval failures | Unobserved/private URL, inaccessible page, timeout, malformed response | read | ≤10 calls; ≤5 URLs/call; ≤2 retrieval attempts/URL, including retries |
| Compare/classify pair | Claim and two ≤50,000-character source bodies | Typed edge, rationale, source-specific quotations | Timeout, schema error, invalid IDs, invented/irrelevant evidence | read | ≤190 unordered pairs; one initial operation and ≤1 evidence-repair operation/pair; ≤2 network attempts/operation |
| Normalize/deduplicate | Candidate URL/body | Canonical URL and SHA-256 hash | Invalid scheme, oversized text, invalid article fields | read | Consume each candidate once; no network side effects; controller discards visited canonical URLs |
| Check against the claim | Candidate article, claim, claimed period, today's date | Source with its stance and exact sentence, or a left-out record with category and reason | Listing, profile or homepage URL; published before the claimed period; own statements dated outside it; model says it covers only the topic or nothing; model failure (lexical fallback) | read | URL and date rules run first without a model call; one model call per new candidate, four at a time; left-out results take no source slot and no comparison |
| Validate relationship | Proposed edge and original source texts | Accepted edge or explicit rejection reason | Wrong source IDs/label, nonverbatim quote, missing two-source evidence | read | Every non-`unclear` edge requires evidence; `independent`, `update`, `contradiction` require both sources; failed repair → `unclear` |
| Build lineage graph | Sources, validated edges, titles, timestamps | Named lineage records, components, graph, earliest observed dated source, unresolved IDs | Missing dates, duplicate titles, cycles/direction conflicts, incompatible labels | read | Only `dependent` edges join dependency components; names derive deterministically from the earliest observed member title; retain uncertainty and downgrade conflicting relations |
| Save report | Final validated report and UUID | Transactional SQLite row | Lock/disk error, duplicate UUID, serialization/schema failure | write | Parameterized insert; one attempt/UUID; reject overwrite; failure rolls back |
| Get/list/graph report | UUID or bounded pagination | Report, graph, or metadata page | Invalid/missing UUID, corrupt saved JSON, database fault | read | Valid UUID; list limit 1–100; deployment access scope |
| Save connection settings | API URL and optional token | Tested connection settings | Invalid/unreachable URL, rejected token, unapproved host | write | Explicit Apply & test click; one test/click; token sent only to configured deployment allowlist; local dev HTTP limited to loopback |
| Export report JSON | Visible report | Local JSON download | Blocked download, no visible report, serialization error | write | Explicit Export click; one visible report/click; export is not human approval |
| Record review outcome — human only | Review request or authorized outcome with evidence | One appended review record/status | Unknown report/edge, wrong reviewer, invalid edit, duplicate terminal outcome, expired request | write | Human-only operation; assigned reviewer; one request and one terminal outcome/review ID; 24-hour deadline; original report unchanged |

## 4. Transition table

**Entries and terminals.** Investigation entry is `ENTRY`; success terminal is `SUCCESS_REPORT_SAVED`; failure terminals are `FAILURE_VALIDATION`, `FAILURE_CONFIGURATION`, `FAILURE_REPORT`, and `FAILURE_STORAGE`. A saved partial report is a successful bounded run with an explicit incomplete-evidence status. Terminal states have no outgoing transition within their workflow.

There is **no in-product human approval gate**: investigation results are advisory. The separate downstream human-use policy contains `REVIEW_GATE`, with approve/edit/reject/no-response exits. Automatic schema/evidence checks are validation boundaries, not human gates. Section 7 repeats this distinction.

**Shared budget definitions.** Each request specifies `S=2–20` retained sources, `A=1–20` planner decisions, `Q=1–5` searches, `X=0–10` extraction calls, and `T=5–180` seconds of investigation time. Hard ceilings also include 3 query refinements, 20 queued candidates at any moment, 320 consumed candidates in total, 50 observed links/source, 190 unordered pairs, 1 evidence repair/pair, 2 attempts/provider operation, and 2 extraction retrieval attempts/canonical URL. Initial and repair classifier operations together have at most `190 × 2 × 2 = 760` network attempts; early time expiry normally ends processing sooner. Planner/search/extract attempt maxima are respectively 40, 10, and 20, subject to the tighter per-URL limit.

Counters increment before work, including failed work. Retry attempts remain inside the same logical operation and do not reset counters. Failed/duplicate candidates are consumed; processed pairs cannot restart. Each accepted batch is truncated to the remaining queue/total capacity; at most `20 × (1+5+10)=320` candidates enter processing across supplied input, searches, and extractions. A query refinement consumes both the refinement counter and a search operation. A stop action is accepted after at least two inspected sources when no useful accessible provenance lead remains, or whenever no safe continuation exists; otherwise it is premature. No later state replenishes a budget.

The controller checks a monotonic deadline before every tool operation, retry, pair, and repair. Each network attempt is cancelled at `min(20 seconds, remaining T)`; any retry delay is ≤1 second and also within T. On expiry, pending work is cancelled and available evidence is finalized. Final report validation and storage each have a separate ≤2-second timeout; these cleanup stages are outside T. Human waiting is outside the investigation budget.

### Workflow graph

The investigation graph as defined in code (`WORKFLOW_GRAPH` in `claimgraph/workflow.py`, served at `GET /v1/workflow`). The model proposes at PLAN, INSPECT and COMPARE; every edge is decided by code. Out-of-scope input and private links leave through `FAILURE_VALIDATION` (HTTP 422, logged) before any provider call.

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

### Investigation workflow

| From state | Event | To state | Budget, if this row can repeat |
|---|---|---|---|
| `ENTRY` | Authentication/request schema valid | `INITIALIZE` | Once/request |
| `ENTRY` | Authentication/schema invalid | `FAILURE_VALIDATION` | Terminal; 0 internal retries |
| `INITIALIZE` | Required provider configuration missing/invalid | `FAILURE_CONFIGURATION` | Once; terminal |
| `INITIALIZE` | Supplied-source mode has no valid article input | `FAILURE_VALIDATION` | Once; terminal |
| `INITIALIZE` | Supplied-source mode and classifier configuration valid | `INSPECT` | Once; ≤20 supplied articles |
| `INITIALIZE` | Live mode and provider configuration valid | `PLAN` | Once |
| `PLAN` | First attempt has retryable transport/429/502/503/504 failure and time remains | `PLAN` | ≤1 retry/decision; ≤2 attempts; A≤20 decisions |
| `PLAN` | Valid search action; search/refinement/time limits permit it | `SEARCH` | A≤20; Q≤5; refinements≤3 |
| `PLAN` | Valid extract action; permitted URLs and budget remain | `EXTRACT` | A≤20; X≤10; ≤5 URLs/call |
| `PLAN` | Stop accepted, including insufficient evidence with no safe continuation | `FINALIZE` | At most once; reason recorded |
| `PLAN` | Invalid/final-failed action, premature stop, unpermitted URL, or requested budget exhausted | `RECOVER` | A≤20; at most one fallback/decision |
| `SEARCH` | Retryable first failure and time remains | `SEARCH` | ≤1 retry/search; Q≤5 |
| `SEARCH` | Valid full-text candidates returned | `INSPECT` | Q≤5 batches; queue≤20; total candidates≤320 |
| `SEARCH` | Final failure, invalid response, or no usable full text | `RECOVER` | Q≤5 failed operations, each counted |
| `EXTRACT` | Retryable first failure; URL-attempt/time budgets remain | `EXTRACT` | ≤1 retry/call; ≤2 retrieval attempts/URL; X≤10 |
| `EXTRACT` | Valid full-text candidates returned | `INSPECT` | X≤10 batches; ≤5 URLs/call; queue≤20; total≤320 |
| `EXTRACT` | Final failure, unavailable URL, invalid response, or empty text | `RECOVER` | X≤10 failed operations, each counted |
| `INSPECT` | Candidate invalid or canonical URL already processed | `BUDGET_CHECK` | Consume once; total candidates≤320 |
| `INSPECT` | Candidate valid and new; controller records source/hash/visited URL | `COMPARE` | Retained sources≤S≤20 |
| `COMPARE` | Eligible pair; classifier returns proposed edge | `VALIDATE_EDGE` | ≤190 pairs; ≤1 initial operation/pair |
| `COMPARE` | First classifier attempt fails retryably and time remains | `COMPARE` | ≤1 retry/initial operation; ≤2 attempts |
| `COMPARE` | Final classifier transport failure | `RECOVER` | Each pair once; record `unclear`, not semantic repair |
| `COMPARE` | No unprocessed pair for current source, including first source | `UPDATE_GRAPH` | ≤20 source completions |
| `VALIDATE_EDGE` | Schema, IDs, quotations, and evidence coverage pass | `UPDATE_GRAPH` | Each pair accepted once; ≤190 |
| `VALIDATE_EDGE` | Invalid output and evidence repair not yet attempted | `REPAIR_EDGE` | ≤1 repair/pair; ≤190 repairs |
| `VALIDATE_EDGE` | Invalid output after repair | `RECOVER` | ≤190 pairs; mark processed and `unclear` |
| `REPAIR_EDGE` | Corrected proposal returned | `VALIDATE_EDGE` | ≤1 repair operation/pair; ≤190 |
| `REPAIR_EDGE` | First repair attempt fails retryably and time remains | `REPAIR_EDGE` | ≤1 retry/repair; ≤2 attempts |
| `REPAIR_EDGE` | Final repair operation fails | `RECOVER` | ≤190; mark pair processed and `unclear` |
| `RECOVER` | Pair classification/repair failed | `UPDATE_GRAPH` | ≤190 pair failures; no new pair operation |
| `RECOVER` | Planner/retrieval failed; live mode and bounded continuation remain | `PLAN` | A≤20, Q≤5, X≤10; fresh decision consumes next A |
| `RECOVER` | Pending candidates remain, source capacity/time remain | `INSPECT` | Total candidates≤320; S≤20 |
| `RECOVER` | No safe continuation remains | `FINALIZE` | Once |
| `UPDATE_GRAPH` | Current source has more unprocessed pairs and time remains | `COMPARE` | ≤190 pair continuations; each pair selected once |
| `UPDATE_GRAPH` | Current source complete | `BUDGET_CHECK` | ≤20 source completions |
| `BUDGET_CHECK` | Source cap reached after current-source comparisons finish | `FINALIZE` | Once |
| `BUDGET_CHECK` | Pending candidates and source/time capacity remain | `INSPECT` | Total candidates≤320; S≤20 |
| `BUDGET_CHECK` | No pending candidates; live mode has useful planning/retrieval budget | `PLAN` | A≤20, Q≤5, X≤10 |
| `BUDGET_CHECK` | Supplied-source queue empty, evidence exhausted, or no useful action budget remains | `FINALIZE` | Once; exhausted search alone does not discard queued evidence |
| `INITIALIZE` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `PLAN` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `SEARCH` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `EXTRACT` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `INSPECT` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `COMPARE` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `VALIDATE_EDGE` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `REPAIR_EDGE` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `RECOVER` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `UPDATE_GRAPH` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `BUDGET_CHECK` | T deadline/cancellation event takes priority | `FINALIZE` | Once/request; no further provider calls; partial report |
| `FINALIZE` | Graph/report validation succeeds | `STORE` | Once; ≤2 seconds |
| `FINALIZE` | Construction/schema failure or cleanup timeout | `FAILURE_REPORT` | Terminal; no invalid report saved |
| `STORE` | Transaction succeeds | `SUCCESS_REPORT_SAVED` | One attempt/UUID; ≤2 seconds; terminal |
| `STORE` | Database failure or timeout | `FAILURE_STORAGE` | Terminal; rollback; 0 automatic retries |

Deadline/cancellation transitions take precedence over normal events. In `RECOVER`, handle pair failure first, otherwise consume pending evidence if eligible, otherwise replan if eligible, otherwise finalize. These rules make continuation conditions deterministic.

### Supporting API/browser workflows

Each action starts a separate workflow; new user clicks are new requests, not automatic loops.

| From state | Event | To state | Budget, if this row can repeat |
|---|---|---|---|
| `READ_ENTRY` | Health request | `READ_SUCCESS` | One local response; terminal |
| `READ_ENTRY` | Report/list/graph request passes authentication/schema | `READ_STORE` | Once; list limit≤100 |
| `READ_ENTRY` | Authentication/schema fails | `READ_FAILURE` | Terminal; 0 retries |
| `READ_STORE` | Read/schema succeeds | `READ_SUCCESS` | One read operation; terminal |
| `READ_STORE` | Missing/corrupt report or database error | `READ_FAILURE` | Terminal; 0 retries |
| `SETTINGS_ENTRY` | Explicit Apply & test; allowlisted API host | `SETTINGS_TEST` | One test/click; ≤20 seconds |
| `SETTINGS_ENTRY` | URL invalid or host not allowed | `SETTINGS_FAILURE` | Terminal; no token transmitted |
| `SETTINGS_TEST` | Test succeeds | `SETTINGS_SAVED` | One settings update; terminal |
| `SETTINGS_TEST` | Error, invalid token, or timeout | `SETTINGS_FAILURE` | Terminal; preserve draft |
| `EXPORT_ENTRY` | Explicit Export with visible report | `EXPORT_ATTEMPT` | One report/click |
| `EXPORT_ENTRY` | No report visible | `EXPORT_FAILURE` | Terminal; show explanation |
| `EXPORT_ATTEMPT` | Download succeeds | `EXPORT_SUCCESS` | One attempt; terminal |
| `EXPORT_ATTEMPT` | Browser download/serialization fails | `EXPORT_FAILURE` | Terminal; show error |
| `RECORD_ENTRY` | Human requests review registration | `RECORD_VALIDATE` | One operation; 0 automatic retries |
| `RECORD_VALIDATE` | Valid authorized request/outcome and append succeeds | `RECORD_SUCCESS` | One record; terminal; valid outcome triggers corresponding review transition |
| `RECORD_VALIDATE` | Invalid input, wrong reviewer, expired/duplicate outcome, or append error | `RECORD_FAILURE` | Terminal; no status change; safe error |

### Downstream human-review workflow

Entry is `REVIEW_ENTRY`; success terminals are `APPROVED_FOR_USE` and `EDITED_FOR_USE`; rejection/timeout terminals are `REJECTED_FOR_USE` and `REVIEW_TIMEOUT_UNCLEAR`. This is a human-operated workflow, separate from the agent and report-success terminal.

| From state | Event | To state | Budget, if this row can repeat |
|---|---|---|---|
| `REVIEW_ENTRY` | Requesting teammate assigns reviewer and records report/edge/use IDs | `REVIEW_GATE` | One request/review ID; 24-hour deadline starts now |
| `REVIEW_GATE` | Approve after checking original pages and evidence | `APPROVED_FOR_USE` | Approve exit; one terminal outcome |
| `REVIEW_GATE` | Edit label/rationale/evidence and validate corrected version | `EDITED_FOR_USE` | Edit exit; one terminal outcome; applies only to corrected version |
| `REVIEW_GATE` | Reject | `REJECTED_FOR_USE` | Reject exit; one terminal outcome; no external reliance |
| `REVIEW_GATE` | No valid decision by 24-hour deadline | `REVIEW_TIMEOUT_UNCLEAR` | No-response exit; one timeout record; unapproved/`unclear` for external use |

The human-only registration operation validates an outcome before it can trigger a gate exit. Invalid input causes a failed registration operation and leaves the review pending until a valid decision or the deadline. It has no automatic retry; a human resubmission starts a new operation. A later review requires a new ID and cannot rewrite an earlier outcome.

## 5. Memory table

| Type | Contents | Store | Lifespan | Deletion key |
|---|---|---|---|---|
| Request working memory | Claim, queue, visited/allowed URLs, sources, hashes, compared pairs, repair counts, counters, warnings, trace, monotonic deadline | Request-scoped Python state | Investigation plus finalization/storage; release on completion/cancellation | Request UUID and task completion; cancel task and release objects |
| Planner context | Claim, bounded source/edge summaries, permitted URLs, remaining budgets, last six events | Per-call BullsAI payload and transient backend objects | Local objects: one operation; **open risk:** provider-side retention duration | Local request ID/object release; **open risk:** provider-side deletion mechanism not established |
| Classifier/repair context | Claim, up to 22 numbered sentences from each of two sources, typed proposal, validation feedback | Per-call BullsAI payload and transient backend objects | Local objects: one operation; **open risk:** remote retention duration | Operation ID/object release; **open risk:** no provider-side deletion key established |
| Retrieval context | Search queries, URLs, returned metadata/text | Transient backend response objects; Tavily remote processing | Local objects: operation/request; **open risk:** Tavily remote retention duration | Request/operation ID locally; **open risk:** provider-side deletion mechanism |
| Persistent reports | Claim, source texts/hashes, edges, named lineage records, evidence chains, warnings, stop reason, trace | SQLite `reports.body` | Retained until operator-approved maintenance; **open risk:** automatic retention period not selected | Report UUID; **open risk:** user-facing deletion/backup-purge workflow not designed |
| Report index | Report UUID, creation timestamp | SQLite `reports` columns | Same as report; **open risk:** automatic retention period | Report UUID; **open risk:** deletion lifecycle follows unresolved report policy |
| Review memory | Report and link IDs, verdict, optional corrected label, note, reviewer name, timestamp | SQLite `reviews` table | Retained with its report; deleted when the report is deleted; **open risk:** long-term retention period | Review ID and report UUID identify records |
| Decision audit memory | Redacted runtime/failure events, request IDs, states, budgets, and outcomes | Server JSON Lines logging stream and deployment log store | **open risk:** deployment log retention period not selected | Request UUID/event sequence identifies entries; **open risk:** deployment-log deletion mechanism |
| Browser connection memory | Allowlisted API base URL | `localStorage`, key `claimgraph.apiUrl` | Until replaced or site data cleared | `claimgraph.apiUrl` |
| Browser credential memory | Optional shared bearer token | `sessionStorage`, key `claimgraph.token` | Current tab session; clear on sign-out/blank token | `claimgraph.token` |
| Browser view memory | Draft claim, selected report/node/edge/tab, transient errors | React component state | Until reload/tab close | Page/session disposal |
| Export memory | Report JSON downloaded at explicit user request | User-selected local download directory | Until user deletes file; application does not control copies | Downloaded filename/path |
| Configuration/secrets | BullsAI/Tavily keys, model/base URL, DB path, token, CORS/API-host allowlists | Backend environment/deployment secret configuration | Process lifetime or deployment rotation | Environment-variable/secret name; rotate/revoke and restart |

There is no cross-investigation conversational memory, learned user profile, or automatic reuse of earlier reports as independent evidence.

## 6. Failure analysis

| Failure kind | Detection | Handling state | Recovery or fallback | What the user sees |
|---|---|---|---|---|
| Tool error | Provider transport error, HTTP 429/502/503/504, invalid credentials | `RECOVER`; `FAILURE_CONFIGURATION` when startup configuration invalid | ≤1 network retry within URL/operation/time limits; then replan or finish partial; never reset counters | Safe provider warning or configuration error; no credentials/raw error body |
| Timeout | Per-attempt timer or common monotonic deadline expires | `RECOVER` for an attempt; `FINALIZE` for T expiry | Retry only if eligible; T expiry cancels pending work and preserves evidence | Partial report marked `time_budget`, with unresolved work listed |
| Output violates schema | Typed parsing, ID/URL checks, or required-field validation fails | `RECOVER` for planner; `VALIDATE_EDGE`/`REPAIR_EDGE` for edge | Planner fallback within A; edge receives ≤1 evidence repair, then `unclear` | Specific safe warning; unsupported edge remains unresolved |
| Exhausted budget | Source/candidate/pair/step/search/extraction/refinement counter reached | `BUDGET_CHECK` or `RECOVER`, then `FINALIZE` | Consume permissible queued work first; no over-budget operation | Partial report with `source_budget`, `candidate_budget`, `step_budget`, `search_budget`, `extraction_budget`, or `evidence_exhausted` as applicable |
| Reviewer does not respond | Requesting teammate checks recorded 24-hour deadline | `REVIEW_GATE` → `REVIEW_TIMEOUT_UNCLEAR` | Append timeout outcome; no external approval; relation treated as `unclear` for that use | Review register states “Review timed out; relationship not approved” |
| No accessible full text | Missing/empty raw text, paywall, inaccessible page | `SEARCH`/`EXTRACT` → `RECOVER` | Exclude snippets; try another permitted source within remaining budget | Retrieval warning and fewer sources; no invented quotation |
| Fabricated quotation or unsupported label | Quote not literal in its named source, one-sided evidence, inconsistent label | `VALIDATE_EDGE` → `REPAIR_EDGE` or `RECOVER` | One repair maximum; invalid evidence discarded; final relation `unclear` | Evidence-validation warning, no fabricated quote displayed |
| Missing/ambiguous timestamps or graph conflict | Date validation or contradictory dependency/independence constraints | `UPDATE_GRAPH`/`FINALIZE` | Preserve unknown dates; downgrade conflicting edge; report earliest observed only | Unresolved source/edge and date limitation |
| Final report construction/schema error | Final typed validation fails or exceeds cleanup timer | `FAILURE_REPORT` | Save no invalid report; log safe failure category | “Report could not be generated”; request ID for troubleshooting |
| Storage failure | SQLite exception, lock, disk error, duplicate UUID, storage timeout | `FAILURE_STORAGE` | Roll back; no automatic replay or duplicate report | “Report could not be saved”; safe request ID |
| API connection/authentication or export error | Fetch/401, URL allowlist rejection, browser download failure | `SETTINGS_FAILURE`, `READ_FAILURE`, `FAILURE_VALIDATION`, or `EXPORT_FAILURE` | Keep draft; user can correct settings or explicitly retry | Clear connection, authorization, or download error |
| Invalid human review submission | Wrong reviewer/IDs, invalid correction, expired request, duplicate outcome | `RECORD_FAILURE`; review stays pending until deadline or valid outcome | Reject registration; 0 automatic retries; never rewrite a terminal outcome | Clear rejection reason; original report and valid review status unchanged |

## 7. Human-oversight plan

**Gate boundary.** There is no in-product human approval gate for running an investigation. Its bounded outputs are advisory. A separate downstream human-review gate governs external reliance. Exact-quote/schema checks do not substitute for human approval. Exporting a report requires a deliberate user click and does not approve its conclusions.

| Gated action | Rule | Responsible actor and record |
|---|---|---|
| Rely externally on a lineage relationship in a publication, factual conclusion, or consequential decision | Review before use when calibrated correctness `p ≤ t=0.90`; when p is absent or uncalibrated, review every such use | Requesting teammate assigns a different teammate; reviewer checks pages, attribution, direction, label, quotations, dates, and uncertainty; outcome in review register |
| Rely on an edited relationship | Edit exit includes checking corrected label, rationale, and source-specific evidence; approval applies only to corrected version and stated use | Assigned reviewer records corrected content and report/edge/version/use IDs |
| Add any future irreversible operation | Human approval immediately before execution; new gate must have approve/edit/reject/no-response exits | Out of current scope; architecture change required before adding such a tool |

**Maximum-expected-utility threshold.** Let `p` be a calibrated probability that the proposed relation is correct. Define `L=60 analyst-minutes` as the illustrative loss from relying on one wrong relationship and `r=6 analyst-minutes` as the review cost. These are project cost assumptions, not measured performance. Under a linear cost model and the simplifying assumption that review resolves the relevant error, automatic-use expected loss is `(1−p)L`; review loss is `r`. Review is preferred when `(1−p)L>r`, so:

`t = 1 − r / L = 1 − 6 / 60 = 0.90`.

At equality the design chooses review. This minimizes expected loss, equivalently maximizing expected utility, using Russell and Norvig's decision-theoretic principle [2]. **open risk:** correctness calibration, empirical cost estimates, and residual reviewer error are not established; therefore every external reliance currently receives human review. If reviewer residual error is `e`, review loss becomes `r+eL` and the threshold must be recomputed. Literal quote matching is not a calibrated correctness probability.

**Deadline and fallback.** The deadline is 24 hours from the logged review request. The requesting teammate tracks it and records timeout if no valid outcome exists. Approve permits the named relation/version/use; edit permits only the checked correction; reject forbids reliance; no response leaves it unapproved and `unclear` for external use. The original report is never silently rewritten. **open risk:** downstream compliance depends on people following the policy; the application cannot prevent someone copying an unapproved conclusion into another system.

**Decision logging.** Each agent decision records request/report ID, sequential event number, UTC time, state/event, selected action, concise reason, remaining budgets, operation/attempt number, relevant source/edge IDs, validation result, safe error category, and next state/stop reason. Source records retain canonical URLs, retrieval time, publication time when known, SHA-256 hashes, and quoted evidence. Failed requests receive a safe audit event even when no report is saved. The audit sink accepts at most 5,000 events/request; overflow emits one truncation marker and never extends investigation budgets. **open risk:** deployment log durability and retention remain unresolved. Each review records reviewer/requester identities, report/edge/version/use IDs, request/deadline/decision times, approve/edit/reject/timeout outcome, corrections, and supporting citations. Logs contain decision summaries rather than hidden chain-of-thought. Tokens, keys, authorization headers, and raw provider error bodies are excluded. **open risk:** user-supplied claims and source bodies may still contain sensitive material, so report/log access and retention remain important.

## 8. Threat table

| Asset | Adversary | Way in | Control, and its kind |
|---|---|---|---|
| Provider credentials | Malicious user or source page | Injected text asks model to reveal keys or redirect calls | Server-only environment and fixed provider hosts — **scope**; sensitive-header/error redaction — **detection** |
| Agent authority and budget | Malicious page, claim, context, or model response | Instructions embedded in otherwise valid content request unauthorized actions or endless searches | Treat retrieved text as data — **soft limit**; typed actions, controller-owned counters, pair/repair bookkeeping — **hard limit** |
| URL/network boundary | Attacker supplies internal/private URL or hostile link | Seed/discovered URL selected for extraction | Fixed backend egress hosts — **scope**; HTTP(S), no embedded credentials, public-host validation, and observed-URL membership — **hard limit**; **open risk:** delegated provider DNS/redirect behavior and rebinding protection remain outside application control |
| Relationship/evidence integrity | Poisoned source or hallucinating model | Invented quotations/IDs/dates, copied reporting presented as independent evidence | Exact source-bound quotes, valid IDs, required two-source evidence, conflict downgrade — **detection**; no unsupported truth verdict — **scope** |
| Availability and provider credits | Abusive or mistaken caller | Repeated requests, oversized text, broad searches | Input limits, S/A/Q/X/T ceilings, network-attempt and repair caps — **hard limit**; **open risk:** deployment-wide rate/concurrency quota is not selected |
| Saved reports and review records | Unauthorized user or local attacker | Exposed API, copied DB/register, shared token, forged review outcome | Localhost default, bearer authentication for shared deployment, assigned-reviewer/local file permissions — **scope**; UUID and parameterized SQL — **hard limit**; **open risk:** per-user isolation, encryption at rest, retention, and tamper-evident review storage |
| Browser token and API settings | Malicious stored setting or attacker-controlled API host | A changed base URL receives token-bearing requests | Deployment API-host allowlist and loopback-only local HTTP — **scope**; explicit settings test and session-only token — **hard limit**; **open risk:** compromised frontend script can access a session token |
| Browser rendering | Malicious title, rationale, quote, URL, or stored report | Untrusted text rendered as active markup/script | React text escaping; no raw HTML execution — **sandbox**; safe HTTP(S) link schemes and referrer suppression — **scope** |
| Auditability and external reliance | Mistaken user or malicious reviewer | Invalid output is hidden, review history altered, or unapproved result used externally | Persist warnings/recovery/stop events and separate review outcomes — **detection**; mandatory downstream review — **soft limit**; **open risk:** external copying cannot be technically blocked |
| Content privacy | Accidental user disclosure or compromised external provider | Sensitive claim/article sent in provider payload or report export | Minimum necessary planner summaries and pair-only classifier context — **scope**; explicit local export — **scope**; **open risk:** provider retention and complete content-level redaction are unresolved |

**All untrusted-text entry points:** (1) claim, context, approximate date, seed URLs, supplied article titles/bodies/authors/dates/links, and serialized budget fields; (2) API path/query/header values, including UUID, pagination, token, and Origin; (3) Tavily titles, URLs, dates, raw text/Markdown, and embedded links; (4) BullsAI planner, classifier, and repair JSON, including rationales/quotations; (5) saved report JSON when reloaded; (6) connection settings read from the form or browser storage; (7) human review IDs, identities, edits, reasons, citations, and outcomes; (8) provider error text; and (9) server audit text when inspected by an operator. Each is schema/scope checked before use and escaped on display; review input also requires the assigned human's authority. Provider errors become safe categories before logging. Trusted environment configuration remains sensitive and is never added to model context.

## 9. Design defense

**1. Bounded single agent rather than baseline ReAct prompting alone.** ReAct [1] is the published alternative: it interleaves reasoning and external actions. ClaimGraph retains this interaction pattern but rejects relying on prompting as the sole control boundary. The controller owns URL permissions, operation counters, deadline cancellation, and one repair/pair. A multi-agent alternative adds retrieval duplication and coordination without a clear benefit for a 20-source graph.

**2. Evidence validation plus downstream human review rather than automatic use of model labels.** Exact quotations improve auditability but cannot prove independence or truth. Therefore unsupported/conflicting relations become `unclear`, and external reliance requires review when calibrated correctness is absent or below threshold. Following maximum expected utility [2], compare automatic loss `(1−p)L` to review cost `r`: with illustrative `L=60` and `r=6` analyst-minutes, `t=1−r/L=0.90`. The simplified calculation assumes review resolves the error; all external use receives review until calibration supports a narrower policy.

**3. Immutable JSON reports in SQLite rather than a graph database.** At most 20 sources and 190 pairs fit one validated report and an in-memory graph. A separate graph service adds deployment and credential overhead before cross-investigation querying requires it. A separate human review register preserves the original report while recording approved corrections and timeout outcomes. Long-term retention and tamper-evident storage remain named open risks.

[1] Shunyu Yao et al. “ReAct: Synergizing Reasoning and Acting in Language Models.” *ICLR*, 2023, camera-ready v3. [Paper](https://arxiv.org/abs/2210.03629).

[2] Stuart Russell and Peter Norvig. *Artificial Intelligence: A Modern Approach*, 4th US ed., Ch. 16, “Making Simple Decisions.” [Official book page](https://aima.cs.berkeley.edu/); [chapter contents](https://aima.eecs.berkeley.edu/contents.html). The numerical review costs are this project's assumptions.

## 10. AI Use Statement

OpenAI ChatGPT/Codex assisted with organizing the ClaimGraph architecture into the ten required sections, revising component/tool/memory/threat tables, making loop and retry limits explicit, checking transition coverage, and calculating the illustrative human-review threshold. It also helped clarify alternatives and verify the ReAct reference and the AIMA edition/chapter using primary-source pages. Earlier ClaimGraph discussion context informed the provenance scope and bounded investigation design. This review describes architectural choices and requirements; it does not report implementation testing or measured model performance. The team is responsible for reviewing the design, assumptions, citations, and final submission.
