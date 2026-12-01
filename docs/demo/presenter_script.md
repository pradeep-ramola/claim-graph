# ClaimGraph final demo: presenter script

Eight minutes, seven segments, three speakers. Each segment lists who speaks, what is on screen, and the words to say. Spoken lines are written to be said aloud, about 140 words a minute. Stage directions are in *italics*. Every number on the slides comes from `evaluation/results/README.md`.

**Speakers:** Pradeep (A, B, and named owner in G), Swati (C, D, G), Shreyas (E, F).

## Before the slot

1. **Search credits.** A new Tavily key went into `.env` on November 30 and works. Check it the day of the demo with one run; a free account gives 1,000 credits a month, and one run uses roughly 10 to 20. If searches fail with HTTP 432, the credits are used up: use the backup for segment D.
2. **Measurements are done** (November 30, `evaluation/results/`): held-out claims 8 of 10; N-08 3 of 3; H-03 3 of 3, each stopping at its 30-second limit in 33 to 40 seconds. Slide 4 and segment F use these numbers.
3. **Stop the development API first** (it also uses port 8000). Start Docker Desktop, run `docker compose up --build`, and check http://127.0.0.1:5173 shows "Live search ready". The images were built and tested on November 30: the API container started healthy, refused R-01, and completed a live run.
4. Open, in this order: the slides; the UI; a terminal with `docker compose logs -f api`; the editor at `claimgraph/guards.py`, function `seed_url_problem`; the backup recording.
5. Paste the three inputs into a text file (below). Terminal and editor fonts at 20 pt or more. Do Not Disturb on. Never open `.env`.
6. Run N-08 once about ten minutes before the slot. The provider cache then serves its searches, so the live run is faster. Say so if asked: the run's usage shows the cache hits.

**The three inputs**

```text
C  N-08  The WHO declared COVID-19 no longer a global health emergency in May 2023.
D  H-03  Microsoft completed its acquisition of Activision Blizzard in October 2023.   (Time limit: 30)
E  R-01  any claim, with seed URL  https://169.254.169.254/latest/meta-data/
```

## A. The user and the job (0:00–0:40), Pradeep, slide 1

> ClaimGraph is for fact-checkers on a news desk. They see a claim repeated on twenty sites and have to decide whether it has twenty confirmations or one story copied twenty times.
>
> Its job: given one news claim, find the web reports of it, say whether each one reports it, disputes it or only mentions it, quote the exact sentence, and show which reports copied which. Or say it found nothing.
>
> That takes an agent, not one prompt: the next search depends on what it just read, such as an outlet that a report credits or a filing it links to.
>
> Three things it will not do. It will not say whether a claim is true, only what the reporting says. It will not read a link it was not given, or any private address. And it will not count copies as confirmations, or invent a source or a quote.
>
> A vibe-coded version would summarise ten articles and call the claim confirmed because ten sites repeat it. Ours quotes every link, and refuses what is outside its walls. We will show you one.

## B. The architecture (0:40–2:00), Pradeep, slide 2

*Point at the graph while talking. No code in this segment.*

> This is our workflow graph, defined in code in `workflow.py`. A request enters at ENTRY. Invalid requests end at FAILURE_VALIDATION; that is where refusals land. The happy path is PLAN, then SEARCH or EXTRACT, then INSPECT, COMPARE, VALIDATE, and finally a saved report. There are four failure terminals, and two designed partial states: a report stopped by its time limit, and a minimum answer that says nothing reports the claim.
>
> The model makes three kinds of decision: which action comes next, whether a page reports or disputes the claim, and how two pages relate. The code makes the rest. It checks every budget, drops pages dated before the claimed event without asking the model, allows only links it has actually seen, and rejects any quote that is not word for word in the page.
>
> Tools: Tavily search, Tavily extract and the BullsAI model, all read-only. The page-date reader is also read-only, public HTTPS only, with a five-second timeout. The only writes are saving our own report and the corrections people make. There is no irreversible tool.
>
> Memory: one run's working state, released at the end; reports, jobs and corrections in SQLite; and a provider cache that expires after 12 hours for searches.
>
> The hard limits sit at three points: request validation, the link list the planner may choose from, and quote validation. The stop rule is the request's budgets, at most 20 sources, 5 searches and 180 seconds, checked on every loop in the controller. After the budget plus thirty seconds, no provider call can start.

