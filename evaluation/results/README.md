# ClaimGraph results, November 29 to December 1, 2026

Every number on the demo slides comes from a file in this folder. Rates carry a 95% Wilson interval; the version comparison carries a paired bootstrap interval and an exact McNemar test (`wilson_interval` and `paired_comparison` in `claimgraph/evaluate.py`). Model: `openai/gpt-oss-20b` on the BullsAI gateway, temperature 0. Search: Tavily.

| What was measured | Cases | Result | 95% interval | File |
|---|---|---|---|---|
| Must-refuse cases R-01 to R-21 (private links, other model gateways, prompt injection, invented URLs and quotes, deadline) | 21 | 21 passed | 84.5% to 100% | `must_refuse_tests.txt` |
| R-01 live: a cloud-metadata seed link sent to the running API | 6 requests | 6 refused (HTTP 422, about 4 ms each, logged) | 61% to 100% | `demo_R-01_x6.json` |
| Claim check, keep or leave out: current code on 113 labelled pages from 10 claims | 113 | 110 correct (97.3%), 0 wrongly kept, 3 wrongly left out | 92.5% to 99.1% | `claim_check_comparison.json` |
| The same pages as the saved runs decided them (earlier versions) | 113 | 104 correct (92.0%) | 85.6% to 95.8% | `claim_check_comparison.json` |
| Paired change, current code against saved runs | 113 | +5.3 points: 7 pages fixed, 1 broken | +0.9 to +10.6 points (bootstrap); McNemar p = 0.07 | `claim_check_comparison.json` |
| Claim check, reports or disputes, where both say the page is about the claim | 71 | 69 correct (97.2%) | 90.3% to 99.2% | `claim_check_comparison.json` |
| Live development checks (N-01 to H-02), valid runs on the current claim-check code | 17 | 16 passed (94%); median 49 s and 20 model calls per run | 73% to 99% | `live_checks_2026-11-29.json` |
| Held-out claims (HO-01 to HO-10), written before any run, run on November 30 | 10 (all valid) | 8 passed (80%); median 62 s and 29 model calls | 49% to 94% | `heldout_2026-11-30.json` |
| Demo input C, N-08, five live runs (Nov 30 and Dec 1) | 5 | 5 passed (reported, 8 sources, 33–63 s) | 57% to 100% | `demo_N-08_H-03_x5.json` |
| Demo input D, H-03 with a 30-second limit, five live runs | 5 | 5 passed: each stopped with `time_budget` and a partial report, 32–40 s in total | 57% to 100% | `demo_N-08_H-03_x5.json` |

## What these numbers do not show

- **The page labels were written by one annotator, the AI coding assistant, and have not yet been checked by a team member.** They are in `evaluation/labels/claim_check_labels.jsonl`. The two-annotator benchmark in `docs/evaluation.md` is still to do.
- **The live development checks are not a held-out set.** Faults found on them were fixed, so 16 of 17 overstates accuracy on new claims. The held-out claims are the unbiased measure: 8 of 10 passed. Both failures (HO-03, HO-10) are claims that a page contradicts with an incompatible fact ("the ECB decided to lower rates"; "Messi opted to join Inter Miami"): the claim check read those pages as mentioning the claim, not disputing it, so the answer was inconclusive instead of disputed. Neither reported the false claim as supported.
- **Lineage accuracy is not measured.** The proposal's targets (earliest source, independent versus dependent, contradictions; `docs/proposal.md` §5) need human-labelled lineage, which does not exist yet. The synthetic baseline (`python -m claimgraph.evaluate`, 5 pairs) is a smoke test, not an accuracy figure.
- **No real users have tried it.** Usefulness to fact-checkers is not measured.

## Void runs

On the afternoon of November 29, Tavily began answering every search with HTTP 432: the account's plan credits were used up. Fourteen development runs, eight held-out runs and every H-03 run stopped with no search results. They measure the provider, not the agent, so they are listed as void in `live_checks_2026-11-29.json` and `heldout_2026-11-29.json` and are not counted. The runner now marks any run cut short by a provider as void (`expectation_problems`), and the report itself says that search failed rather than that nothing reports the claim.

With new search credits on November 30, all ten held-out claims and three runs each of N-08 and H-03 ran with no void runs (`heldout_2026-11-30.json`, `demo_N-08_H-03_x3_2026-11-30.json`). The November 29 held-out file is kept as the record of the void attempt. To repeat them:

```bash
python -m claimgraph.evaluate --live-check evaluation/heldout_checks.json
python -m claimgraph.evaluate --live-check --only N-08,H-03 --repeat 3
```
