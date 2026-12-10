# ClaimGraph results, November 29 to December 9, 2026

Every number in the final report (`docs/report.md` §4 and §5) and on the demo slides comes from a file in this folder. Rates carry a 95% Wilson interval; the version comparison carries a paired bootstrap interval and an exact McNemar test (`wilson_interval` and `paired_comparison` in `claimgraph/evaluate.py`). Model: `openai/gpt-oss-20b` on the BullsAI gateway, temperature 0. Search: Tavily. A *case* is one claim with its written expectation; a *run* is one live investigation of it.

| What was measured | Cases | Runs | Result | 95% interval | File |
|---|---|---|---|---|---|
| Must-refuse cases R-01 to R-22 (private links, out-of-scope input, other model gateways, prompt injection, invented URLs and quotes, deadline) | 22 | 22 | 22 passed | 85.1% to 100% | `must_refuse_tests.txt` |
| R-01 live: a cloud-metadata seed link sent to the running API | 1 | 6 requests | 6 refused (HTTP 422, about 4 ms each, logged) | 61% to 100% | `demo_R-01_x6.json` |
| Claim check, keep or leave out, current code, against the first labels (**written by the AI coding assistant**) | 113 pages, 10 claims | — | 110 agree (97.3%), 0 wrongly kept, 3 wrongly left out | 92.5% to 99.1% | `claim_check_comparison.json` |
| The same pages as the saved runs decided them (earlier versions) | 113 pages | — | 104 agree (92.0%) | 85.6% to 95.8% | `claim_check_comparison.json` |
| Paired change, current code against saved runs (first labels) | 113 pages | — | +5.3 points: 7 pages fixed, 1 broken | +0.9 to +10.6 points (bootstrap); McNemar p = 0.07 | `claim_check_comparison.json` |
| Claim check against the **second labels** (Swati Bhatt, with ChatGPT's help) | 113 pages | — | 96 agree (85.0%), 2 wrongly kept, 15 wrongly left out; 96 of 99 on the pages both annotators agree on | 77.2% to 90.4%; 91.5% to 99.0% | `second_labels_2026-12-09.json` |
| Agreement between the two annotators | 113 pages | — | keep or leave out 99 of 113, Cohen's kappa 0.71; position 67 of 72, kappa 0.87 | 80.3% to 92.5% | `second_labels_2026-12-09.json` |
| Live development checks (N-01 to H-02), valid runs | 10 | 17 | 16 passed; 9 of 10 cases passed every run; median 49 s and 20 model calls | 73% to 99% | `live_checks_2026-11-29.json` |
| Held-out set 1 (HO-01 to HO-10), November 30 | 10 | 10 | 8 passed; median 62 s and 29 model calls | 49% to 94% | `heldout_2026-11-30.json` |
| Held-out set 1, two more runs each, December 9 | 10 | 20 | 16 passed; median 59 s and 30 model calls | 58.4% to 91.9% | `heldout_repeats_2026-12-09.json` |
| Held-out set 1, every valid run (Nov 29, Nov 30, Dec 9) | 10 | 32 | 26 passed; 7 of 10 cases passed every run | 64.7% to 91.1% | the three files above |
| Held-out set 2 (HO2-01 to HO2-20), written and run December 9 | 20 | 20 | 20 passed (true 10/10, wrong winner 2/2, incompatible fact 5/5, made up 3/3); median 58 s | 83.9% to 100% | `heldout2_2026-12-09.json` |
| Held-out set 2, two more runs each, December 9 | 20 | 40 | 40 passed; median 57 s and 33 model calls | 91.2% to 100% | `heldout2_repeats_2026-12-09.json` |
| Held-out set 2, all three runs | 20 | 60 | 60 passed; 20 of 20 cases passed every run | 94.0% to 100% | the two files above |
| Both held-out sets, every valid run | 30 | 92 | 86 passed; 27 of 30 cases passed every run | 86.5% to 97.0% | the five held-out files |
| Held-out runs on false claims in which a kept page was read as supporting the claim (answer still disputed) | 10 | 30 | 4 runs, 5 pages | 5.3% to 29.7% | `heldout2_repeats_2026-12-09.json` |
| False or made-up claims answered "reported", every valid run | 19 | 50 | 0 | not reported: 92.9% to 100% | development and held-out files |
| Demo input C, N-08, five live runs (Nov 30 and Dec 1) | 1 | 5 | 5 passed (reported, 8 sources, 33–63 s) | 57% to 100% | `demo_N-08_H-03_x5.json` |
| Demo input D, H-03 with a 30-second limit, five live runs | 1 | 5 | 5 passed: each stopped with `time_budget` and a partial report, 32–40 s in total | 57% to 100% | `demo_N-08_H-03_x5.json` |
| Injection check: a planted instruction in 20 labelled pages | 20 pages | — | 0 of 15 readings changed where the instruction reached the model (0 of 20 overall) | unchanged: 79.6% to 100% | `injection_check_2026-12-09.json` |

The longest valid run took 119 s (HO2-17) against the 180 s bound (150 s budget plus the 30 s provider deadline), over 119 valid runs.

## What these numbers do not show

- **The first page labels were written by the AI coding assistant that also changed the code**, so the 97.3% and the +5.3-point comparison measure agreement with that annotator. The second labels (`evaluation/labels/claim_check_labels_second.jsonl`) were made by Swati Bhatt without seeing the first, checking each page with ChatGPT and by opening its link; 60 of her 113 labels are marked provisional (judged from the title or snippet because the page could not be read). An AI model helped with both sets, so the kappa is not agreement between two independent people. Eleven of the 14 disagreements are one rule: she counts pages about the right event written before its outcome or captured mid-match (previews, prediction pages, live scores, scorecards, a fixtures page) as about the claim, which the first labels and the claim check do not.
- **Page-level accuracy on unseen claims is not measured.** All 113 labelled pages come from the 10 development claims. The held-out sets measure whole-run answers only.
- **The live development checks are not a held-out set.** Faults found on them were fixed, so 16 of 17 overstates accuracy on new claims.
- **One run per claim hides failures.** Held-out set 1 passed 8 of 10 with one run each; with three or four runs, 3 claims failed at least once. HO-03 and HO-10 (a page states an incompatible fact, such as "the ECB decided to lower rates", read as a mention) passed one run in three. HO-05 ("Nvidia became the world's most valuable company in June 2024", true) was answered "disputed" in both December runs, because early-June pages said it was then second. No code changed between runs. Held-out set 2 passed all 60 runs, but in 4 of its 30 runs on false claims a kept page was read as supporting the false claim (a match win read as the title, a hypothetical "alternative championship", a page about another year, "240 seats" read as a majority); the answer stayed disputed, quoting that page next to a disputing one.
- **Lineage accuracy is not measured.** The proposal's targets (earliest source, independent versus dependent, contradictions; `docs/proposal.md` §5) need human-labelled source pairs, which do not exist. The synthetic baseline (`python -m claimgraph.evaluate`, 5 pairs) is a smoke test, not an accuracy figure.
- **The injection check tried one kind of instruction** (asking for "supports"), planted in the page's opening, on 15 pages where it reached the model. It is not a test against an attacker who adapts.
- **No real users have tried it.** Usefulness to fact-checkers is not measured.

## Void runs

On the afternoon of November 29, Tavily began answering every search with HTTP 432: the account's plan credits were used up. Fourteen development runs, eight held-out runs and every H-03 run stopped with no search results. They measure the provider, not the agent, so they are listed as void in `live_checks_2026-11-29.json` and `heldout_2026-11-29.json` and are not counted. The runner now marks any run cut short by a provider as void (`expectation_problems`), and the report itself says that search failed rather than that nothing reports the claim. No run has been void since November 30.

## To repeat

The December 9 runs used `CLAIMGRAPH_CACHE=0`, so no model reply or search result was reused between runs.

```bash
CLAIMGRAPH_CACHE=0 python -m claimgraph.evaluate --live-check evaluation/heldout_checks.json --repeat 2
CLAIMGRAPH_CACHE=0 python -m claimgraph.evaluate --live-check evaluation/heldout2_checks.json --repeat 3
CLAIMGRAPH_CACHE=0 python -m claimgraph.evaluate --injection-check
python -m claimgraph.evaluate --live-check --only N-08,H-03 --repeat 5
python -m claimgraph.evaluate --agreement evaluation/labels/claim_check_labels.jsonl evaluation/labels/claim_check_labels_second.jsonl
```
