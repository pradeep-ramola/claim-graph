"""Evaluate ClaimGraph.

Default: run the synthetic source pairs through the conservative baseline, or the
configured live classifier with ``--live``.

    python -m claimgraph.evaluate                       # synthetic pairs, offline baseline
    python -m claimgraph.evaluate --labels FILE.jsonl   # score human labels (see claimgraph.labels)
    python -m claimgraph.evaluate --runs                # time, cost and outcomes of saved runs
    python -m claimgraph.evaluate --snapshot FILE       # record key analysis facts of saved reports
    python -m claimgraph.evaluate --check-snapshot FILE # list reports whose analysis changed since then
    python -m claimgraph.evaluate --claim-checks        # claim check vs people's corrections, as the runs decided
    python -m claimgraph.evaluate --claim-checks --live # the same pages re-checked by the current claim check
    python -m claimgraph.evaluate --live-check          # run evaluation/live_checks.json live (paid calls)
    python -m claimgraph.evaluate --live-check --only N-08,H-03 --repeat 5   # chosen checks, each five times
    python -m claimgraph.evaluate --claim-checks --live --compare   # saved runs against the current check, paired

Rates come with a 95% Wilson interval, and the paired comparison with a bootstrap interval.
"""
import argparse
import hashlib
import json
import math
import os
import random
import statistics
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

from .engine import conservative_relation, validate_edge
from .models import Article, InvestigationRequest, Relation, Source
from .providers import LiveProvider, ProviderError

LABELS = [r.value for r in Relation]
LIVE_CHECKS = Path(__file__).parents[1] / "evaluation/live_checks.json"
# The form's default budgets, so a check runs the way a person's run does.
LIVE_BUDGET = {"max_sources": 8, "max_searches": 4, "max_extractions": 3, "max_steps": 8, "max_seconds": 150}


def wilson_interval(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    """The 95% Wilson score interval for a rate: honest at small n and at 0% or 100%."""
    if not total:
        return None
    rate = successes / total
    denominator = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / denominator
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / denominator
    return [round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)]


def paired_comparison(before: list[bool], after: list[bool], resamples: int = 10000, seed: int = 0) -> dict:
    """Two versions judged on the same cases: the change in rate, a paired bootstrap interval, and McNemar's test."""
    pairs = list(zip(before, after, strict=True))
    n = len(pairs)
    if not n:
        return {"cases": 0}
    fixed = sum(1 for old, new in pairs if not old and new)
    broken = sum(1 for old, new in pairs if old and not new)
    generator = random.Random(seed)
    differences = sorted(
        sum(new - old for old, new in (pairs[generator.randrange(n)] for _ in range(n))) / n
        for _ in range(resamples))
    discordant = fixed + broken
    # Exact two-sided McNemar test: the smaller discordant count against Binomial(discordant, 1/2).
    p_value = (min(1.0, 2 * sum(math.comb(discordant, k) for k in range(min(fixed, broken) + 1)) / 2 ** discordant)
               if discordant else 1.0)
    return {"cases": n, "before": sum(before), "after": sum(after),
            "difference": round((sum(after) - sum(before)) / n, 3),
            "difference_interval_95": [round(differences[int(0.025 * resamples)], 3),
                                       round(differences[int(0.975 * resamples) - 1], 3)],
            "fixed": fixed, "broken": broken, "mcnemar_p": round(p_value, 4),
            "method": f"paired bootstrap, {resamples} resamples, seed {seed}; exact McNemar test"}


def score(rows):
    labels = LABELS
    matrix = {gold: {pred: 0 for pred in labels} for gold in labels}
    for gold, pred in rows:
        matrix[gold][pred] += 1
    f1s = []
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[g][label] for g in labels if g != label)
        fn = sum(matrix[label][p] for p in labels if p != label)
        f1s.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0)
    dependent = sum(matrix["dependent"].values())
    predicted_dependent = sum(matrix[g]["dependent"] for g in labels)
    return {"pairs": len(rows), "accuracy": sum(g == p for g, p in rows) / len(rows) if rows else None,
            "macro_f1_all_five_labels": sum(f1s) / len(labels),
            "dependency_precision": matrix["dependent"]["dependent"] / predicted_dependent if predicted_dependent else None,
            "dependency_recall": matrix["dependent"]["dependent"] / dependent if dependent else None,
            "false_independence_rate": matrix["dependent"]["independent"] / dependent if dependent else None,
            "abstention_rate": sum(p == "unclear" for _, p in rows) / len(rows) if rows else None,
            "confusion_matrix": matrix}


