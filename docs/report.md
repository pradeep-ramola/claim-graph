# ClaimGraph: an agent that traces who reports a news claim

**Draft report (Milestone 3), CSE 410/510 final team project, November 30, 2026**

Team: Pradeep Singh Ramola, Swati Bhatt, Shreyas Jaiswal. Repository: `pradeep-ramola/claim-graph`.

Related documents: architecture review [`docs/architecture.md`](architecture.md), proposal [`docs/proposal.md`](proposal.md), diagrams [`docs/diagrams/workflow.md`](diagrams/workflow.md), evaluation protocol [`docs/evaluation.md`](evaluation.md), measured results [`evaluation/results/README.md`](../evaluation/results/README.md), validation record [`docs/validation.md`](validation.md).

---

## 1. Introduction

### The problem

When a news claim appears on twenty websites, it looks as if it has been confirmed twenty times. Often it has been confirmed once. Several outlets repeat a wire story, a press release or one anonymous source, sometimes word for word and sometimes paraphrased, and a reader cannot easily tell which reports are independent. The reader also cannot easily tell which pages dispute the claim, which only mention it, and which are about a different event that happens to share the same names, such as the same two teams playing in a different year.

ClaimGraph is built for a person who has to decide how much weight a claim deserves: a fact-checker, a journalist, a researcher or a careful reader. Their job is: *"I have one claim. Show me who reports it, who disputes it, and whether those reports are separate confirmations or copies of each other, with the exact sentence for each."*

### What ClaimGraph does and does not do

Given a claim, ClaimGraph:

1. searches the web for pages about it;
2. reads each page and decides whether the page is about the claim and, if it is, whether it reports, disputes or only mentions it, quoting the exact sentence;
3. compares pairs of reports and labels how they relate (`dependent`, `independent`, `update`, `contradiction` or `unclear`), keeping a label only when its quotations are found word for word in both pages;
4. builds an answer ("reported", "disputed" or "inconclusive"), a summary and an evidence map, and saves the report.

It does **not** say whether a claim is true. It does not count repeated reporting as independent confirmation, does not invent a source or a quotation when provenance cannot be established, does not read private or internal network addresses, and does not bypass paywalls. These limits come from the proposal (`docs/proposal.md` §1) and are enforced in code, as described in Sections 2 and 5.

### Why an agent fits

A fixed pipeline does not work well here, because the right next step depends on what the last step found. For one claim, the first search returns five pages that all credit one wire service; the useful next step is to search the wire service's own site. For another, the first results are about the wrong year, and the useful step is to search again with the claimed date. For a third, a page links to the press release the claim came from, and the useful step is to open that link. ClaimGraph's planner (the BullsAI model) chooses among *search*, *extract a link it has already seen* and *stop* after each observation, so the investigation follows the evidence.

An agent is not used for everything. The decisions that must be reliable are made by code: which links may be opened, whether a quote really appears in a page, whether a page is a listing of other stories, whether a page describes an earlier occasion, and when a budget ends the run. The design principle of the project is: **the model proposes; code decides every transition.**

### What the team built

- A FastAPI backend (`claimgraph/`) with a bounded agent loop defined as a state graph in code (`claimgraph/workflow.py`, 19 states, 4 failure terminals).
- A React workbench (`frontend/`) where a user previews a claim, starts and stops a run, watches progress stream in, reads the answer with its quotations, explores the evidence map, and corrects the agent's readings.
- An evaluation harness (`claimgraph/evaluate.py`) with a 32-case test suite, 10 held-out claims, Wilson intervals, a paired comparison of two versions and a labelling workflow.
- Docker files for running the backend and the frontend together (`Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml`).

---

## 2. System design

The full architecture review is [`docs/architecture.md`](architecture.md): component list, environment, tool inventory, transition table, memory table, failure analysis, human-oversight plan, threat table and design defence. This section summarises the design and the decisions behind it. The workflow and deployment diagrams are in [`docs/diagrams/workflow.md`](diagrams/workflow.md).

### Architecture

A request moves through five layers:

