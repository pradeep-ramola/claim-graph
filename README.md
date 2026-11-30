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
| Human-labelled real-news evaluation | Tooling implemented (export, reviews, agreement, metrics); labels pending |
| Configurable React lineage workbench | Implemented |
| Deterministic connection signals (links, outlet credits, wire datelines, copied passages) | Implemented |
| Unretrieved upstream nodes, evidence trails, and plain-language brief | Implemented |
| Claim statements: the exact sentence in which each source states the claim | Implemented |
| Figure differences between statements ("six months" vs "eight months") | Implemented |
| Routed, labelled evidence map and side-by-side Claims view | Implemented |
| Publication dates from page metadata, article URL, or labelled byline | Implemented |
| Classifier and claim check cite numbered sentences, so evidence is always an exact quotation | Implemented |
| Claim check as each source arrives; off-topic sources use no slots and no comparisons | Implemented |
| Claimed period: results about an earlier occasion are left out, and searches start at that period | Implemented |
| Left-out results listed with a reason (earlier occasion, another story, off topic, listing page) | Implemented |
| Each source read as reporting, disputing or only mentioning the claim; the answer and brief use it | Implemented |
| Corrections of the claim check in the UI, scored with `python -m claimgraph.evaluate --claim-checks` | Implemented |
| Two or three phrasings in the first search round; repeated planner searches skipped | Implemented |
| Pairs decided from text evidence without a model call (explicit attribution, long copied passages) | Implemented |
| Provider cache and per-report usage (model calls, tokens, searches, cache hits) | Implemented |
| Background jobs saved in SQLite, cancellation, and streamed progress | Implemented |
| Claim preview, earlier-run comparison, link reviews, and report deletion | Implemented |
| Dates, hedging and attribution read from each claim statement | Implemented |
| Lint, type check, unit tests and a browser smoke test in CI | Implemented |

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
Inspect full text, links, dates, and attribution; check each source against the claim
    ↓
Decide pairs from text evidence where possible; otherwise compare numbered sentences with Buffalo BullsAI
    ↓
Validate source IDs, dependency direction, and cited sentences
    ↓
Replan from discovered citations or unresolved evidence
    ↓
Build the source-lineage graph
    ↓
