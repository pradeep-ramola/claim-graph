"""Run source-pair labels through the conservative baseline or configured live classifier."""
import argparse
import hashlib
import json
from pathlib import Path

from .engine import conservative_relation, validate_edge
from .models import Relation, Source
from .providers import LiveProvider, ProviderError


def score(rows):
    labels = [r.value for r in Relation]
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
    return {"pairs": len(rows), "accuracy": sum(g == p for g, p in rows) / len(rows) if rows else None,
            "macro_f1_all_five_labels": sum(f1s) / len(labels),
            "false_independence_rate": matrix["dependent"]["independent"] / dependent if dependent else None,
            "abstention_rate": sum(p == "unclear" for _, p in rows) / len(rows) if rows else None,
            "confusion_matrix": matrix}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path(__file__).parents[1] / "evaluation/synthetic.jsonl")
    parser.add_argument("--live", action="store_true", help="Makes paid/configured external API calls")
    args = parser.parse_args()
    provider = LiveProvider() if args.live else None
    predictions = []
    failures = 0
    for line in args.dataset.read_text(encoding="utf-8").splitlines():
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
    print(json.dumps({"dataset": str(args.dataset), "mode": "live" if provider else "offline_baseline",
                      "provider_failures": failures, **score(predictions)}, indent=2))


if __name__ == "__main__":
    main()