def cohen_kappa(pairs: list[tuple[str, str]]) -> float | None:
    """Agreement between two annotators beyond chance (1 is perfect, 0 is chance)."""
    if not pairs:
        return None
    n = len(pairs)
    observed = sum(a == b for a, b in pairs) / n
    labels = {label for pair in pairs for label in pair}
    expected = sum((sum(a == label for a, _ in pairs) / n) * (sum(b == label for _, b in pairs) / n) for label in labels)
    return 1.0 if expected == 1 else (observed - expected) / (1 - expected)


def gold_of(row: dict):
    """Explicit gold, else the annotators' shared answer, else the only annotator's answer."""
    if row.get("gold") is not None:
        return row["gold"], "adjudicated"
    first, second = row.get("annotator_1"), row.get("annotator_2")
    if first is not None and second is not None:
        return (first, "agreed") if first == second else (None, "disagreed")
    if first is not None or second is not None:
        return (first if first is not None else second), "single"
    return None, "unlabelled"


def evaluate_labels(rows: list[dict]) -> dict:
    pairs = [row for row in rows if row.get("task") == "pair"]
    both = [(row["annotator_1"], row["annotator_2"]) for row in pairs
            if row.get("annotator_1") in LABELS and row.get("annotator_2") in LABELS]
    scored, basis = [], Counter()
    for row in pairs:
        gold, how = gold_of(row)
        basis[how] += 1
        if gold in LABELS and row.get("system") in LABELS:
            scored.append((gold, row["system"]))
    earliest = [(gold_of(row)[0], row.get("system")) for row in rows if row.get("task") == "earliest"]
    earliest = [(gold, system) for gold, system in earliest if gold is not None]
    differences = [gold_of(row)[0] for row in rows if row.get("task") == "difference"]
    differences = [value for value in differences if isinstance(value, bool)]
    return {
        "pair_labels": dict(basis),
        "annotator_agreement": {"pairs": len(both), "percent": (sum(a == b for a, b in both) / len(both)) if both else None,
                                "cohen_kappa": cohen_kappa(both)},
        "system_vs_gold": score(scored),
        "earliest_source_accuracy": (sum(gold == system for gold, system in earliest) / len(earliest)) if earliest else None,
        "earliest_labelled": len(earliest),
        "figure_difference_precision": (sum(differences) / len(differences)) if differences else None,
        "figure_differences_labelled": len(differences),
    }


def run_summary(store) -> dict:
    """How long saved live runs took, what they cost, and how often comparisons resolved."""
    reports = [report for report in (store.get(i) for i in store.ids()) if report is not None]
    live = [report for report in reports if report.mode == "live"]
    durations = [(r.trace[-1].timestamp - r.trace[0].timestamp).total_seconds() for r in live if len(r.trace) > 1]
    edges = [edge for report in live for edge in report.edges]
    usage_keys = sorted({key for report in live for key in report.usage})

    def median(values):
        return round(statistics.median(values), 1) if values else None

    return {
        "reports": len(reports), "live_reports": len(live),
        "median_seconds": median(durations), "max_seconds": round(max(durations), 1) if durations else None,
        "comparisons": len(edges),
        "resolved_share": round(sum(e.relation != Relation.unclear for e in edges) / len(edges), 3) if edges else None,
        "median_usage": {key: median([r.usage[key] for r in live if key in r.usage]) for key in usage_keys},
        "stop_reasons": dict(Counter(r.stop_reason for r in live)),
    }


def snapshot(store) -> dict:
    from .migrate import refresh, stale
    facts = {}
    for identifier in store.ids():
        report = store.get(identifier)
        if report is None:
            continue
        report = refresh(report) if stale(report) else report
        facts[identifier] = {
            "claim": report.claim, "trails": len(report.trails), "statements": len(report.statements),
            "differences": sorted(f"{d.source}>{d.target}" for d in report.differences),
            "verified": sum(e.relation != Relation.unclear for e in report.edges),
            "earliest": report.earliest_available, "headline": report.brief.headline,
        }
    return facts