Persist an evidence-backed report and audit trace
```

Each planning decision depends on the accumulated sources, relationships, discovered links, a list of evidence gaps (no primary source yet, undated sources, outlets credited but not retrieved, off-topic results, the claimed period, and results already left out), today's date, the trace, and remaining budgets. The LLM may propose only schema-validated actions; it picks links to follow by ID from the observed list, so it cannot invent a URL, it can search for coverage older than the earliest source found, and it can limit a search to one site, such as an outlet an article credits but that was not retrieved. The deterministic fallback does that site search first. A conservative deterministic policy takes over if planning fails.

**Comparisons cite sentence numbers.** The classifier receives the most relevant numbered sentences of each article (claim terms, attribution, links, the opening lines) instead of two whole articles, and cites sentence IDs as evidence. Every ID maps to an exact substring of the retrieved text, so evidence can no longer fail verbatim validation, and each call is a fraction of the size. Replies with loose labels or echoed IDs are normalised; a dependency must be backed by a sentence from the article that relies on the other, and may run backwards only when no publication dates fix the order.

**Off-topic results are read on arrival.** In live mode the model checks each candidate against the claim before it takes a source slot. A result that only shares the topic, or does not address the claim at all, is left out: it takes no slot, is never compared, and appears in the report's list of left-out results with the reason. The check reads only the page's own report, so a line in a scores widget, results table or list of other stories does not count, and a participant named more narrowly than in the claim (a national team's A side, a company's subsidiary) still does. Model calls run at temperature 0 (`OPENAI_TEMPERATURE`): in testing, the claim check then gave the same verdict on every repeat, where before a borderline page flipped about one time in three.

**Reports or disputes.** For each source about the claim, the claim check also says what the source's own account does with it: reports it as stated, disputes it (a different winner or outcome, a denial or a correction), or only mentions it. The answer box and the brief use those readings, because matching words alone cannot tell "India beat Australia" from "Australia beat India". A dispute must be stated in a sentence, never in a score line or a caption. A denial that states no outcome must name at least three of the claim's terms. "There is no Apple-Netflix deal" (about the Apple TV app) only mentions a claimed purchase, while "Apple said it has not agreed to buy Netflix" disputes it. Every dispute is confirmed by reading its sentence again on its own with the page's title and date, so a result from another match ("New Zealand beat India") never disputes a claim about India and Sri Lanka. When some sources report the claim and others dispute it, each quoted sentence is read again on its own before the report calls the coverage conflicting. Only a source that disputes the claim makes the answer disputed: two reports that contradict each other on a detail are noted in the answer and the brief, but the answer still says the claim is reported. A live-score page's result for another match once "contradicted" five reports of the right match. Sources that dispute the claim are tagged on the map.

**The claim as the model reads it.** Before a live run, the model rewrites the claim once as a clear sentence ("india lost to srilanka cricket match nov 2026" becomes "India lost to Sri Lanka in a cricket match in November 2026."), and every model step uses that version. A check in code accepts the rewrite only when it keeps every term of the claim and adds none, so no name, number or stage can slip in; otherwise the claim is used as typed. The report keeps the wording typed and shows "Checked as" when the two differ. Casually typed claims had kept one source where the same claim written out kept six or seven.

**How a page is judged.** Every page goes through one settled claim check, the same in runs, the migration and the evaluation. The model reads the page's most telling sentences: those with claim terms (a name typed without spaces, such as "srilanka", still matches "Sri Lanka"), an outcome ("won", "defeated"), attribution, or the opening prose (never a page's menus). A report or dispute drawn from a sentence that states no outcome is read again on its own. For a claim about an outcome, a page that never states one naming the claim's terms, such as a preview or a live score, is about the topic rather than the claim. A page read as off the claim whose outcome sentence names the claim's participants (both teams of a match, say) gets a second look: it is kept when that sentence, read on its own with the page's title and date, reports or disputes the claimed event. The title and date tell an earlier round or another match apart. The claim check judges what a page says, whatever kind of page it is, so a social post or a results page counts. A claim may name the wrong participant, so coverage of the same event that names a different winner disputes it even if it never mentions the claimed one. Hub pages whose titles list a site's sections ("Fixtures, Live Score, Schedule, Points Table & News") are not articles, and pages with identical text count once. An article a site files under a topic or statistics path still counts when its title or address names most of the claim's terms, such as Britannica's `/topic/Twitter` or a data story under `/statistics/…/the-federal-reserve-cut-…`. Player, team and career-stats pages never do. A page is read up to 50,000 characters, and a longer one first loses its link-only lines (menus, contents lists, nav boxes), so its prose survives the cut. Wikipedia's 2024 election page had 59,000 characters of them before it said who won. Such lines are never shown to the model as evidence. An undated page whose title or address dates it inside the claimed period is not ruled out by an older date in its sentences. The WHO's "media briefing – 5 May 2023" also names the emergency's start, 30 January 2020. A block page ("Access Denied", "Just a moment…", "verify you are human") is listed as could not be read, not as off the claim.

**Runs survive a restart.** A job keeps its request, so when the API restarts, a run it was in the middle of starts again from the beginning; the provider cache makes the repeated calls cheap. Only jobs that changed in the last hour start again, and each at most once, so a restart days later or a crash loop never spends provider credits on its own.

**Time limits on every request.** A model call, a search, a page-date lookup or an archive lookup each has a total time limit, not only a limit per network read, so a server that sends a page a byte at a time cannot hold a run past its budget. Each run also gives its provider a deadline of the time budget plus 30 seconds to finish the report: after it, no model or search call starts, and calls in flight are cut off.

**Correcting the claim check.** Every kept source (in its details panel) and every left-out result has buttons to say what the page really does with the claim. Corrections never change the report. `python -m claimgraph.evaluate --claim-checks` scores the saved runs against them, and adding `--live` reads the same pages again with the current claim check, so a prompt or model change is measured on the same pages. Left-out results keep the first 20,000 characters of their text for this.

**Several phrasings at once.** The planner may add up to two other phrasings to a search: the names as news outlets write them, the event's likely name, or a phrasing of its outcome. They run in the same round as long as two searches stay for follow-ups; the form now defaults to four searches. The first round is never limited to particular sites, since nothing is known yet about who covered the event, and a search the planner repeats is skipped.

**Only the claimed occasion counts.** When a claim about a past event names a day, a month or a year ("nov 2026", "26 November 2026", "in 2024"), that is its period. Results published before it describe an earlier occasion and are left out; so are undated results whose own statements are dated outside it. Searches for coverage are limited to the period, from two days before it to 90 days after (never past today), and use general web search rather than the news index, which returned nothing in that window where general search found every report, and the planner and the claim check are told today's date, because the model's knowledge can end before the event. Claims worded about the future ("will", "plans to", "starting in") have no period, so coverage published before the date still counts. Author, tag, profile, stats, fixture and team pages, homepages, section fronts and site pages such as terms or contact are never followed and never kept. When nothing addresses the claim, the brief says so and lists what was read and why each result was left out.

**Some pairs need no model call.** Explicit attribution found in the text (a quoted URL, "according to Reuters", a wire dateline) is accepted directly unless the two statements give different figures, and a verbatim passage of 40 or more words without credit is recorded as unclear, since copying rules out independence.

## Connection signals and evidence trails

The five relationship labels need the BullsAI classifier. Alongside them, `claimgraph/signals.py`
records **observable reuse** that works with or without the model, and every signal carries
quotations that are exact substrings of the retrieved text:

- `cites_link`: an article's body text hyperlinks another source. Navigation menus, "related stories" sections, page footers, links to an outlet's own profile pages, and lists of other stories (three or more list items that each open with a link) are ignored, unless a list line is itself about the claim.
- `credits_outlet`: an attribution sentence names an outlet ("according to Reuters") or the article carries a wire dateline such as `(AP) —`.
- `shared_passage`: two articles from different sites contain the same run of 14+ words verbatim.

Outlets or documents that retrieved articles credit or link, but that were not retrieved
themselves, become **upstream** nodes. Sources joined by dependency edges or signals form an
**evidence trail**; the report's `brief` states how many trails the articles collapse to
(for example "6 articles trace back to 2 evidence trails"), flags copying without credit,
and names what remains unconnected. Signals never establish independence or truth.

## Links between claims

`claimgraph/statements.py` implements the proposal's `extract_claims` and `compare_claims`
steps without the model, so they also work offline:

- **Claim statements.** For every source, the report keeps the sentence in which it states the
  claim, copied exactly from the retrieved text (or the model's verified quotation in live mode).
  A statement that carries at least 75% of the claim's terms is marked as stating the claim;
  weaker matches are shown only as the closest sentence.
- **Figure differences.** When two statements give different figures for the same quantity,
  for example "six months" and "eight months", the report records a `differences` entry that
  quotes both. Years, days of the month, versions and labels such as "Terminal 3" are not
  treated as figures. A difference is an observation, not a verdict: it may be an update, a
  correction or an error, and it never merges evidence trails.

Classified relationships (`independent`, `update`, `contradiction`) also link accounts that do
not share an origin, so the brief no longer calls such sources "unconnected". The earliest dated
source is chosen only among sources that address the claim.

In the UI, every line on the **Map** names its link ("copies 31 words", "independent ✓",
"six → eight months") and is routed through the gaps between cards so it never crosses one. The
**Claims** tab lines up each source's sentence with its figures highlighted, joins linked statements
with arcs, and lists each link from that source's side ("Repeats 31 words from …",
"Differs from …: six → eight months"). Selecting a line, arc or link opens its quoted evidence.

Saved reports from an older analysis are re-analysed automatically when read (tracked by the
report's `analysis_version`), so history gains signals, statements and differences.

Try it without provider keys: in the UI choose **Run the sample story**, or post
`examples/demo-wire-story.json` (fictional outlets) to `/v1/investigations`.

## Relationship labels

- `dependent`: the target relies on evidence from the source.
- `independent`: both sources provide explicitly distinct primary evidence.
- `update`: the target explicitly revises earlier information.
- `contradiction`: the sources make incompatible statements about the same event and time.
- `unclear`: the available evidence cannot establish a relationship safely.

`unclear` is an intentional result, not an error. Different publishers and similar wording are not sufficient evidence of independence.

## Run locally

### With Docker (one command)

Copy `.env.example` to `.env` and fill in the BullsAI and Tavily keys. Then run:

```bash
docker compose up --build
```

Open http://127.0.0.1:5173 for the web interface and http://127.0.0.1:8000/docs for the API. The keys are read from `.env` when the containers start and are never copied into an image. Reports and the provider cache live in the `claimgraph-data` volume. Both ports are bound to this machine only. Live runs need the UB campus network or the UB VPN to reach the BullsAI gateway.

### Without Docker

Python 3.11 or newer is required.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e '.[dev]'
.\.venv\Scripts\python -m uvicorn claimgraph.api:app --host 127.0.0.1 --port 8000
```