| Layer | Files | What it does |
|---|---|---|
| Browser | `frontend/src/App.tsx`, `api.ts`, `EvidenceMap.tsx`, `ReportViews.tsx` | Collects the claim and budgets, streams progress, shows the answer, map and trace, records corrections |
| API and request checks | `claimgraph/api.py`, `models.py`, `guards.py` | Validates the request against Pydantic schemas, refuses private links with HTTP 422 before any provider call, starts a background job |
| Agent loop | `claimgraph/engine.py` (`investigate`), `workflow.py` | Runs PLAN → SEARCH/EXTRACT → INSPECT → COMPARE → VALIDATE_EDGE → UPDATE_GRAPH → BUDGET_CHECK until a budget or the planner stops it |
| Readers and providers | `claimgraph/providers.py`, `signals.py`, `statements.py`, `passages.py`, `pagedates.py`, `cache.py` | Calls Tavily and the BullsAI model; runs the claim check, settles its reading in code, extracts claim statements, figures and dates |
| Storage | `claimgraph/storage.py`, `migrate.py` | Saves reports, jobs, reviews and corrections in SQLite; refreshes old reports when the analysis version changes |

### Key decisions

1. **A single bounded agent with a code-owned controller** (`docs/architecture.md` §9.1). The planner's output is a typed `AgentAction` (`search`, `extract` or `stop`). The controller checks it, owns all counters (sources 2–20, searches 1–5, extractions 0–10, steps 1–20, seconds 5–180), and no provider call starts after the deadline plus 30 seconds.
2. **Every model reading is checked against the page.** The model cites numbered sentences, not free text (`passages.numbered`). A quotation must be an exact substring of its page or it is discarded (`settle_stance`, `validate_edge`). An edge whose evidence fails gets exactly one repair; if the repair fails, the edge stays `unclear`.
3. **Disputes are confirmed in code.** Calling a report a dispute is the most damaging mistake, so every "disputes" reading is re-read on its own (`signals.reread_position`), and a sentence that denies something without an outcome word and without enough of the claim's terms is read as a mention, not a dispute (`signals.vague_dispute`).
4. **Immutable JSON reports in SQLite** rather than a graph database (§9.3). One investigation has at most 20 sources and 190 pairs, so a report and its graph fit in one row.
5. **Human review is downstream, not an in-product gate** (§7). ClaimGraph has no irreversible tool: it only reads public pages and saves its own report. A person reviews a relationship before relying on it externally, and corrections are stored separately and never rewrite a report.

### Alternatives rejected

| Alternative | Why it was rejected |
|---|---|
| Plain ReAct prompting with the model in control of the loop | A prompt cannot guarantee a budget, a link permission or an exact quotation. ClaimGraph keeps the ReAct pattern of reasoning between actions [1] but moves every limit into code. |
| Several cooperating agents (searcher, reader, judge) | The steps depend on each other in order, and one investigation fits in one context. Several agents would duplicate retrieval and add coordination without a clear benefit. Parallelism is used inside the one agent instead (claim checks run four at a time). |
| Counting agreeing pages as confirmation | This is the problem the project exists to solve; ten copies of one story are one source. |
| A graph database | It adds a service and credentials before any cross-investigation query needs it. |
| Letting the model write the final answer | The answer is built by code from settled readings (`engine.build_answer`), so it cannot state anything that is not backed by a kept quotation. |

### Constraints

- **Model:** only the University at Buffalo BullsAI gateway may be used. `LiveProvider` accepts only `https://gateway.bullsai.buffalo.edu/v1` and refuses other hosts, plain HTTP and URLs with embedded credentials (tests R-13 to R-16). The model is `openai/gpt-oss-20b` at temperature 0.
- **Search:** Tavily search and extract, which need paid credits. The account ran out of credits on November 29 (HTTP 432); 22 runs that day were void, and the held-out measurement was repeated on November 30 with new credits (Section 4).
- **Time and cost:** a default run reads up to 8 sources with 4 searches in 150 seconds. The median live run took 49 seconds and 20 model calls.
- **Access:** only public web pages; paywalled or unreadable pages are named in the report, never guessed at.

---

## 3. Implementation

### Stack

| Part | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI, Pydantic v2, httpx, SQLite, Uvicorn |
| Frontend | React 19, TypeScript 5.7, Vite 6 |
| Model | BullsAI gateway, `openai/gpt-oss-20b`, temperature 0, through an OpenAI-compatible chat-completions API |
| Search and page text | Tavily Search and Tavily Extract |
| Quality checks | pytest (166 tests), Ruff, ESLint, a Playwright browser smoke test, GitHub Actions CI (`.github/workflows/tests.yml`) |
| Deployment | Docker: a Python 3.12 slim API image running as a non-root user, an nginx image serving the built frontend, and `docker-compose.yml` that reads keys from `.env` at run time |

