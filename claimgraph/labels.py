"""Export saved reports for human labelling, and turn in-app reviews into labels.

    python -m claimgraph.labels export --out evaluation/labels/to_label.jsonl
    python -m claimgraph.labels reviews --out evaluation/labels/reviews.jsonl

Each exported line is one judgement for a person to make:

* ``pair``: the relationship between two compared sources (one of the five labels);
* ``earliest``: which retrieved source is the earliest about the claim;
* ``difference``: whether a flagged figure difference is a real difference.

Two people fill ``annotator_1`` and ``annotator_2`` independently, and a third fills
``gold`` where they disagree. Lines carry URLs, titles and short exact quotes, never
full article text. ``python -m claimgraph.evaluate --labels FILE`` scores the result.
"""
import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from .migrate import refresh, stale
from .storage import Store

RELATIONS = ("independent", "dependent", "update", "contradiction", "unclear")


def _source(report, source_id: str) -> dict:
    source = next((s for s in report.sources if s.id == source_id), None)
    statement = next((s for s in report.statements if s.source_id == source_id), None)
    if source is None:
        upstream = next((u for u in report.upstreams if u.id == source_id), None)
        return {"id": source_id, "url": upstream.url if upstream else None,
                "title": upstream.name if upstream else source_id, "published_at": None, "statement": None}
    return {"id": source.id, "url": str(source.url), "title": source.title,
            "published_at": source.published_at.isoformat() if source.published_at else None,
            "statement": statement.quote[:300] if statement else None}


def export_rows(store: Store) -> list[dict]:
    rows = []
    for identifier in store.ids():
        report = store.get(identifier)
        if report is None or not report.sources:
            continue
        report = refresh(report) if stale(report) else report
        blank = {"annotator_1": None, "annotator_2": None, "gold": None, "note": ""}
        for edge in report.edges:
            signals = sorted({c.kind.value for c in report.connections
                              if {c.source, c.target} == {edge.source, edge.target}})
            rows.append({"task": "pair", "report_id": report.id, "claim": report.claim,
                         "a": _source(report, edge.source), "b": _source(report, edge.target),
                         "system": edge.relation.value, "signals": signals, **blank})
        rows.append({"task": "earliest", "report_id": report.id, "claim": report.claim,
                     "sources": [_source(report, s.id) for s in report.sources],
                     "system": report.earliest_available, **blank})
        for difference in report.differences:
            rows.append({"task": "difference", "report_id": report.id, "claim": report.claim,
                         "a": _source(report, difference.source), "b": _source(report, difference.target),
                         "detail": difference.detail, "system": True, **blank})
    return rows


def review_rows(store: Store) -> list[dict]:
    """In-app reviews as single-annotator pair labels."""
    rows = []
    reports = {}
    for review in store.reviews():
        report = reports.get(review["report_id"])
        if report is None:
            report = store.get(review["report_id"])
            if report is None:
                continue
            report = reports.setdefault(review["report_id"], refresh(report) if stale(report) else report)
        edge = next((e for e in report.edges if {e.source, e.target} == {review["source"], review["target"]}), None)
        system = edge.relation.value if edge else None
        label = review.get("label")
        if label == "no_link":
            label = "unclear"
        if not label and review["verdict"] == "correct":
            label = system
        rows.append({"task": "pair", "report_id": report.id, "claim": report.claim,
                     "a": _source(report, review["source"]), "b": _source(report, review["target"]),
                     "system": system, "annotator_1": label if label in RELATIONS else None, "annotator_2": None,
                     "gold": None, "verdict": review["verdict"], "reviewer": review.get("reviewer") or "",
                     "note": review.get("note") or ""})
    return rows


def write_jsonl(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["export", "reviews"])
    parser.add_argument("--db", default=os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    store = Store(args.db)
    rows = export_rows(store) if args.command == "export" else review_rows(store)
    write_jsonl(rows, args.out)
    counts = {task: sum(row["task"] == task for row in rows) for task in ("pair", "earliest", "difference")}
    print(f"Wrote {len(rows)} line(s) to {args.out}: " + ", ".join(f"{n} {task}" for task, n in counts.items() if n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
