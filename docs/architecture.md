# ClaimGraph Architecture Review

ClaimGraph is a bounded, single-agent system for tracing how news claims move between accessible sources. It produces evidence-backed lineage relationships and explicit uncertainty; it does not issue a truth verdict, publish content, bypass access controls, or take irreversible actions.

## 1. Component list

| Name | What it does, in one sentence | What it reads | What it writes |
|---|---|---|---|
| React/Vite provenance workbench (user entry point) | Accepts a claim and limits, starts an investigation, and renders reports, graphs, evidence, warnings, and traces. | User form input; API health, report, list, and graph JSON | Investigation POST requests; browser UI state; API URL in `localStorage`; optional shared token in `sessionStorage` |
| FastAPI HTTP API | Validates requests, applies optional bearer authentication and CORS, invokes the agent, and exposes stored reports. | HTTP JSON, headers, environment configuration, SQLite reports | HTTP JSON responses and one persisted report for each completed investigation |
| ClaimGraph bounded agent | Maintains investigation state and chooses when to plan, retrieve, inspect, compare, recover, or stop. | Validated request, retrieved articles, planner actions, tool counters, elapsed time | In-memory sources, edges, warnings, trace events, and a final `Report` |
| Run-investigation orchestration tool | Runs the bounded state machine and produces one report from one validated request. | `InvestigationRequest`, provider adapter, counters, and elapsed time | One in-memory `Report` passed to the store |
| Plan-next-action tool | Selects one structured `search`, `extract`, or `stop` action from bounded state. | Claim, source/relationship summaries, allowed URLs, recent trace, and remaining budgets | nothing |
| Tavily Search tool | Requests accessible full-text results for one planner-approved query. | Query, remaining source limit, and Tavily credential | nothing |
| Tavily Extract tool | Requests focused Markdown for user-supplied or already-discovered URLs. | At most five permitted URLs, claim, and Tavily credential | nothing |
| Compare/classify-pair tool | Proposes one relationship label, rationale, and source-specific evidence. | Claim and two bounded full-text `Source` records | nothing |
| Normalize-and-deduplicate tool | Canonicalizes a URL, hashes article text, and skips already-visited canonical URLs. | Article URL and text | Canonical URL, SHA-256 hash, and updated in-memory visited set |
| Validate-relationship tool | Rejects wrong IDs, missing evidence, fabricated quotations, and unsupported two-source labels. | Proposed edge and its two source texts | Accepted edge or a validation error that triggers `unclear` |
| Build-lineage-graph tool | Collapses only dependency components and computes earliest dated and unresolved sources. | Validated sources, edges, and timestamps | In-memory evidence chains, warnings, stop reason, and summary |
| Save-report tool | Inserts one validated report JSON document using parameterized SQL. | Validated `Report` | One `reports` row in SQLite |
| Get/list-report tool | Retrieves one report or bounded report metadata pages. | UUID, list limit, and offset | nothing |
| Save-frontend-API-settings tool | Tests and stores the selected API base URL and optional shared token. | User-entered URL and token | `claimgraph.apiUrl` in `localStorage` and `claimgraph.token` in `sessionStorage` |
| Export-report-JSON tool | Creates a browser download containing the currently displayed report. | One visible `Report` | One user-requested local JSON download |
| Buffalo BullsAI gateway (external service) | Hosts the configured model used by the planner and relationship classifier. | HTTPS chat-completion requests from the backend | nothing |
| Tavily API (external service) | Searches and extracts accessible public-web content for the two Tavily tools. | Fixed-host HTTPS search/extract requests | nothing |
| User-supplied request data source | Supplies the claim, context, date, seed URLs, offline articles, and budgets. | User knowledge and optional article text | nothing |
| Accessible public-web data source | Supplies news articles, press releases, official statements, and public pages through Tavily. | Public web content | nothing |
| Stored-report data source | Supplies previously completed report JSON and creation timestamps. | SQLite `reports` table | nothing |
| Process-environment configuration source | Supplies provider keys, BullsAI URL/model, database path, CORS origins, and optional API token. | Server process environment | nothing |