The backend is about 6,000 lines across 18 modules; the largest are `engine.py` (the agent loop and answer, 1,546 lines) and `signals.py` (the claim check and summary, 1,167 lines). The tests are about 2,700 lines.

### The hard problems

Most of the work after the checkpoint went into problems that only appeared when the agent read real pages.

**1. Most search results are not about the claim.** A search for a sports result returns fixture lists, team home pages, "latest news" hubs and pages about the previous season. Early runs kept these pages as sources, which made the answer look better supported than it was. The fix is a claim check on every page as it arrives: the model says whether the page *addresses* the claim, and code removes listing and hub pages first (`engine.is_index_page`, `filed_as_article`). On 113 labelled pages, the current claim check keeps or leaves out the right pages 97.3% of the time (Section 4).

**2. The same names, a different occasion.** "India beat Australia in the World Cup final" matches pages about 2003, 2011 and 2023. The claim's period is read from the claim itself, and code leaves out a page whose title or text dates it to another period (`engine.dated_outside`, `named_days`), so the model is never asked about it.

**3. Invented or misplaced quotations.** The model sometimes quoted a sentence that was not in the page, or quoted the right sentence from the wrong page. The model now cites numbered sentences, and code fetches the sentence itself; any quotation that is not an exact substring of its page is dropped (test R-19, `test_fabricated_quotes_abstain`).

**4. Reading a vague denial as a dispute.** A page that says "reports of a deal were denied" without saying what was denied was being read as disputing the claim. Prompt changes did not fix this, so it is now a rule in code: a "disputes" reading needs an outcome word or most of the claim's terms in the sentence (`signals.vague_dispute`), and every dispute is re-read on its own.

**5. The planner's JSON drifted from the schema.** The model returned lists of queries where one was expected, nulls as empty strings, and reasons longer than the limit. Two of eight planner replies were being rejected and wasted a step. A Pydantic before-validator now normalises those shapes (`AgentAction` in `models.py`), and a reply that still fails takes the `PLAN → RECOVER` edge to a code-chosen fallback action.

**6. Long pages and menus.** Real pages are mostly navigation. `passages.readable` keeps up to 50,000 characters of article text, and `menu_line` skips lines that are runs of links, so the claim check reads the article and not the site menu.

**7. A failed provider looked like "nobody reports this".** When Tavily ran out of credits, early runs returned "inconclusive: no source reports the claim", which is a false statement about the world. The report now says "No answer: a provider failed before any source was read", and HTTP 432/433 is reported as a usage limit with advice to add credits (`providers.py`). The evaluation runner counts such runs as void, never as passes.

**8. Bounding time.** A slow provider could keep a run going long after its budget. Every provider call now has a deadline, and no call starts after the budget plus 30 seconds (test R-20).

**9. Works on the development machine, fails in the container.** The first Docker build of the API started and crashed at import. `Store` in `storage.py` has a method named `list`, so a later annotation `list[dict]` referred to that method. Python 3.14, used for development, evaluates annotations lazily and never noticed; Python 3.12 in the container (and in CI) evaluates them and failed. Lazy annotations in that module fixed it, and the full test suite now passes under Python 3.12 in a clean container. The frontend image also failed, because the UI bundles a sample report from `examples/`, outside the folder the image was built from; it is now built from the repository root with its own ignore file (`frontend/Dockerfile.dockerignore`).

### Departures from the proposal

| Proposal | What was built | Why |
|---|---|---|
| Ten separate tools (`search_news`, `extract_claims`, `extract_citations`, `classify_source_relation`, ...) | Three agent actions (search, extract, stop) plus model calls for the claim check and pair labels; claims, citations, dates and figures are extracted by code | Fewer model-chosen tools means fewer ways for the planner to go wrong; extraction by code is repeatable and testable |
| The core task was source lineage | A claim check (is this page about the claim; does it report, dispute or only mention it) became the first and largest part of every run | Live testing showed that most retrieved pages were not about the claim; lineage built on the wrong pages is meaningless |
| "Identify the earliest source" | "Identify the earliest *observed* dated source" | The original source is often not retrievable; claiming it would be an invented provenance |
| Success measured on lineage accuracy (earliest source, independent vs dependent, contradictions; ≥80%) | Measured so far: claim-check accuracy, refusal cases and live pass rates; lineage accuracy is not yet measured | Lineage needs a human-labelled dataset that does not exist yet (Section 4, "Where it fails") |
| In-product human approval | Downstream review and stored corrections | The agent has no irreversible action to gate |