def synthetic(dataset: Path, live: bool) -> dict:
    provider = LiveProvider() if live else None
    predictions = []
    failures = 0
    for line in dataset.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        gold = Relation(case["gold"]).value
        sources = [Source(id=f"s{i+1}", content_hash=hashlib.sha256(article["text"].encode()).hexdigest(), **article)
                   for i, article in enumerate(case["articles"])]
        if len(sources) != 2:
            raise ValueError("Each evaluation case requires exactly two articles in known comparison order")
        try:
            edge = provider.classify(case["claim"], *sources) if provider else conservative_relation(*sources)
            predicted = validate_edge(edge, *sources).relation.value
        except ProviderError:
            failures += 1
            predicted = "unclear"
        predictions.append((gold, predicted))
    return {"dataset": str(dataset), "mode": "live" if provider else "offline_baseline",
            "provider_failures": failures, **score(predictions)}


def _reviewed_page(store, row: dict):
    """The page a person reviewed, as the run read it, and the claim's period (or None)."""
    from .engine import claim_period
    report = store.get(row["report_id"])
    if report is None:
        return None, None
    try:
        period = claim_period(InvestigationRequest(claim=report.claim, mode="live"))
    except ValueError:
        period = None
    for source in report.sources:
        if str(source.url) == row["url"]:
            return Article(url=source.url, title=source.title, text=source.text, published_at=source.published_at), period
    for item in report.discarded_sources:
        if str(item.url) == row["url"] and item.text:
            return Article(url=item.url, title=item.title, text=item.text, published_at=item.published_at), period
    return None, period


def _ruled_out(claim: str, article: Article, period) -> bool:
    """The rules a run applies before the model reads a page: listings and hubs, relevance, and dates."""
    from .engine import assess_relevance, dated_outside, is_index_page
    if is_index_page(article, claim) or not assess_relevance(claim, article)[0]:
        return True
    return dated_outside(claim, article, period) is not None


def claim_check_scores(store, provider=None) -> dict:
    """How often the claim check agreed with people's corrections.

    Without a provider this scores what the saved runs decided. With one, it re-runs the
    current claim check on each reviewed page as the run read it, to measure a prompt or
    model change on the same pages. A person's latest review of a page counts.
    """
    from .signals import check_claim
    latest: dict[tuple[str, str], dict] = {}
    for row in store.claim_reviews():
        if row["about"] in ("yes", "no"):
            latest[(row["report_id"], row["url"])] = row
    from .engine import faithful_rewrite
    rewrites: dict[str, str] = {}

    def model_claim(claim: str) -> str:
        """The claim as a run's model steps read it."""
        if claim not in rewrites:
            rewritten = None
            if hasattr(provider, "normalize_claim"):
                try:
                    rewritten = provider.normalize_claim(claim)
                except ProviderError:
                    rewritten = None
            rewrites[claim] = rewritten if faithful_rewrite(claim, rewritten) else claim
        return rewrites[claim]

    scored, skipped = [], 0
    for row in latest.values():
        about, position = row["predicted_about"], row["predicted_position"]
        if provider is not None:
            article, period = _reviewed_page(store, row)
            if article is None:
                skipped += 1
                continue
            if _ruled_out(row["claim"], article, period):
                about, position = "no", None
            else:
                try:
                    stance, quote, position = check_claim(provider, model_claim(row["claim"]), article,
                                                          period.label if period else None)
                except ProviderError:
                    skipped += 1
                    continue
                about, position = ("yes", position) if stance == "addresses" else ("no", None)
        scored.append({"report_id": row["report_id"], "title": row["title"], "url": row["url"],
                       "labelled": row["about"], "decided": about,
                       "labelled_position": row["position"], "decided_position": position})
    agree = sum(item["labelled"] == item["decided"] for item in scored)
    with_positions = [item for item in scored if item["labelled"] == "yes" == item["decided"]
                      and item["labelled_position"] and item["decided_position"]]
    return {
        "mode": "current claim check" if provider is not None else "as the saved runs decided",
        "reviewed_pages": len(latest),
        "scored": len(scored),
        "skipped": skipped,
        "about_accuracy": round(agree / len(scored), 3) if scored else None,
        "about_correct": agree,
        "about_interval_95": wilson_interval(agree, len(scored)),
        "wrongly_kept": sum(item["labelled"] == "no" and item["decided"] == "yes" for item in scored),
        "wrongly_left_out": sum(item["labelled"] == "yes" and item["decided"] == "no" for item in scored),
        "position_scored": len(with_positions),
        "position_accuracy": (round(sum(item["labelled_position"] == item["decided_position"] for item in with_positions)
                                    / len(with_positions), 3) if with_positions else None),
        "position_correct": sum(item["labelled_position"] == item["decided_position"] for item in with_positions),
        "position_interval_95": wilson_interval(
            sum(item["labelled_position"] == item["decided_position"] for item in with_positions), len(with_positions)),
        "disagreements": [item for item in scored if item["labelled"] != item["decided"] or (
            item in with_positions and item["labelled_position"] != item["decided_position"])][:25],
        "pages": scored,
    }