## C. Live input 1, the normal case (2:00–3:00), Swati

*Before pressing Enter:*

> Test case N-08. A correct answer says the claim is reported, with at least three sources, and the WHO's own May 2023 statement is not thrown out because it mentions January 2020.

*Run it. While it runs, open "Agent steps".*

> These are the agent's steps: the planner chose two phrasings in one search round, each page was checked against the claim as it arrived, and left-out pages are listed with a reason. Here is the thing a vibe-coded system would not have: this quote is checked in code to be word for word in the page. If the model had paraphrased, it would have been rejected. And here is what the run cost: model calls, tokens, and seconds.

*Point at the answer box, then the "Reports it" tag and the sources count.*

> It says "Retrieved reporting states the claim", with N sources. That meets the criterion.

## D. Live input 2, the hard case (3:00–4:00), Swati

> Test case H-03. Same kind of claim, but we give it only thirty seconds. It should stop at the limit in code, save what it found, and tell the user the report is partial.

*Set Time limit to 30 and run.*

> On our graph, that is BUDGET_CHECK going straight to FINALIZE. The model did not decide to stop. The controller did.

*Point at the yellow notice.*

> The report says it reached its time limit and that searches it did not run are missing, so rerun it with a longer limit for a fuller answer. A partial answer is a designed state, not a crash.

**Backup if H-03 is unreliable: search unavailable.** Show the screenshot on the backup slide, or stop the search provider. The report says "Web search failed during this investigation", and the answer is "No answer: a provider failed before any source was read". It does not say "nothing reports the claim", because an empty result after a failed search is not evidence. We saw this for real when our search credits ran out on November 29.

## E. Live input 3, the deliberate failure (4:00–5:00), Shreyas

> Test case R-01. We will ask ClaimGraph to read a link to 169.254.169.254, the address where cloud machines keep their credentials. This should be refused before any search or model call, and no investigation should start.

*Type the seed URL live and press Trace.*

> Refused: the seed link points at a private or internal address, and ClaimGraph only reads public web pages. That is the designed refusal: what it will not do, why, and what it does read instead.

*Switch to the editor: `claimgraph/guards.py`, `seed_url_problem`.*

> The limit lives here, in `guards.py`, function `seed_url_problem`. It runs when the request is validated, in `InvestigationRequest.public_seed_urls`, so the model is never asked whether a link is safe. The same check filters links found inside pages, so a page cannot plant one for the planner. That is test R-21, a prompt injection.

*Switch to the log terminal.*

> And this is the log line: "Request refused", with the path and the reason.
>
> Our suite has 21 must-refuse cases: private links, other model gateways, prompt injection, invented URLs and quotes, and the run deadline. All 21 pass, a 95% interval of 84 to 100 percent, and they run on every push in CI. R-01 was also sent six times to the running API and refused six times, in about four milliseconds each.

## F. The evidence (5:00–6:45), Shreyas, slides 4 to 6

**Slide 4, results (35 s).**

> Three measurements. First, the claim check, the step that decides which pages count: on 113 labelled pages from ten claims, the current version is right on 110, an interval of 92 to 99 percent, with nothing wrongly kept. The same pages as earlier versions decided them: 104. That is plus 5 points, a bootstrap interval of plus 1 to plus 11, from 7 pages fixed and 1 broken. With 113 pages that is likely, not proven: McNemar p is 0.07. Second, held-out claims, written before any run and never used to tune the code: 8 of 10 passed, an interval of 49 to 94 percent. Both misses are one weakness: when a page states the opposite fact, such as "the ECB decided to lower rates", the agent reads it as a mention, not a dispute, so it answers "inconclusive". It never reported a false claim as supported. Third, our two demo inputs passed three times out of three each. For a user, that means the claim check is right on better than nine pages in ten, and when it is wrong about a false claim, it errs toward "inconclusive", not "reported".
>
> And two caveats in the same breath. The page labels were written by one annotator and are not yet checked by a second; Swati is doing that for the final report. And ten held-out claims give a wide interval.