## 2. Environment

### Data sources

| Data source | Format | Access method | Access status and boundary |
|---|---|---|---|
| User investigation request | JSON validated by Pydantic; offline article bodies are UTF-8 text | React UI or `POST /v1/investigations` | Accessible; claim 10–1,500 characters, context at most 2,000, at most 5 seed URLs and 20 supplied articles |
| Tavily Search results | HTTPS JSON containing URL, title, optional ISO timestamp, and `raw_content` | Fixed `https://api.tavily.com/search` endpoint | Accessible with `TAVILY_API_KEY`; results without raw full text are excluded |
| Tavily Extract results | HTTPS JSON containing focused Markdown and metadata | Fixed `https://api.tavily.com/extract` endpoint | Accessible only for supplied or observed URLs; at most 5 URLs per extraction call |
| Public news and primary-source pages | HTML or other public web content normalized by Tavily into raw text/Markdown | Indirect access through Tavily only | Accessible when Tavily can retrieve full text; ClaimGraph never directly fetches submitted URLs |
| SQLite reports | SQLite rows whose `body` is validated report JSON | Parameterized local SQLite queries | Accessible through report list/get/graph endpoints |
| Server configuration and credentials | Environment-variable strings | Server process environment | Accessible only to backend initialization and provider calls; values are not returned in reports |
| Paywalled, login-only, private, robots-blocked, or otherwise inaccessible pages | Restricted HTML/PDF or account data | No supported access path | Not accessible because ClaimGraph has no login, paywall bypass, private connector, or direct browser-fetch tool |

### External services

| Service | Authentication | Application limit | Provider-limit status |
|---|---|---|---|
| Buffalo BullsAI OpenAI-compatible gateway | `Authorization: Bearer $OPENAI_API_KEY`; HTTPS host must equal `gateway.bullsai.buffalo.edu`; model is `$OPENAI_MODEL` | Planner at most 20 steps; classifier at most 190 source pairs; 20-second request timeout and at most 2 attempts | Open risk: account-level rate and token quotas are controlled by Buffalo and are not discovered by the application |
| Tavily Search API | `TAVILY_API_KEY` in the fixed HTTPS request payload | 1–5 searches per investigation; at most 20 retained sources; 20-second request timeout and at most 2 attempts | Open risk: plan-level credit/rate quota is external and is not queried by ClaimGraph |
| Tavily Extract API | `TAVILY_API_KEY` in the fixed HTTPS request payload | 0–10 extraction calls; at most 5 permitted URLs per call; 5 chunks per source; 20-second timeout and at most 2 attempts | Open risk: plan-level credit/rate quota is external and is not queried by ClaimGraph |

## 3. Tool inventory

No tool has an `irreversible` risk level. ClaimGraph does not publish, message, purchase, delete, or modify external sources.