def compare_claim_checks(store, provider) -> dict:
    """The saved runs' decisions against the current claim check on the same corrected pages, paired by page."""
    before = claim_check_scores(store)
    after = claim_check_scores(store, provider)
    decided = {(item["report_id"], item["url"]): item for item in after["pages"]}
    paired = [(item["labelled"] == item["decided"], decided[key]["labelled"] == decided[key]["decided"])
              for item in before["pages"] if (key := (item["report_id"], item["url"])) in decided]
    summary = {key: value for key, value in after.items() if key != "pages"}
    return {"before": {key: value for key, value in before.items() if key not in ("pages", "disagreements")},
            "after": summary, "keep_or_leave_out": paired_comparison([old for old, _ in paired],
                                                                    [new for _, new in paired])}


def expectation_problems(report, expect: dict, seconds: float) -> list[str]:
    """What a live run got wrong against one check's expectations; empty when it passed."""
    problems = []
    if report.stop_reason == "provider_error" and expect.get("stop_reason") != "provider_error":
        # A run cut short by a failed provider says nothing about the agent: it never counts as a pass.
        failure = next((warning for warning in report.warnings if warning.startswith(("Tavily", "BullsAI"))),
                       "a provider failed")
        problems.append(f"void: {failure}")
    kept = [source for source in report.sources if source.claim_stance not in ("related", "unrelated")]
    answer = report.answer.status.value
    if expect.get("answer") and answer != expect["answer"]:
        problems.append(f"answer was {answer}, expected {expect['answer']}")
    if expect.get("answer_in") and answer not in expect["answer_in"]:
        problems.append(f"answer was {answer}, expected one of {', '.join(expect['answer_in'])}")
    reporting = [source for source in kept if source.claim_position == "supports"]
    if "max_reporting" in expect and len(reporting) > expect["max_reporting"]:
        problems.append(f"{len(reporting)} source(s) reported the claim, expected at most {expect['max_reporting']}")
    if "min_sources" in expect and len(kept) < expect["min_sources"]:
        problems.append(f"kept {len(kept)} source(s), expected at least {expect['min_sources']}")
    if "max_sources" in expect and len(kept) > expect["max_sources"]:
        problems.append(f"kept {len(kept)} source(s), expected at most {expect['max_sources']}")
    for fragment in expect.get("no_url", []):
        hits = [str(source.url) for source in kept if fragment in str(source.url)]
        if hits:
            problems.append(f"kept a page it must not ({fragment}): {hits[0]}")
    if expect.get("stop_reason") and report.stop_reason != expect["stop_reason"]:
        problems.append(f"stopped by {report.stop_reason}, expected {expect['stop_reason']}")
    limit = expect.get("max_seconds", LIVE_BUDGET["max_seconds"] + 60)
    if seconds > limit:
        problems.append(f"took {seconds:.0f} s, more than {limit} s")
    return problems


def live_check(path: Path, provider_factory=None, only: set[str] | None = None, repeat: int = 1) -> dict:
    """Run each check's claim live and compare the result with what it expects. Makes paid provider calls.

    A check may set its own budget (``budget``, over the form's defaults), so a time-limit case runs
    with a short limit. ``only`` picks checks by ID and ``repeat`` runs each that many times.
    """
    import time

    from .engine import investigate
    results = []
    checks = [check for check in json.loads(path.read_text(encoding="utf-8"))
              if not only or check.get("id") in only]
    for check in checks:
        for attempt in range(1, repeat + 1):
            results.append(_one_live_check(check, attempt, provider_factory, investigate, time))
    passed = sum(result["passed"] for result in results)
    void = sum(any(problem.startswith(("void:", "provider error:")) for problem in result["problems"])
               for result in results)
    # Void runs (a provider failed) are reported but left out of the rate: they measure the provider, not the agent.
    return {"checks": len(results), "passed": passed, "void": void,
            "pass_interval_95": wilson_interval(passed, len(results) - void), "results": results}