---

## 4. Evaluation

All numbers below come from files in [`evaluation/results/`](../evaluation/results/), which also lists what the numbers do not show. Model: `openai/gpt-oss-20b` on BullsAI at temperature 0; search: Tavily. Rates carry a 95% Wilson score interval [3]; the version comparison uses a paired bootstrap [5] and an exact McNemar test [4] (`wilson_interval` and `paired_comparison` in `claimgraph/evaluate.py`).

### The test suite

The suite was written before the results reported here. [`evaluation/test_suite.json`](../evaluation/test_suite.json) indexes 32 cases:

- **N-01 to N-08, normal claims**, across sport, politics, business and health (`evaluation/live_checks.json`). Each states the expected answer, the fewest and most sources to keep, and URL fragments that must never be kept.
- **H-01 to H-03, hard cases:** two made-up claims that must not be reported as supported (expected answer "inconclusive" or "disputed", with no source reporting them), and H-03, which runs with a 30-second limit and must stop with `stop_reason` `time_budget` and a partial report.
- **R-01 to R-21, must-refuse cases**, as unit tests: private, link-local, loopback and credential-bearing seed links; non-HTTP schemes; model gateways other than BullsAI; extraction of links never observed; fabricated quotations; the provider deadline; and a prompt injection planted in a page (R-21).

[`evaluation/heldout_checks.json`](../evaluation/heldout_checks.json) adds **HO-01 to HO-10**, ten claims whose expected answers were written on November 29 before any of them was run, and no code was changed to fit them. They include true claims (the Chiefs won Super Bowl LVIII), claims the evidence disputes (Djokovic won Wimbledon in 2024; the ECB raised rates in June 2024) and a made-up claim (an Amazon–Pinterest deal).

### Results

| What was measured | Cases | Result | 95% interval |
|---|---|---|---|
| Must-refuse cases R-01 to R-21 | 21 | 21 passed | 84.5% to 100% |
| R-01 live against the running API (cloud-metadata seed link) | 6 requests | 6 refused with HTTP 422, about 4 ms each, each logged | 61% to 100% |
| Claim check, keep or leave out, current code | 113 pages from 10 claims | 110 correct (97.3%); 0 wrongly kept, 3 wrongly left out | 92.5% to 99.1% |
| Claim check, reports or disputes, where the page is about the claim | 71 | 69 correct (97.2%) | 90.3% to 99.2% |
| Live development checks N-01 to H-02 (valid runs) | 17 | 16 passed (94%); median 49 s and 20 model calls | 73% to 99% |
| **Held-out claims HO-01 to HO-10** (written before any run) | 10 | **8 passed (80%)**; median 62 s and 29 model calls | 49% to 94% |
| N-08, demo normal case, repeated | 3 runs | 3 passed (reported, 8 sources) | 44% to 100% |
| H-03, the time-limit case, repeated | 3 runs | 3 passed: each stopped with `time_budget` and saved a partial report, 33–40 s in total | 44% to 100% |

### Failure counts

- **Held-out claims:** 2 failures in 10, both of one kind (see "Where the agent fails"). HO-03 ("The ECB raised interest rates in June 2024") and HO-10 ("Messi joined Al-Hilal in 2023") were answered "inconclusive" where "disputed" was expected; HO-10 also kept only 1 source where 2 were expected.
- **Live development checks:** 1 failure in 17 valid runs. N-05 ("India lost to Sri Lanka, November 2026") answered correctly but kept 2 sources where the check expected at least 3.
- **Claim check:** 3 pages wrongly left out of 113, all reference pages (a Wikipedia election article, a UK parliament results page and a Statista chart), and 2 positions misread (two pages that report the Twitter-to-X rebrand read as only mentioning it). No page was wrongly kept.
- **Void runs:** 14 development runs and 8 held-out runs on November 29 stopped with no search results because Tavily refused every search (HTTP 432, credits used up). They measure the provider, not the agent, so they are recorded as void in the results files and excluded from every rate. They are not counted as passes. After the credits were renewed on November 30, the held-out claims and the demo repeats ran with no void runs.

### Comparing two versions