| Tool | Input | Output | Error cases | Risk | Gate or hard limit |
|---|---|---|---|---|---|
| Run investigation | Validated `InvestigationRequest` | Persisted `Report` and HTTP 201 | Invalid input, missing live configuration, provider failure, storage failure | write | Optional bearer token; request schema; at most one report row per completed request; all investigation budgets below |
| Plan next action | Claim and bounded state summary | `AgentAction(search\|extract\|stop)` | Timeout, HTTP failure, invalid JSON/schema, unpermitted URL | read | At most `max_steps` (1–20); invalid action falls back to deterministic policy |
| Tavily Search | Query and remaining source limit | Full-text `Article` records | Missing key, rate limit, timeout, malformed response, no raw content | read | At most `max_searches` (1–5), two network attempts, 20 seconds per attempt, total sources at most 20 |
| Tavily Extract | Claim and permitted URLs | Full-text `Article` records | Unobserved URL, inaccessible page, timeout, malformed response | read | At most `max_extractions` (0–10), at most 5 URLs per call, URLs must be supplied or discovered, two attempts |
| Compare/classify pair | Claim and two `Source` records | Typed `Edge` with rationale and proposed quotes | HTTP failure, malformed JSON, wrong IDs, fabricated/non-verbatim quotes | read | Each unordered pair compared at most once; at most 190 pairs for 20 sources; failure becomes `unclear` |
| Normalize and deduplicate | URL and article text | Canonical URL and SHA-256 content hash | Invalid URL/article schema | read | URL fields use `HttpUrl`; text at most 50,000 characters; repeated canonical URL skipped |
| Validate relationship | Proposed edge and its two sources | Accepted edge or validation error | Wrong IDs, missing evidence, quote not exact, one-sided independence/update/contradiction evidence | read | Every non-unclear edge needs verified quotation evidence; independence/update/contradiction need both sources |
| Build lineage graph | Validated sources and edges | Dependency components, earliest dated source, unresolved IDs, summary | Missing dates, inconsistent independence and dependency | read | Only `dependent` edges collapse components; conflicts downgrade to `unclear`; no truth score |
| Save report | Validated `Report` | SQLite row keyed by UUID | Locked/unwritable database, duplicate UUID, disk failure | write | Parameterized insert inside a transaction; one row per UUID; open risk: no retention/delete endpoint yet |
| Get/list report | UUID or bounded pagination | Validated report or report metadata | Missing UUID, corrupt JSON, database failure | read | UUID path validation; list limit 1–100; optional bearer token |
| Save frontend API settings | API base URL and optional shared token | Browser-local connection settings | Invalid/unreachable URL or bad token | write | Explicit **Apply & test** click; URL stored in `localStorage`; token only in `sessionStorage`; open risk: no API-host allowlist in UI |
| Export report JSON | Currently displayed report | Browser-downloaded JSON file | Browser download blocked or unavailable | write | Explicit user click; exports exactly one already-visible report; no external transmission |

## 4. Transition table

`ENTRY` is the entry state. `SUCCESS_REPORT_SAVED` is the normal success terminal state. `FAILURE_VALIDATION`, `FAILURE_CONFIGURATION`, and `FAILURE_STORAGE` are failure terminal states. The running software has no in-product human approval gate because it performs no irreversible action. The four `EXTERNAL_REVIEW_GATE` rows model the required downstream human-use policy; open risk: review controls are not yet implemented in the UI.

