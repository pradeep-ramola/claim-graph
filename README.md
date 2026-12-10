# ClaimGraph — News Claim Lineage Agent

ClaimGraph is an agentic AI system that investigates **where a news claim came from and how reports share evidence**. It searches accessible web sources, follows discovered attribution signals, compares reports, and produces an evidence-backed source-lineage graph without issuing a truth verdict.

When the same claim appears across many outlets, article count alone does not establish independent confirmation. ClaimGraph distinguishes verified dependency, supported independence, updates, contradictions, and unresolved relationships while preserving the evidence and investigation trace behind every accepted result.

## Core goals

These are the goals as proposed. Only some of them were measured; see **What was evaluated** below.

- Identify the earliest available dated source within the retrieved evidence.
- Distinguish independent reporting from repeated or syndicated reporting.
- Trace citation and source dependencies between articles.
- Detect contradictions, corrections, and meaningful updates.
- Represent source relationships through a claim-lineage graph.
- Produce an evidence-backed report and explicitly preserve uncertainty.

## What was evaluated

The evaluation measured **the claim check** (is a page about the claim; does it report, dispute or only mention it), **the answer** a whole run gives on held-out claims, **the refusals** (private links, other model gateways, invented links and quotations, the deadline) and **the effect of planted instructions** on the claim check. **Source lineage was not evaluated**: there is no human-labelled set of source pairs, so the relationship labels, the earliest observed source and contradiction detection have no accuracy figure. Treat lineage labels as proposals with quoted evidence. The figures and their caveats are in [evaluation/results/README.md](evaluation/results/README.md) and Section 4 of the [final report](docs/report.md).

## What is built

| Area | Status |
|---|---|
| Bounded agent loop: BullsAI planner (search, extract, stop), budgets and the workflow graph owned by code | Done |
| Claim check on every page: about the claim or not; reports, disputes or only mentions it; quoted sentence checked in code | Done; measured |
| Refusals: private links, out-of-scope input (questions, requests to write or explain), other model gateways, unseen links, invented quotations, the provider deadline | Done; 22 must-refuse tests |
| Relationship labels between reports, connection signals, evidence trails, claim statements and figure differences | Done; lineage accuracy not measured |
| React workbench: claim preview, streamed and stoppable runs, evidence map, corrections and reviews | Done |
| Storage: SQLite reports, jobs that survive a restart, provider cache | Done |
| Evaluation: test suite, two held-out sets, live checks with intervals, version comparison, injection check, two annotators with Cohen's kappa | Done |
| Docker, CI (Ruff, ESLint, pytest, browser smoke test) | Done |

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

## Prerequisites

- **Docker** with Docker Compose v2 (Docker Desktop on Windows or macOS) for the one-command start.
- **A BullsAI API key** and the UB campus network or the UB VPN. Every model call goes through the Buffalo BullsAI gateway (`https://gateway.bullsai.buffalo.edu/v1`); the model is **`openai/gpt-oss-20b`** at temperature 0.
- **A Tavily API key** with credits, for web search and page extraction.
- Without Docker: Python 3.11 or newer and Node.js 20 or newer.

`.env.example` lists the settings: `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, `TAVILY_API_KEY` and optional ClaimGraph settings. `.env` is never committed and never copied into an image.

## Run locally

### With Docker (one command)

Copy `.env.example` to `.env` and fill in the BullsAI and Tavily keys. Then run:

```bash
docker compose up --build
```

Open http://127.0.0.1:5173 for the web interface and http://127.0.0.1:8000/docs for the API. The keys are read from `.env` when the containers start and are never copied into an image. Reports and the provider cache live in the `claimgraph-data` volume. Both ports are bound to this machine only. Live runs need the UB campus network or the UB VPN to reach the BullsAI gateway.

### Without Docker

Python 3.11 or newer is required. Commands are given for Windows PowerShell and for bash (macOS, Linux, Git Bash).

```powershell
# PowerShell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e '.[dev]'
.\.venv\Scripts\python -m uvicorn claimgraph.api:app --host 127.0.0.1 --port 8000
```

```bash
# bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m uvicorn claimgraph.api:app --host 127.0.0.1 --port 8000
```

Open the interactive API at http://127.0.0.1:8000/docs. The API does not reload on its own: restart it after
changing backend code. To start the API and the web interface together, run `python scripts/dev.py`
(Ctrl+C stops both); it refuses to start if port 8000 or 5173 is already taken.

The server automatically reads a repository-local `.env` for development while
preserving values already set in the shell. Provider credentials remain on the
backend and are never exposed to the browser.

### Web interface

The UI is a separate React/Vite application in `frontend/`. Keep the API running in one terminal, then start the frontend in a second terminal:

```bash
# the same in PowerShell and bash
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
# PowerShell
$payload = Get-Content examples/offline.json -Raw
$report = Invoke-RestMethod http://127.0.0.1:8000/v1/investigations `
  -Method Post -ContentType application/json -Body $payload