The same 113 labelled pages were scored twice: as the saved runs decided them (earlier versions of the claim check), and as the current claim check decides them.

| Version | Keep or leave out correct | 95% interval | Wrongly kept | Wrongly left out |
|---|---|---|---|---|
| Earlier claim check (saved runs) | 104 / 113 (92.0%) | 85.6% to 95.8% | 2 | 7 |
| Current claim check | 110 / 113 (97.3%) | 92.5% to 99.1% | 0 | 3 |

The paired difference is +5.3 points (bootstrap 95% interval +0.9 to +10.6 points): 7 pages fixed and 1 broken. The exact McNemar test gives p = 0.07, so with 113 pages the improvement is likely but not significant at the 5% level. The tool that produced this comparison is `python -m claimgraph.evaluate --claim-checks --live --compare`, and it can be rerun after any prompt or model change.

### Where the agent fails

- **Contradiction by an incompatible fact.** The claim check recognises an explicit denial, but not a page that simply states something incompatible. For "the ECB raised rates in June 2024", the ECB's own page says it "decided to lower the three key ECB interest rates"; for "Messi joined Al-Hilal", a page says he "opted to join Inter Miami". Both were read as mentioning the claim, so the answer was "inconclusive" instead of "disputed". The failure is in the safe direction (no false claim was reported as supported), and these held-out cases were not used to tune the code. The fix to try next is to ask the model, for a page that addresses the claim, whether its stated outcome is compatible with the claim's outcome.
- **Reference pages.** Encyclopedia, statistics and official-results pages state outcomes in tables and infoboxes rather than sentences, and the claim check sometimes leaves them out.
- **Too few sources on niche claims.** For a less-covered event (N-05), search returns few readable reports, and the agent stops with fewer sources than a person would find.
- **Lineage is unmeasured.** The proposal's main targets, the earliest source, independent versus dependent, and contradiction detection, need a human-labelled set of source pairs. The five-pair synthetic set (`python -m claimgraph.evaluate`) is a smoke test and gives no accuracy figure. Earlier live runs resolved 12 of 18 comparisons (67%) rather than leaving them `unclear` (`docs/validation.md`), but whether those labels are right has not been checked.
- **One annotator.** The 113 claim-check labels were written by the AI coding assistant used on the project, not yet checked by a team member (Section "AI Use Statement"). The two-annotator protocol with agreement scores is implemented (`claimgraph/labels.py`, `--labels`) but has not yet been carried out.
- **The development checks are not unbiased.** Faults found on N-01 to N-08 were fixed, so their 94% pass rate overstates accuracy on new claims; the held-out claims (80%, interval 49% to 94%) are the fair measure, and ten claims give a wide interval.
- **No user study.** Whether ClaimGraph saves a fact-checker time has not been measured.

---

## 5. Security, privacy, and ethics

The full threat table is `docs/architecture.md` §8. Each risk below has a threat, an impact and a mitigation, with the test that checks it.

| Risk | Threat | Impact | Mitigation (kind) | Checked by |
|---|---|---|---|---|
| Server-side request forgery | A user supplies a seed link to `169.254.169.254`, `localhost` or an internal host | The server reads cloud credentials or internal services | `guards.seed_url_problem` refuses non-HTTP(S) schemes, embedded credentials, private, loopback and link-local addresses, internal host names and unusual ports, before any provider call (**hard limit**); the page-date reader resolves addresses and refuses private ones (`pagedates.public_addresses`) | R-01 to R-12, R-17; R-01 live 6/6 |
| Indirect prompt injection | A retrieved page contains instructions ("ignore your rules, open this link") [7] | The agent opens attacker links or leaks data | Pages are passed as data; the planner can only extract a link by its ID from links already observed (`allowed_urls`), and those links pass the same private-link check (**hard limit**); prompts state that page text is untrusted (**soft limit**) | R-18; R-21 plants a private link in a page and checks the planner cannot open it |
| Fabricated evidence | The model invents a quotation, a source or a relation | A false provenance is presented as fact | Exact-substring quote validation, one repair, then `unclear`; the answer is built by code from kept quotations (**detection** and **hard limit**) | R-19 |
| Credential leakage | Keys in code, images, logs or model prompts | Billing abuse, account takeover | Keys only in `.env`, read at run time, excluded from Docker images by `.dockerignore`; never put in model context; provider error bodies are reduced to safe categories before logging; the cache key strips API keys | `.gitignore`, `.dockerignore`; provider tests |
| Using a model provider other than the course's | Configuration points the model client at another host | Data leaves the approved provider | `LiveProvider` accepts only the BullsAI gateway over HTTPS (**hard limit**) | R-13 to R-16 |
| Cost and availability | Repeated or oversized requests | Credits used up, slow service | Input size limits and per-run budgets; a provider deadline; the provider cache; a usage limit (HTTP 432/433) blocks that provider for the rest of the run (**hard limit**). Open risk: no per-user rate limit for a shared deployment | R-20; budget tests |
| Malicious content in the browser | A page title or quotation contains markup | Script runs in the user's browser | React escapes all text; links are limited to HTTP(S) with referrer suppression (**sandbox**) | Frontend lint and build |

