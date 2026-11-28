"""Evaluate ClaimGraph.

Default: run the synthetic source pairs through the conservative baseline, or the
configured live classifier with ``--live``.

    python -m claimgraph.evaluate                       # synthetic pairs, offline baseline
    python -m claimgraph.evaluate --labels FILE.jsonl   # score human labels (see claimgraph.labels)
    python -m claimgraph.evaluate --runs                # time, cost and outcomes of saved runs
    python -m claimgraph.evaluate --snapshot FILE       # record key analysis facts of saved reports
    python -m claimgraph.evaluate --check-snapshot FILE # list reports whose analysis changed since then
"""
import argparse
import hashlib
import json
import os
import statistics
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

from .engine import conservative_relation, validate_edge
from .models import Relation, Source
from .providers import LiveProvider, ProviderError

LABELS = [r.value for r in Relation]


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


def main(argv: list[str] | None = None) -> int:
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=Path, default=Path(__file__).parents[1] / "evaluation/synthetic.jsonl")
    parser.add_argument("--live", action="store_true", help="Makes paid/configured external API calls")
    parser.add_argument("--labels", type=Path, help="JSONL file of human labels from claimgraph.labels")
    parser.add_argument("--runs", action="store_true", help="Summarise saved runs in the database")
    parser.add_argument("--snapshot", type=Path, help="Write key analysis facts of saved reports to this file")
    parser.add_argument("--check-snapshot", type=Path, help="Compare saved reports with an earlier snapshot")
    parser.add_argument("--db", default=os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    args = parser.parse_args(argv)

    if args.labels:
        rows = [json.loads(line) for line in args.labels.read_text(encoding="utf-8").splitlines() if line.strip()]
        print(json.dumps(evaluate_labels(rows), indent=2))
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
