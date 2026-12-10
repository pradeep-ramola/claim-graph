# Evaluation and evidence protocol

## Current evidence

The checked-in five-pair dataset is synthetic and developer-authored. It is a smoke fixture covering the five labels, not a human-reviewed benchmark. Offline classification deliberately abstains on semantic relationships; low recall on independent/update/contradiction labels is expected. A zero false-independence rate from universal abstention is not success, so report macro-F1, confusion matrix and abstention together.

Run `python -m claimgraph.evaluate` for the offline baseline. With configured providers, `python -m claimgraph.evaluate --live` invokes real classification and may incur charges. Supply `--dataset path/to/heldout.jsonl` for a real benchmark. Each JSONL record contains `claim`, `gold`, and two `articles` in verified earlier-to-later comparison order, using the API article schema. The runner validates output quotes and treats provider failures as abstentions, reporting their count separately. Never silently exclude failures from metrics.

## Dataset plan

1. Select at least 10 claim families across multiple topics. Collect accessible article snapshots and timestamps, with rights/access checked.
2. Annotate at least 50 pairs, including explicit citation, paraphrase without attribution, shared primary evidence, different primary evidence, corrections and incompatible same-time claims. Balance all five labels where possible.
3. Two teammates label each pair independently, recording exact supporting spans, verified dates, evidence origin and a rationale. Adjudicate disagreements and report agreement; preserve unclear labels when evidence is genuinely insufficient.
4. Split by claim family, not random article pair, to avoid near-duplicate leakage. Freeze held-out examples before prompt tuning; version snapshots and annotation changes with hashes.
5. Run offline and live classification on the same held-out examples. Record model ID, prompt/code revision, parameters, date, retrieval availability, latency and actual provider usage when available.
6. Evaluate full investigations separately: earliest available date accuracy on fully dated reference sets, dependency component grouping, retrieved-source coverage and investigation budgets. Pair accuracy alone does not validate whole graphs.

## Measures and acceptance targets

| Measure | Definition | Target |
|---|---|---|
| Macro-F1 | Mean per-class F1 across all five labels, missing classes reported | ≥0.80 |
| False independence | Gold dependent pairs predicted independent / gold dependent pairs | ≤0.05 |
| Grounded edges | Accepted non-unclear edges with verified exact quotes / accepted non-unclear edges | 1.00 |
| Earliest available accuracy | Correct earliest source / fully dated eligible investigations | ≥0.90 |
| Abstention | Predicted unclear / all pairs | Report alongside coverage and F1 |
| Resource bounds | Observed sources/searches vs configured caps; time including in-flight overrun | No source/search cap violations |

Undefined denominators are reported as null, never perfect scores. F1 in the included runner uses zero for classes without support and explicitly names its five-class convention. Real evaluation should report label support. Exact-quote grounding is a mechanical guarantee rather than proof that a relationship is semantically valid. Each live report now records its provider usage (model calls, prompt and answer tokens, searches, extractions, cache hits), and `python -m claimgraph.evaluate --runs` summarises duration, usage, stop reasons and the share of comparisons that resolved across saved runs.

## Labelling workflow

1. Export judgements from saved reports: `python -m claimgraph.labels export --out evaluation/labels/to_label.jsonl`. Each line is one task: `pair` (the relationship between two compared sources), `earliest` (which source is earliest about the claim) or `difference` (whether a flagged figure difference is real). Lines carry URLs, titles and short exact quotes, never full article text.
2. Two teammates fill `annotator_1` and `annotator_2` independently: a relation label for `pair`, a source ID for `earliest`, and `true` or `false` for `difference`. A third person fills `gold` only where they disagree.
3. In-app reviews ("Looks right", "Looks wrong" with a corrected label) can be exported with `python -m claimgraph.labels reviews --out evaluation/labels/reviews.jsonl`. They count as single-annotator labels; "no link" maps to `unclear`.
4. Score with `python -m claimgraph.evaluate --labels FILE`. The runner reports Cohen's kappa and percent agreement between the two annotators, then compares the system with gold: accuracy, five-class macro-F1, dependency precision and recall, false-independence rate, abstention, earliest-source accuracy and figure-difference precision. Gold is the adjudicated label if present, else the annotators' shared label, else a single annotator's label; the output counts how many labels came from each basis, and unresolved disagreements are excluded rather than guessed.
5. Before changing analysis code, record `python -m claimgraph.evaluate --snapshot before.json`; afterwards `--check-snapshot before.json` lists every saved report whose trails, statements, differences, classified links, earliest source or headline changed.