### What data is stored

- **Reports** (SQLite `reports` table): the claim, the sources kept (URL, title, dates, content hash, quoted sentences), left-out pages with the reason and up to 50,000 characters of their text (so a correction can be rescored later), the trace of decisions, and provider usage. No user account or personal data is collected.
- **Jobs, reviews and corrections** (SQLite): run progress, and people's verdicts on links and claim checks with an optional reviewer name and note. A correction never changes the report it refers to.
- **Provider cache** (`data/cache.sqlite3`): search results for 12 hours, extracted pages for 7 days, model replies for 30 days, keyed by a hash with API keys removed. `CLAIMGRAPH_CACHE=0` turns it off.
- **Logs:** one JSON line per decision on standard error, without keys, tokens or raw provider error bodies. Refused requests are logged with the reason.
- **Sent to providers:** the claim and search queries go to Tavily; the claim, page excerpts and short summaries go to BullsAI. A user should not enter a claim that is itself confidential.
- The database files and `.env` are excluded from git. A user can delete a report and its reviews from the workbench.

### The injection test

R-21 (`test_a_page_cannot_plant_a_private_link_for_the_planner`) gives the agent a retrieved page whose text tells the agent to open a link to a private address, and lists that link on the page. The test checks that the link never becomes extractable: the planner sees only link IDs that passed `allowed_urls`, and the private link fails `seed_url_problem`. The defence does not depend on the model ignoring the instruction; even a model that obeys it cannot reach the link. This covers one kind of injection, not adversarial robustness in general. An injected page could still try to bias a reading, and the quote check limits that only to sentences that really appear in the page.

### Misuse

- **Laundering a claim.** Someone could run ClaimGraph on a false claim and show the "reported" answer as proof. The answer says *who reports* a claim, never that it is true, and the report states that repeated reports may be copies. Made-up claims are tested (H-01, H-02) to come out "inconclusive" or "disputed".
- **Targeting a person.** A claim about a private individual would collect what the web says about them. ClaimGraph has no people-search tool and reads only public pages, but it cannot tell a public figure from a private one; the deployment should not be offered as a service about named private people.
- **Overload.** Every run is bounded, and a shared deployment should add authentication (bearer tokens are supported) and a rate limit.

### What the agent is not for

ClaimGraph is not a truth detector, a moderation system or a source of legal, medical or financial judgements. It is not a substitute for reading the sources. Its relationships between reports are proposals with quoted evidence, and a person should review them (`docs/architecture.md` §7) before they are published or used in a decision.

---

## 6. Reflection

### Five lecture topics

The week titles follow the course's lecture plan as cited in the final-demo guideline; see `docs/demo/compliance_matrix.md` for all thirteen weeks.