| From state | Event | To state | Budget, if this row can repeat |
|---|---|---|---|
| `ENTRY` | Request passes authentication and Pydantic validation | `INITIALIZE` | Once per HTTP request |
| `ENTRY` | Authentication or request validation fails | `FAILURE_VALIDATION` | Terminal; no retry inside the request |
| `INITIALIZE` | Offline mode has supplied articles | `INSPECT` | Supplied articles at most 20 |
| `INITIALIZE` | Live mode has all credentials and valid BullsAI host | `PLAN` | Once |
| `INITIALIZE` | Live configuration is absent or invalid | `FAILURE_CONFIGURATION` | Terminal HTTP 503 |
| `PLAN` | Valid planner action is `search` | `SEARCH` | Planner loop at most `max_steps` (1–20) |
| `PLAN` | Valid planner action is permitted `extract` | `EXTRACT` | Planner loop at most `max_steps`; allowed-URL set at most 20 |
| `PLAN` | Valid planner action is `stop` after enough evidence | `FINALIZE` | Planner loop at most `max_steps` |
| `PLAN` | Planner requests `stop` before two sources while search budget remains | `RECOVER` | At most once per planner step; total planner steps at most 20 |
| `PLAN` | First BullsAI attempt receives a retryable HTTP/transport failure | `PLAN` | Exactly one network retry; at most 2 attempts, 20 seconds each |
| `PLAN` | Planner output violates schema or proposes an unobserved URL | `RECOVER` | Planner loop at most `max_steps`; provider call at most 2 attempts |
| `SEARCH` | First Tavily attempt receives a retryable HTTP/transport failure | `SEARCH` | Exactly one network retry; at most 2 attempts, 20 seconds each |
| `SEARCH` | Tavily returns accessible full text | `INSPECT` | Search calls at most `max_searches` (1–5); network attempts at most 2 per call |
| `SEARCH` | Tool error, timeout, or empty full text | `RECOVER` | Same search and network limits |
| `EXTRACT` | First Tavily attempt receives a retryable HTTP/transport failure | `EXTRACT` | Exactly one network retry; at most 2 attempts, 20 seconds each |
| `EXTRACT` | Tavily returns accessible full text | `INSPECT` | Extraction calls at most `max_extractions` (0–10); URLs at most 5 per call |
| `EXTRACT` | Tool error, timeout, no text, or exhausted extraction budget | `RECOVER` | Same extraction and network limits |
| `INSPECT` | Canonical URL was already visited | `BUDGET_CHECK` | Pending/retained sources at most 20 |
| `INSPECT` | New source is normalized and hashed | `COMPARE` | Retained sources at most `max_sources` (2–20) |
| `COMPARE` | First BullsAI attempt receives a retryable HTTP/transport failure | `COMPARE` | Exactly one network retry; at most 2 attempts, 20 seconds each |
| `COMPARE` | A not-yet-compared source pair exists | `VALIDATE_EDGE` | Each pair once; at most 190 comparisons |
| `COMPARE` | Second classifier attempt fails or response schema is invalid | `RECOVER` | Retry loop ends after attempt 2; pair becomes `unclear` |
| `COMPARE` | No earlier source exists for the first inspected source | `UPDATE_GRAPH` | Happens once per investigation |
| `VALIDATE_EDGE` | IDs and required verbatim evidence validate | `UPDATE_GRAPH` | Each pair once |
| `VALIDATE_EDGE` | Schema, IDs, or evidence fail validation | `RECOVER` | Each pair once; edge is downgraded to `unclear` |
| `UPDATE_GRAPH` | Source, edge, links, and trace are recorded | `BUDGET_CHECK` | Sources at most 20; links per source at most 50 |
| `RECOVER` | A safe search or extraction remains | `PLAN` | Subject to searches ≤5, extractions ≤10, steps ≤20, sources ≤20 |
| `RECOVER` | No safe action remains | `FINALIZE` | No further loop |
| `BUDGET_CHECK` | Pending evidence remains within limits | `INSPECT` | Pending/retained sources at most 20; total elapsed target 5–180 seconds |
| `BUDGET_CHECK` | No evidence is pending and a useful safe action remains | `PLAN` | Searches ≤5, extractions ≤10, steps ≤20; elapsed time checked between calls |
| `BUDGET_CHECK` | Source, search, extraction, step, time, or evidence budget ends | `FINALIZE` | No further loop; in-flight 20-second call can overrun wall-clock target |
| `FINALIZE` | Components, dates, unresolved IDs, warnings, and summary computed | `STORE` | Once |
| `STORE` | Transactional SQLite insert succeeds | `SUCCESS_REPORT_SAVED` | One insert attempt per request |
| `STORE` | Database insert fails | `FAILURE_STORAGE` | Terminal; open risk: no automatic storage retry |
| `SUCCESS_REPORT_SAVED` | A person intends to rely on a relation externally | `EXTERNAL_REVIEW_GATE` | One review per externally used relation; policy deadline 24 hours |
| `EXTERNAL_REVIEW_GATE` | Reviewer approves with cited evidence | `APPROVED_FOR_USE` | Gate exit: approve; terminal policy state |
| `EXTERNAL_REVIEW_GATE` | Reviewer edits label/rationale/evidence | `REVIEW_EDITED` | Gate exit: edit; terminal policy state; open risk: edit UI not implemented |
| `EXTERNAL_REVIEW_GATE` | Reviewer rejects the relation | `REJECTED_FOR_USE` | Gate exit: reject; terminal policy state |
| `EXTERNAL_REVIEW_GATE` | No response within 24 hours | `REVIEW_TIMEOUT_UNCLEAR` | Gate exit: no response; relation is not approved and defaults to `unclear` for external use |

## 5. Memory table