$report | ConvertTo-Json -Depth 20
Invoke-RestMethod "http://127.0.0.1:8000/v1/investigations/$($report.id)/graph"
```

```bash
# bash (uses jq to read the JSON)
id=$(curl -s -X POST http://127.0.0.1:8000/v1/investigations \
  -H 'Content-Type: application/json' --data @examples/offline.json | tee report.json | jq -r .id)
curl -s "http://127.0.0.1:8000/v1/investigations/$id/graph" | jq .
```

### Live configuration

Create the ignored local configuration file and add the keys issued to your team:

```powershell
# PowerShell
Copy-Item .env.example .env
code .env
```

```bash
# bash
cp .env.example .env
${EDITOR:-nano} .env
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

```bash
# bash
curl -s -X POST http://127.0.0.1:8000/v1/investigations -H 'Content-Type: application/json' \
  -d '{"claim": "Your specific news claim here", "mode": "live", "max_sources": 4, "max_searches": 2,
       "max_extractions": 2, "max_steps": 6, "max_seconds": 90}'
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
# PowerShell
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m claimgraph.evaluate
cd frontend; npm run lint; npm run build
```

```bash
# bash
.venv/bin/python -m ruff check .
.venv/bin/python -m pytest -q
.venv/bin/python -m claimgraph.evaluate
(cd frontend && npm run lint && npm run build)
```

The suite has 177 tests, plus a browser smoke test that runs the real UI against a real API with the sample
story. The smoke test needs Playwright's Chromium (`pip install -e '.[e2e]'`, then `python -m playwright install chromium`):

```powershell
# PowerShell
$env:CLAIMGRAPH_E2E = "1"; .\.venv\Scripts\python -m pytest -q tests/e2e
```

```bash
# bash
CLAIMGRAPH_E2E=1 .venv/bin/python -m pytest -q tests/e2e
```