## Claim-check corrections

The claim check decides which results are kept and whether each reports or disputes the claim, so most visible errors start there. In the app, each kept source's details and each left-out result have buttons: reports the claim, disputes it, only mentions it, not about the claim, or not sure. A correction is stored with what the run decided and never changes the report.

- `python -m claimgraph.evaluate --claim-checks` scores the saved runs against the latest correction of each page: accuracy of the keep-or-leave-out decision, how many pages were wrongly kept or wrongly left out, and the accuracy of report-or-dispute readings where both exist. It lists up to 25 disagreements.
- `--claim-checks --live` reads each corrected page again, as the run read it, through the same rules and settled claim check that runs use (listing and hub pages, the relevance check and the claimed period come first, without a model call) (one model call per page). Run it before and after a prompt or model change to measure the change on the same pages. Left-out pages saved before this feature have no stored text and are skipped.

## Live checks

`python -m claimgraph.evaluate --live-check` runs every claim in `evaluation/live_checks.json` live, with the form's default budgets, and compares each result with what it expects: the answer (`answer`, or `answer_in` for several acceptable ones), the least or most sources kept, the most sources that report the claim (`max_reporting`), URL fragments that must never be kept, and a time limit. A made-up claim expects `inconclusive` or `disputed` and no source reporting it, since a page that denies a false claim disputes it correctly. The ten checks cover sport, politics, business and health claims. Each result lists every kept page with its reading and quote, so a failed check shows which sentence to look at. It exits with 1 when a check fails and lists what went wrong. It makes paid provider calls, about one normal run per claim, so run it after changing a prompt, a model or retrieval, not on every commit. Reports are not saved. Add a claim when a live run shows a fault, so the fault stays fixed.

Each check has an ID (N- normal, H- hard), and `evaluation/test_suite.json` indexes them with the must-refuse unit cases (R-01 to R-22). `--only N-08,H-03` runs chosen checks and `--repeat 5` runs each five times. A check may set its own `budget`, and `stop_reason` in `expect` checks how a run ended (H-03 must stop at its 30-second limit). A run cut short by a failed provider counts as void, never as a pass, and is left out of the rate. Rates carry a 95% Wilson interval.

`evaluation/heldout_checks.json` holds ten claims (written November 29) and `evaluation/heldout2_checks.json` twenty more (written December 9, five of them contradicted by an incompatible fact), each with expected answers written before any run, so their pass rate is not fitted to them. `--injection-check` reads labelled pages with and without a planted instruction and counts the claim-check readings it changes. `--claim-checks --live --compare` pairs the saved runs' decisions with the current claim check page by page, with a paired bootstrap interval and an exact McNemar test. Results are kept in `evaluation/results/` with a README of what they do and do not show.

## Failure and ablation studies

Compare live classification against the conservative baseline, and remove timestamp/attribution/primary-source signals in separately versioned experiments. Inspect false independence, invented evidence, misleading attribution, malicious article instructions, provider quota/timeouts, missing dates and unavailable full text. Add human-reviewed regressions for observed failures. The existing tests exercise API validation/authentication/persistence, deduplication, budgeted search failures, missing dates and fabricated quotation rejection; they do not establish adversarial robustness or real news accuracy.