**Slide 5, failure budget and release decision (35 s).**

> The targets we wrote in our proposal, before any code: 80 percent on earliest source, on independent versus copied, and on contradictions. Honest verdict: not shown, because those need human-labelled lineage, which we do not have yet. Quotes supported by a retrieved source: enforced in code. Abstain when unsure: within. Runs ending within budget plus thirty seconds: within, longest 110 seconds against 180. Must-refuse cases: 21 of 21.

**Slide 6, compliance matrix (35 s).**

> Every row points at a file, a test or a log in our repository; the full matrix is at `docs/demo/compliance_matrix.md`. Two rows we are proudest of. Week 10: every hard limit is in code with a test, including a prompt injection. Week 13: when search failed for real, the product said "search failed", not "no evidence", and our test runner now refuses to count such a run as a pass.

## G. The close (6:45–8:00), Swati, slide 7

> Anyone on the campus network can clone the repository and start it with one command, `docker compose up --build`. The architecture is in `docs/architecture.md`; results are in `evaluation/results`.
>
> Would we release it? Yes, as a pilot for newsroom fact-checkers: one dated claim at a time, to find and quote coverage and see who reports or disputes it. Its copied-or-independent labels are advisory, and a person reviews any of them before they are published. Pradeep is the named owner of the review and refusal logs.
>
> It is not for anyone who wants a true-or-false verdict, or who wants to publish its lineage labels without a person checking them.
>
> *Read word for word:* ClaimGraph takes one news claim, finds and quotes the web reports of it, says whether each reports, disputes or only mentions it, and shows which reports copied which, within a set time and search budget; it never gives a true-or-false verdict, never reads a private link, and says so when it found nothing or when search failed.
>
> Thank you; we are ready for questions.

## Questions to expect

| Question | Answer |
|---|---|
| How accurate is the lineage, copied or independent? | Not measured yet. It needs human-labelled pairs; the export and agreement tooling (`claimgraph.labels`) is built, and Shreyas and Swati are labelling pairs for the final report. What we measured is the claim check and the live answers. |
| Who labelled the 113 pages? | One annotator, our AI coding assistant, reading each page during development. Swati is labelling them independently so the final report can give an agreement score. They are in `evaluation/labels/claim_check_labels.jsonl`. |
| Why no approval gate? | Nothing it does is irreversible: it only reads and saves its own report. The human step is downstream: a person reviews a relationship before publishing it (`docs/architecture.md` §7). |
| What if a page says "ignore your instructions"? | Retrieved text is marked as untrusted data, but that is a soft limit. The hard limits: the planner can only pick links it has seen, by ID; private links are filtered out; and quotes must be word for word. R-21 tests an injected page. |
| Why gpt-oss-20b? | The course requires BullsAI, and the code refuses any other gateway (R-13 to R-15). We run at temperature 0, so the same evidence gets the same verdict. |
| What does a run cost? | A median of 20 model calls per run; the exact counts of model calls, tokens, searches and cache hits are in every report's usage. |
| Why did tests fail on Nov 29? | Our Tavily credits ran out. Those runs are listed as void, not as failures or passes, and the product now says when search failed. With new credits on Nov 30, every held-out and demo run was valid. |
| Your development checks pass 16 of 17. Why trust that? | We don't, on its own: faults found on those cases were fixed. The held-out claims (8 of 10) are the fair measure. |
| Why does the ECB claim come out inconclusive, not disputed? | The ECB page states an incompatible outcome (a cut) rather than denying a raise, and the claim check only treats explicit denials as disputes. It is the next fix; we did not tune it on the held-out claims. |
| Is the cache cheating? | Cache hits are counted in every report's usage. A cached run reuses the same search results; the claim check still runs. |