The evaluation commands below are the same in both shells (use the virtual environment's Python). The live
ones make paid Tavily and BullsAI calls; prefix them with `CLAIMGRAPH_CACHE=0` (bash) or set
`$env:CLAIMGRAPH_CACHE = "0"` (PowerShell) so repeated runs are not answered from the cache.

```bash
python -m claimgraph.evaluate --live-check                                  # development checks N-01 to H-03
python -m claimgraph.evaluate --live-check evaluation/heldout_checks.json   # held-out claims HO-01 to HO-10
python -m claimgraph.evaluate --live-check evaluation/heldout2_checks.json  # held-out claims HO2-01 to HO2-20
python -m claimgraph.evaluate --live-check --only N-08,H-03 --repeat 5      # chosen checks, each five times
python -m claimgraph.evaluate --claim-checks --live --compare                # claim check, saved runs vs current code
python -m claimgraph.evaluate --injection-check                             # planted instructions in labelled pages
python -m claimgraph.evaluate --runs                                        # time, cost and resolution of saved runs
python -m claimgraph.labels export --out evaluation/labels/to_label.jsonl    # judgements for two annotators
python -m claimgraph.evaluate --labels evaluation/labels/to_label.jsonl      # agreement (Cohen's kappa) and accuracy
python -m claimgraph.evaluate --snapshot before.json                        # then --check-snapshot before.json
python -m claimgraph.migrate                                                # store re-analysed saved reports
```

The synthetic pairs (`python -m claimgraph.evaluate` with no options) are a smoke test of the harness, not an
accuracy figure. See [docs/evaluation.md](docs/evaluation.md) for the labelling protocol and
[evaluation/results/README.md](evaluation/results/README.md) for every measured result.

## Demo

The final demo (December 2, 2026) is in [docs/demo/](docs/demo/): the slides
(`ClaimGraph_final_demo_v2.pptx`, and `demo_slides.pdf`), the presenter script and the course compliance
matrix. To show a live run's trace from a terminal with the API running:

```powershell
# PowerShell
$payload = Get-Content examples/checkpoint-live.json -Raw
$report = Invoke-RestMethod http://127.0.0.1:8000/v1/investigations `
  -Method Post -ContentType application/json -Body $payload
$report.trace | Format-Table sequence, action, state, next_state
Invoke-RestMethod http://127.0.0.1:8000/v1/workflow | ConvertTo-Json -Depth 5
```

```bash
# bash
curl -s -X POST http://127.0.0.1:8000/v1/investigations -H 'Content-Type: application/json' \
  --data @examples/checkpoint-live.json | jq -r '.trace[] | [.sequence, .action, .state, .next_state] | @tsv'
curl -s http://127.0.0.1:8000/v1/workflow | jq .
```

If `CLAIMGRAPH_TOKEN` is configured, add `-Headers @{Authorization="Bearer $env:CLAIMGRAPH_TOKEN"}`
(PowerShell) or `-H "Authorization: Bearer $CLAIMGRAPH_TOKEN"` (bash) to the investigation request.
Never display `.env` or provider keys during a demo.

## Limitations

- Jobs run in a small in-process pool and are saved to SQLite. After a restart, a job that changed in the last hour starts again from the beginning, once; older unfinished jobs are marked interrupted.
- Publication dates, authors, source types, and named attribution may be missing from retrieved material. For undated pages the report shows the Internet Archive's first capture as context only: a capture shows that a page existed, not that it carried the claim then, so it never decides the earliest source.
- Supplied and discovered links can be extracted through Tavily, but inaccessible and paywalled pages remain unavailable.
- Earliest available means earliest dated source in the retrieval scope, not a guaranteed global origin.
- Independent reporting is accepted only with explicit evidence of distinct primary sourcing.
- Lineage accuracy (relationship labels, earliest source, contradictions between reports) is not measured: it needs a human-labelled set of source pairs, which does not exist.
- The claim check agrees with 110 of 113 first labels, but those were written by the AI coding assistant that changed the code. Against a second annotator's labels (made with ChatGPT's help) it agrees with 96 of 113 (Cohen's kappa between the annotators 0.71), and 60 of the second labels were judged without reading the page. An AI model helped with both sets, so this is not agreement between two independent people. All 113 pages come from development claims, so page-level accuracy on unseen claims is not measured.
- When a page contradicts a claim by stating an incompatible fact ("the ECB decided to lower rates") rather than denying it, the claim check can read it as a mention, so the answer is "inconclusive" instead of "disputed". It happened in 4 of 21 held-out runs of such claims; see the [final report](docs/report.md), Section 4.
- A page dated inside the claimed period can describe the situation before the event ("Nvidia… second most valuable", early June 2024) and be read as disputing a true claim. This happened in 2 of 50 held-out runs of true claims.
- A kept page can be read as supporting a false claim (a match win read as the title, a page about another year). The answer stays "disputed" because other pages dispute it, but it quotes the wrongly read page; this happened in 4 of 30 held-out runs of false claims.
- No user study: whether ClaimGraph saves a fact-checker time is not measured.

## Documentation

- [Final report](docs/report.md)
- [Original Milestone 1 proposal](docs/proposal.md)
- [Architecture and design decisions](docs/architecture.md)
- [Requirements traceability](docs/requirements.md)
- [Evaluation protocol](docs/evaluation.md)
- [Local validation record](docs/validation.md)
- [Final demo: presenter script](docs/demo/presenter_script.md) and [course compliance matrix](docs/demo/compliance_matrix.md)
- [Test suite](evaluation/test_suite.json), held-out claims ([first set](evaluation/heldout_checks.json), [second set](evaluation/heldout2_checks.json)) and [results](evaluation/results/README.md)

The original proposal remains unchanged as the project baseline; the report's Section 3 lists where the build departs from it.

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

Final submission for CSE 410/510, December 2026. The agent, the workbench, the refusals and the evaluation harness are complete; the open gaps are the ones under **Limitations**.