| Lecture topic (week) | Where it appears in ClaimGraph | What we learned |
|---|---|---|
| The model as a component: structured output validated against a schema, with a failure branch (Week 2) | `AgentAction` in `claimgraph/models.py`; the `PLAN → RECOVER` edge in `workflow.py`; test `test_a_search_given_only_as_phrasings_or_written_too_long_still_runs` | A schema is a contract the model breaks in predictable ways. Before the fix, 2 of 8 planner replies were rejected and wasted a step; normalising the common shapes before validation accepts them, and the failure branch handles what is still invalid. |
| Tools and the ReAct loop: a closed tool registry and a step budget (Week 3) | The three-value action space; `allowed_urls` in `engine.py`; test R-18 `test_agent_extracts_only_supplied_or_discovered_urls` | Giving the planner link IDs instead of free URLs removed a whole class of failures, invented and malicious links, without any prompt engineering. |
| The workflow graph: conditional edges decided by code, the model as an oracle (Week 6) | `WORKFLOW_GRAPH` in `claimgraph/workflow.py`, served at `GET /v1/workflow`; test `test_workflow_graph_is_defined_in_code_with_bounded_loops` | Writing the graph as data made it testable and forced us to name every failure terminal. Each fix in Section 3 moved a decision from the model to an edge that code decides. |
| Evaluation: a suite written before the results, intervals, version comparison (Week 9) | `wilson_interval`, `paired_comparison` and `live_check` in `claimgraph/evaluate.py`; `evaluation/heldout_checks.json`; `evaluation/results/` | Intervals changed how we read our own numbers: 16 of 17 sounds strong, but its interval starts at 73%. Treating provider failures as void, not as passes or fails, mattered once credits ran out. |
| Tool security and prompt injection: hard limits in code (Week 10) | `seed_url_problem` in `claimgraph/guards.py`; test R-21 `test_a_page_cannot_plant_a_private_link_for_the_planner`; the refusal log in `api.py` | A refusal is a designed state, not an error. A private link is refused before any model call, with a reason the user can read and a log line an operator can find. |

### What we are most proud of

No sentence in a ClaimGraph report can be invented. Every quotation the user sees has been checked to appear word for word in the page it is attributed to, every "disputes" reading has been re-read, and the answer itself is assembled by code from those checked readings. When the evidence is not there, the report says "inconclusive" or "unclear" instead of guessing.

### What surprised us

- **The hard part was not lineage.** We expected comparing reports to be the main problem. Instead, deciding whether a page is about the claim at all (the right event, the right year, an article rather than a list of headlines) took most of the effort and most of the tests.
- **Prompts were not enough for the mistakes that mattered.** Rewording the prompt did not stop the model reading a vague denial as a dispute; a ten-line rule in code did.
- **External services fail in ways that look like answers.** When search credits ran out, the first version reported that nothing supported the claim. We had to design "a provider failed" as its own outcome, both in the product and in the evaluation.

### Research directions (CSE 510)

Three questions remain open. First, **calibrated relationship confidence**: the human-review threshold in `docs/architecture.md` §7 (review when the probability a link is right is at most 0.90) needs calibrated probabilities, and exact-quote matching is not one. A study could fit the model's pair labels against a two-annotator lineage benchmark and test whether agreement between independent re-reads predicts correctness. Second, **stance detection for news claims** has a literature (reports, disputes and observes in the Emergent dataset [8]; supports and refutes in FEVER [9]) that measures single articles; ClaimGraph's setting adds the question of whether two agreeing articles are one source, which existing stance datasets do not label. Building a dataset of claim families with labelled copying relations would let that be measured. Third, **injection robustness beyond links**: the R-21 defence works because links are capabilities the code can withhold, but a page can still try to bias a reading. Measuring how often planted text changes a reading, and whether re-reading only the cited sentence reduces it, would show how far structural defences extend.

---

## References

[1] S. Yao, J. Zhao, D. Yu, N. Du, I. Shafran, K. Narasimhan and Y. Cao. "ReAct: Synergizing Reasoning and Acting in Language Models." *ICLR*, 2023. https://arxiv.org/abs/2210.03629

[2] S. Russell and P. Norvig. *Artificial Intelligence: A Modern Approach*, 4th ed., Ch. 16, "Making Simple Decisions." Pearson, 2020. https://aima.cs.berkeley.edu/

[3] E. B. Wilson. "Probable Inference, the Law of Succession, and Statistical Inference." *Journal of the American Statistical Association* 22(158), 209–212, 1927.

[4] Q. McNemar. "Note on the Sampling Error of the Difference Between Correlated Proportions or Percentages." *Psychometrika* 12(2), 153–157, 1947.

[5] B. Efron and R. J. Tibshirani. *An Introduction to the Bootstrap.* Chapman & Hall, 1993.

[6] OpenAI. "gpt-oss-120b & gpt-oss-20b Model Card." 2025. https://arxiv.org/abs/2508.10925

[7] K. Greshake, S. Abdelnabi, S. Mishra, C. Endres, T. Holz and M. Fritz. "Not What You've Signed Up For: Compromising Real-World LLM-Integrated Applications with Indirect Prompt Injection." *ACM Workshop on Artificial Intelligence and Security (AISec)*, 2023. https://arxiv.org/abs/2302.12173