Open the interactive API at http://127.0.0.1:8000/docs. The API does not reload on its own: restart it after
changing backend code. To start the API and the web interface together, run `python scripts/dev.py`
(Ctrl+C stops both); it refuses to start if port 8000 or 5173 is already taken.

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

Open http://127.0.0.1:5173. The workbench provides claim entry, a credential-free sample story, recent reports, a summary of how many evidence trails the coverage reduces to, a layered evidence map with a label on every link (hover to trace connections, select to read quoted evidence), a Claims view comparing how each source states the claim, a publication timeline, an evidence list, the agent trace, a copyable Markdown summary, and JSON export.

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
# Optional: 0 by default, so verdicts repeat; leave blank to use the gateway's default.
OPENAI_TEMPERATURE=0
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

Optional request fields include `context`, `approximate_date` (`YYYY-MM-DD`), and `seed_urls`. The planner can send seed URLs and links discovered in retrieved sources to Tavily Extract. It cannot invent extraction targets, and ClaimGraph never fetches article content itself.

**Publication dates.** Tavily returns article text without the page's HTML metadata, where most news
sites record when a story was published. For URLs that Tavily already returned, ClaimGraph makes one
guarded request to read only that publish-date tag (`article:published_time`, JSON-LD `datePublished`,
and similar): HTTPS only, public IP addresses only (no localhost or private networks), at most two
re-validated redirects, a 5-second timeout and a 256 KB read cap; nothing else from the page is kept.
Sites that refuse automated requests (AP does) keep "No date stated". Date precedence is
supplied → page metadata → URL → search index → labelled byline, and the UI shows which one was used.
Set `CLAIMGRAPH_FETCH_DATES=0` to disable these requests entirely.