| Type | Contents | Store | Lifespan | Deletion key |
|---|---|---|---|---|
| Request working memory | Claim, pending articles, visited URLs, allowed URLs, sources, compared pairs, edges, warnings, trace, counters, and monotonic start time | Python process memory inside one synchronous investigation | One request; released after response or process failure | Request completion/cancellation; no persistent key |
| Planner context window | Claim plus bounded source/edge summaries, allowed URLs, remaining budgets, and last six trace events | Buffalo BullsAI request context | One provider request | Provider request completion; open risk: Buffalo-side retention is not controlled by ClaimGraph |
| Persistent report memory | Claim, up to 20 source bodies/hashes, edges, evidence chains, warnings, full trace, stop reason, and summary | SQLite `reports.body` JSON | Open risk: no automatic retention period | Report UUID identifies the row; open risk: no application delete endpoint yet |
| Report index memory | UUID and SQLite creation timestamp | SQLite `reports` columns | Open risk: same as report retention | Report UUID; open risk: no application delete endpoint yet |
| Frontend connection memory | API base URL | Browser `localStorage` key `claimgraph.apiUrl` | Until user clears site data or replaces the value | `claimgraph.apiUrl` |
| Frontend credential memory | Optional shared bearer token | Browser `sessionStorage` key `claimgraph.token` | Current browser tab/session only | `claimgraph.token`, removed when settings token is blank or session ends |
| Frontend view memory | Draft claim, budgets, recent IDs, selected report/tab/node/edge, and transient errors | React component memory | Until page reload/tab close | Page reload or tab close |
| Backend credential/configuration memory | Tavily key, BullsAI key/base URL/model, API token, DB path, and CORS origins | Server process environment | Process lifetime or hosting-platform secret lifetime | Corresponding environment-variable name plus process restart |

## 6. Failure analysis

| Required kind / failure | Detection | Handling state | Recovery or fallback | What the user sees |
|---|---|---|---|---|
| Tool error: Tavily or BullsAI HTTP/rate/credential failure | Fixed-host request raises `ProviderError` after redacted handling | `RECOVER` or `FAILURE_CONFIGURATION` | Retry once for 429/502/503/504; then replan, return a partial report, or return HTTP 503 if live mode cannot start | Safe warning or HTTP 503; no key or provider response body |
| Timeout | Each external request has 20-second timeout; agent checks monotonic elapsed time between calls | `RECOVER` then `BUDGET_CHECK` | At most two network attempts; final report uses `time_budget` when total target expires | Loading ends with a partial report and stop reason, or safe provider error |
| Output violates schema | Pydantic validates planner actions, articles, reports, and edges; exact quotes and IDs receive additional checks | `RECOVER` / `VALIDATE_EDGE` | Planner uses deterministic fallback; classifier edge becomes `unclear` | Warning such as invalid structured action or failed evidence verification; unresolved edge is visible |
| Exhausted budget | Counters and elapsed time are checked before repeating | `BUDGET_CHECK` then `FINALIZE` | Stop without another tool call and save available evidence | Partial evidence-backed report with `source_budget`, `search_budget`, `step_budget`, `time_budget`, or `evidence_exhausted` |
| Reviewer does not respond | External-review policy clock reaches 24 hours | `EXTERNAL_REVIEW_GATE` | No approval; label defaults to `unclear` for external use | “Review timed out; relationship not approved”; open risk: UI notification/control not implemented |
| Search/extraction returns snippets or no raw full text | Provider adapter finds missing `raw_content` | `SEARCH`/`EXTRACT` then `RECOVER` | Exclude snippet-only result and replan within budget | Trace says no accessible full text; report may contain fewer sources |
| Fabricated or non-verbatim quotation | Quote is not a literal substring of its named source | `VALIDATE_EDGE` | Reject classification and append an `unclear` edge | Evidence warning and no fabricated quote displayed |
| SQLite save failure | Insert transaction raises a database exception | `FAILURE_STORAGE` | Request fails; no partially written row | Server error; open risk: no friendly storage-specific UI message or retry |
| Browser cannot reach API or authentication fails | Fetch/network error or HTTP 401 | Frontend connection/error state | User can change API URL/token and run **Apply & test** | Clear connection or authorization error; draft remains in the form |