def _one_live_check(check: dict, attempt: int, provider_factory, investigate, time) -> dict:
    started = time.monotonic()
    budget = {**LIVE_BUDGET, **check.get("budget", {})}
    try:
        report = investigate(InvestigationRequest(claim=check["claim"], mode="live", **budget),
                             (provider_factory or LiveProvider)())
    except ProviderError as error:
        return {"id": check.get("id"), "attempt": attempt, "claim": check["claim"], "passed": False,
                "problems": [f"provider error: {error}"]}
    seconds = time.monotonic() - started
    problems = expectation_problems(report, check.get("expect", {}), seconds)
    return {
            "id": check.get("id"), "attempt": attempt, "claim": check["claim"], "passed": not problems,
            "problems": problems, "answer": report.answer.status.value, "stop_reason": report.stop_reason,
            # Each kept page with how it was read, so a failed check shows which page and sentence to look at.
            "kept": [{"position": source.claim_position, "title": source.title[:90], "url": str(source.url),
                      "quote": (source.claim_quote or "")[:200]}
                     for source in report.sources if source.claim_stance not in ("related", "unrelated")],
            "left_out": len(report.discarded_sources), "seconds": round(seconds), "usage": report.usage,
    }


def main(argv: list[str] | None = None) -> int:
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=Path(__file__).parents[1] / "evaluation/synthetic.jsonl")
    parser.add_argument("--live", action="store_true", help="Makes paid/configured external API calls")
    parser.add_argument("--labels", type=Path, help="JSONL file of human labels from claimgraph.labels")
    parser.add_argument("--runs", action="store_true", help="Summarise saved runs in the database")
    parser.add_argument("--snapshot", type=Path, help="Write key analysis facts of saved reports to this file")
    parser.add_argument("--check-snapshot", type=Path, help="Compare saved reports with an earlier snapshot")
    parser.add_argument("--live-check", nargs="?", const=LIVE_CHECKS, type=Path,
                        help="Run the live checks (default evaluation/live_checks.json); paid provider calls")
    parser.add_argument("--only", help="With --live-check: comma-separated check IDs, such as N-08,H-03")
    parser.add_argument("--repeat", type=int, default=1, help="With --live-check: run each chosen check this many times")
    parser.add_argument("--compare", action="store_true",
                        help="With --claim-checks --live: pair the saved runs' decisions with the current check's")
    parser.add_argument("--claim-checks", action="store_true",
                        help="Score the claim check against people's corrections (add --live to re-check the pages)")
    parser.add_argument("--db", default=os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    args = parser.parse_args(argv)

    if args.labels:
        rows = [json.loads(line) for line in args.labels.read_text(encoding="utf-8").splitlines() if line.strip()]
        print(json.dumps(evaluate_labels(rows), indent=2))
        return 0
    if args.live_check:
        try:
            only = {item.strip() for item in args.only.split(",")} if args.only else None
            summary = live_check(args.live_check, only=only, repeat=max(1, args.repeat))
        except ProviderError as error:
            print(f"Live checks need live configuration: {error}")
            return 1
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0 if summary["passed"] == summary["checks"] else 1
    if args.claim_checks:
        from .storage import Store
        provider = None
        if args.live:
            try:
                provider = LiveProvider()
            except ProviderError as error:
                print(f"Re-checking pages needs live configuration: {error}")
                return 1
        store = Store(args.db)
        if args.compare and provider is not None:
            print(json.dumps(compare_claim_checks(store, provider), indent=2, ensure_ascii=False))
            return 0
        scores = claim_check_scores(store, provider)
        scores.pop("pages")
        print(json.dumps(scores, indent=2, ensure_ascii=False))
        return 0
    if args.runs or args.snapshot or args.check_snapshot:
        from .storage import Store
        store = Store(args.db)
        if args.runs:
            print(json.dumps(run_summary(store), indent=2))
        if args.snapshot:
            args.snapshot.write_text(json.dumps(snapshot(store), indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"Wrote analysis snapshot of {len(store.ids())} report(s) to {args.snapshot}.")
        if args.check_snapshot:
            before = json.loads(args.check_snapshot.read_text(encoding="utf-8"))
            now = snapshot(store)
            changed = {key: {"before": before.get(key), "now": value} for key, value in now.items()
                       if key in before and before[key] != value}
            print(json.dumps({"compared": len(set(before) & set(now)), "changed": changed}, indent=2, ensure_ascii=False))
            return 1 if changed else 0
        return 0
    print(json.dumps(synthetic(args.dataset, args.live), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