## API

| Method | Endpoint | Result |
|---|---|---|
| `GET` | `/health` | Liveness and live-configuration presence |
| `GET` | `/v1/workflow` | Code-defined workflow states, transitions, and loop limits |
| `POST` | `/v1/claim-preview` | Terms, date, period and figures the claim will be searched for, wording warnings, split suggestions, earlier runs |
| `POST` | `/v1/investigations` | Run and persist an investigation |
| `POST` | `/v1/investigation-jobs` | Start an investigation in the background |
| `GET` | `/v1/investigation-jobs/{id}` | Job status, progress and the finished report (survives a restart) |
| `GET` | `/v1/investigation-jobs/{id}/events` | Server-sent events with each progress snapshot |
| `POST` | `/v1/investigation-jobs/{id}/cancel` | Stop a job; it saves what it has found so far |
| `GET` | `/v1/investigations?limit=20&offset=0` | Paginated report identifiers |
| `GET` | `/v1/investigations/{id}` | Complete report (older reports are re-analysed in memory; reading never writes) |
| `DELETE` | `/v1/investigations/{id}` | Delete a report and its reviews |
| `GET`, `POST` | `/v1/investigations/{id}/reviews` | Read or add a person's judgement of one link; reviews never change the report |
| `GET`, `POST` | `/v1/investigations/{id}/claim-reviews` | Read or add a person's correction of the claim check for one kept or left-out page |
| `GET` | `/v1/investigations/{id}/graph` | Nodes, annotated relationship edges, connection signals, upstreams, trails, claim statements and figure differences |