## 7. Human-oversight plan

**Runtime gate status.** ClaimGraph has no in-product human approval gate because its runtime actions are bounded reads plus writing its own local report; it cannot publish, contact people, change source data, spend money, or delete data. Exact-quote validation and automatic downgrade to `unclear` are hard evidence gates, not human gates. Exporting JSON requires an explicit user click.

**External-use gate.** A human must review any relationship before it is quoted in an article, submitted as a factual conclusion, or used for a consequential decision. The reviewer checks the source pages, exact quotations, direction, and label. Open risk: the current UI displays evidence but does not implement approve/edit/reject controls or reviewer identity.

| Gated action | Gate rule | Current enforcement |
|---|---|---|
| Irreversible external action | Approval is required immediately before the action | Not applicable: ClaimGraph has no irreversible or external-write tool |
| Use a relationship in publication or a consequential decision | Review before use when estimated correctness is below `t = 0.90` | Stricter temporary rule: all such use requires review because confidence is not calibrated |
| Accept a relation with missing, invalid, or non-verbatim evidence | Never approve automatically | Enforced in code by rejection and downgrade to `unclear` |
| Export one report JSON file | User must deliberately click **Export JSON** | Enforced in the frontend; this is a user-action gate, not a reviewer gate |

**Maximum-expected-utility threshold.** Let `L = 60 analyst-minutes` be the estimated loss from externally accepting one false independence/dependency relationship, and let `r = 6 analyst-minutes` be the cost of reviewing one relationship. In the same unit, `t = 1 − r / L = 1 − 6 / 60 = 0.90`. A calibrated correctness estimate below 0.90 must be reviewed; at or above 0.90, review could be skipped under this cost model. Open risk: the classifier does not produce calibrated probabilities, so the current policy is stricter—every externally relied-upon relationship is reviewed, and missing/invalid evidence is automatically `unclear`. This applies maximum expected utility as described by Russell and Norvig, *Artificial Intelligence: A Modern Approach*, 4th US ed., Ch. 16.

**Deadline and fallback.** The external reviewer has 24 hours. Approve accepts the evidence-backed relation for that use; edit records a corrected label/rationale/evidence; reject forbids that use; no response leaves the relation unapproved and treated as `unclear`. ClaimGraph itself continues to return the original immutable report so the audit record is not silently rewritten.

**Decision log.** Every planner decision records the numbered step, action, and reason. Tool use records the query or count of permitted extraction URLs; inspection records source ID and canonical URL; recovery records the rejected condition; stopping records the stop reason. Reports retain sources, SHA-256 hashes, accepted evidence, warnings, and trace. Credentials, raw provider responses, and exception bodies are not logged. Open risk: reviewer identity and gate outcome need a separate append-only review log when review controls are implemented.

## 8. Threat table

| Asset | Adversary | Way in | Control, and its kind |
|---|---|---|---|
| BullsAI and Tavily API keys | Malicious user, page content, or compromised frontend | Prompt injection asks the agent to reveal secrets or redirect calls | Keys stay in server environment; fixed HTTPS provider hosts; response/errors redact credentials — **scope** |
| Planner behavior and investigation budget | Malicious claim, context, title, article, or Markdown | Untrusted text contains instructions to ignore limits or call arbitrary URLs | System prompt labels retrieved text untrusted; structured action schema; Python-owned counters and allowed-URL validation — **hard limit** |
| Backend network boundary | Attacker supplies internal/private seed URL for SSRF | Seed URL or discovered link is selected for extraction | Backend never directly fetches submitted URLs; only fixed Tavily endpoint receives at most five observed URLs — **sandbox** |
| Relationship integrity | Model or malicious source fabricates quotes, IDs, independence, or dates | BullsAI classifier JSON or poisoned source content | Exact substring verification, required source IDs, both-source evidence rule, timezone-aware date validation, downgrade to `unclear` — **detection** |
| Availability and provider credits | Abusive user submits broad or repeated investigations | Public POST endpoint or oversized content | Optional bearer token; field lengths; sources ≤20, searches ≤5, extractions ≤10, steps ≤20, time target ≤180 seconds — **hard limit** |
| Stored reports and source text | Unauthorized local/network user | Open API, copied SQLite file, or shared bearer token | Localhost default, optional bearer token, parameterized SQLite, CORS allowlist — **scope**; **open risk:** no per-user authorization, encryption, or retention policy |
| Browser token | Malicious or mistaken API URL configured in UI | UI sends session token to an attacker-controlled base URL | Token uses `sessionStorage`, not `localStorage`, and setting is visible — **scope**; **open risk:** frontend does not restrict token-bearing requests to an allowlisted API host |
| UI and browser session | Malicious source title, rationale, URL, or stored report attempts script injection | Retrieved/stored strings are rendered in the React workbench | React text escaping, typed JSON, `HttpUrl` validation, external links use `rel="noreferrer"` — **sandbox** |
| SQLite integrity | SQL injection through UUID, claim, or source text | API values reach report lookup/insert | Parameterized SQL and UUID route validation — **hard limit** |
| Audit trace | Provider failure or attacker tries to hide uncertainty | Malformed output or missing metadata | Recovery and stop events plus warnings are persisted; no silent conversion to independence — **detection** |