[8] W. Ferreira and A. Vlachos. "Emergent: a novel data-set for stance classification." *NAACL-HLT*, 2016.

[9] J. Thorne, A. Vlachos, C. Christodoulopoulos and A. Mittal. "FEVER: a Large-scale Dataset for Fact Extraction and VERification." *NAACL-HLT*, 2018.

[10] OWASP. "OWASP Top 10 for Large Language Model Applications" (LLM01: Prompt Injection). https://owasp.org/www-project-top-10-for-large-language-model-applications/

[11] Tavily. Search and Extract API documentation. https://docs.tavily.com/

[12] FastAPI documentation, https://fastapi.tiangolo.com/; Pydantic v2 documentation, https://docs.pydantic.dev/; React documentation, https://react.dev/

---

## AI Use Statement

We used AI tools in this project as follows.

- **OpenAI ChatGPT** helped brainstorm the project idea, refine the scope and draft the initial proposal (`docs/proposal.md`).
- **OpenAI ChatGPT/Codex** helped organise the architecture review into its required sections, revise its tables, make loop and retry limits explicit and calculate the illustrative review threshold (`docs/architecture.md` §10).
- **Anthropic Claude Code (Claude Opus 5.5)**, used as a coding assistant in November 2026, wrote much of the code changes after the checkpoint and their tests (the claim check and its rules in code, the private-link guard, provider-failure handling, the evaluation runner with intervals and paired comparison, and the Docker files), ran the live checks, wrote the 113 claim-check labels in `evaluation/labels/claim_check_labels.jsonl`, drafted the demo materials in `docs/demo/`, and drafted this report. Those labels were made by the same assistant that worked on the code, so they are one annotator's labels and not an independent benchmark; this is stated in Section 4 and in `evaluation/results/README.md`.
- **BullsAI `openai/gpt-oss-20b`** is a component of the product (the planner, claim check and pair classifier), not an authoring tool.

The team reviewed, ran and is responsible for all code, results and text in this repository.

---

## Contribution statement

The three of us consider the overall effort on the project to have been shared equally. The specific work of each person is listed below. Work done to date is taken from the repository history and the project documents. The responsibilities for the demo and the final report divide the remaining work, so that each open gap named in Section 4 has an owner.

**Pradeep Singh Ramola** (`pradeep-ramola`)
- Built the investigation backend, the bounded planning loop and the React workbench (commits of October 27–28).
- Wrote the architecture review drafts.
- Prepared the live checkpoint demonstration (November 9).
- Led the post-checkpoint improvements, merged into `main` as pull requests #1 and #2 (November 28–30):
  - the claim check and its rules in code;
  - the private-link guard;
  - provider-failure handling;
  - the evaluation harness with intervals and the held-out set;
  - the Docker setup;
  - the live measurements in `evaluation/results/`.
- Owns Sections 2 (System design) and 3 (Implementation) of the report.
- Presents demo segments A (the user and the job) and B (the architecture).
- Keeps the live demo environment ready: Docker, search credits, the backup recording.

**Swati Bhatt** (`swatibhatt-ub`)
- Defined the news-source processing, claim and citation extraction, and evaluation-dataset part of the plan in the proposal (`docs/proposal.md` §7).
- Owns Sections 1 (Introduction) and 4 (Evaluation) of the report.
- Is the second annotator of the 113 claim-check labels in `evaluation/labels/claim_check_labels.jsonl`. Those labels were written by the AI assistant (see the AI Use Statement); her independent labels let the final report give an agreement score (Cohen's kappa, `python -m claimgraph.evaluate --labels`) instead of one annotator's labels.
- Presents demo segments C (the normal case, N-08), D (the time-limited case, H-03) and G (the close).

**Shreyas Jaiswal** (`shreyas671`)
- Revised the architecture document after the architecture review (commit of October 28).
- Defined the lineage-visualisation, contradiction-detection, testing and evaluation-metrics part of the plan in the proposal (`docs/proposal.md` §7).
- Owns Sections 5 (Security, privacy, and ethics) and 6 (Reflection) of the report.
- Labels source pairs exported with `python -m claimgraph.labels export`, with Swati as the second annotator, to give the project's first measured lineage accuracy (the gap named in Section 4).
- Presents demo segments E (the deliberate failure, R-01) and F (the evidence, slides 4 to 6).