Set `CLAIMGRAPH_TOKEN` before exposing the service beyond localhost and send `Authorization: Bearer <token>` to investigation endpoints. The current shared-token and shared-store design is intended for a local team prototype, not a multi-tenant deployment.

## Test and evaluate

```powershell
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m claimgraph.evaluate
cd frontend
npm run lint
npm run build
```

The browser smoke test runs the real UI against a real API with the sample story. It needs Playwright's
Chromium (`pip install -e '.[e2e]'`, then `python -m playwright install chromium`):

```powershell
$env:CLAIMGRAPH_E2E = "1"; .\.venv\Scripts\python -m pytest -q tests/e2e
```

The checked-in evaluation data is synthetic and validates the harness, not real-world accuracy. The proposal's
performance targets require a held-out, human-reviewed news dataset; the tooling for it is in place:

```powershell
python -m claimgraph.labels export --out evaluation/labels/to_label.jsonl   # judgements for two annotators
python -m claimgraph.labels reviews --out evaluation/labels/reviews.jsonl  # in-app reviews as labels
python -m claimgraph.evaluate --labels evaluation/labels/to_label.jsonl     # agreement and accuracy
python -m claimgraph.evaluate --runs                                       # time, cost and resolution of saved runs
python -m claimgraph.evaluate --claim-checks                               # claim check vs people's corrections
python -m claimgraph.evaluate --live-check                                 # fixed live claims and what they must give
python -m claimgraph.evaluate --snapshot before.json                       # then --check-snapshot before.json
python -m claimgraph.migrate                                               # store re-analysed saved reports
```

See [docs/evaluation.md](docs/evaluation.md) for the labelling protocol.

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
| At least 10 tests | `python -m pytest -q` (currently 83 passing tests, plus a browser smoke test) |
| Setup from repository | The PowerShell commands in **Run locally**, followed by `/health` |
| Clean repository | `.env`, virtual environments, caches, SQLite files, `node_modules`, and build output are covered by `.gitignore`; no notebook is required |

## Current limitations and roadmap

- Jobs run in a small in-process pool and are saved to SQLite; a server restart marks unfinished jobs as interrupted rather than resuming them.
- Publication dates, authors, source types, and named attribution may be missing from retrieved material. For undated pages the report shows the Internet Archive's first capture as context only: a capture shows that a page existed, not that it carried the claim then, so it never decides the earliest source.
- Supplied and discovered links can be extracted through Tavily, but inaccessible and paywalled pages remain unavailable.
- Earliest available means earliest dated source in the retrieval scope, not a guaranteed global origin.
- Independent reporting is accepted only with explicit evidence of distinct primary sourcing.
- Real-news accuracy, contradiction/update performance, latency, and provider cost still require formal, human-labelled evaluation; `python -m claimgraph.evaluate --runs` already reports time, cost and resolution for saved runs.

The next milestone is the human-labelled real-news evaluation, using the labelling tools and in-app reviews.

## Documentation

- [Original Milestone 1 proposal](docs/proposal.md)
- [Architecture and design decisions](docs/architecture.md)
- [Requirements traceability](docs/requirements.md)
- [Evaluation protocol](docs/evaluation.md)
- [Local validation record](docs/validation.md)
- [Final demo: presenter script](docs/demo/presenter_script.md) and [course compliance matrix](docs/demo/compliance_matrix.md)
- [Test suite](evaluation/test_suite.json), [held-out claims](evaluation/heldout_checks.json) and [results](evaluation/results/README.md)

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

🚧 **In development** — the agent backend, background jobs and the end-user workbench are operational; the human-labelled evaluation remains in progress.