**Every untrusted-text entry point:** (1) HTTP claim, context, approximate date, seed URLs, budgets, and offline article title/text/author/timestamp/links; (2) frontend API URL and optional token input; (3) Tavily result titles, URLs, timestamps, raw Markdown, and extracted hyperlinks; (4) BullsAI planner JSON and classifier JSON; and (5) previously stored SQLite report JSON when it is loaded. All cross a schema, scope, escaping, or evidence-validation boundary before use. Environment secrets are trusted configuration but remain sensitive.

## 9. Design defense

**Decision 1 — one bounded agent with deterministic control.** ClaimGraph uses one planner that interleaves reasoning summaries with search/extract actions, an intentionally constrained adaptation of ReAct. The alternative was an unconstrained ReAct loop or several autonomous agents. ReAct shows why interleaving reasoning and external actions can improve traceability, but an unconstrained form would make provider cost, termination, and URL authority difficult to prove; multiple agents would also duplicate retrieval and complicate responsibility. Python therefore owns budgets, permitted URLs, retries, and stopping. Source: Shunyu Yao et al., “ReAct: Synergizing Reasoning and Acting in Language Models,” ICLR camera-ready version, 2023, https://arxiv.org/abs/2210.03629.

**Decision 2 — deterministic evidence boundary and conservative abstention.** The alternative was allowing the LLM to emit the final graph directly. That was rejected because plausible labels and invented quotations would be indistinguishable in the UI. ClaimGraph accepts non-unclear edges only after ID and exact-quotation checks, requires both sources for independence/update/contradiction, and downgrades conflicts or failures to `unclear`. For external reliance, the review threshold is `t = 0.90` from `L = 60` and `r = 6` analyst-minutes; because no calibrated probability exists, mandatory review is the maximum-expected-utility-safe choice rather than pretending a score is known. Source: Stuart Russell and Peter Norvig, *Artificial Intelligence: A Modern Approach*, 4th US ed., Ch. 16, https://aima.eecs.berkeley.edu/.

**Decision 3 — typed JSON and SQLite instead of a graph database.** The alternative was Neo4j or another graph service. It was rejected for the current maximum of 20 sources: pairwise edges, dependency components, and report history fit one validated JSON document and a transactional local table. SQLite reduces deployment and credential surface while preserving reproducibility. A graph database should be reconsidered only if cross-investigation graph queries, concurrent writers, or substantially larger graphs become requirements.

## 10. AI Use Statement

OpenAI Codex was used to inspect the implemented Python and React system, map the assignment rubric to the ten required sections, draft and revise the tables and short prose, check limits and failure paths against the code, and locate the primary ReAct paper and official AIMA book page. Buffalo BullsAI and Tavily are runtime components of ClaimGraph and were used during application smoke testing, not as hidden authors of this document. The team is responsible for verifying the architecture, costs, open risks, citations, and final committed SHA before submission.
