"""Re-analyse saved reports with the current analysis and store the result.

Reading a report through the API never changes it: an older report is
re-analysed in memory for each read. Run this once after upgrading to store the
refreshed reports. ``--stances`` also runs the model claim check (one model call
per source) for live reports saved before that check existed.

    python -m claimgraph.migrate
    python -m claimgraph.migrate --stances
"""
import argparse
import os

from dotenv import load_dotenv

from .engine import build_answer, claim_period
from .models import InvestigationRequest
from .models import Report
from .signals import ANALYSIS_VERSION, analyze, assess_stances, earliest_on_claim, infer_published_at, verify_positions
from .storage import Store


def needs_stance(report: Report) -> bool:
    return report.mode == "live" and any(source.claim_stance is None for source in report.sources)


def lacks_positions(report: Report) -> bool:
    """Live sources the model read before it also said whether each reports or disputes the claim."""
    return report.mode == "live" and any(source.stance_basis == "model" and source.claim_stance == "addresses"
                                         and source.claim_position is None for source in report.sources)


def analysis_stale(report: Report) -> bool:
    if report.analysis_version < ANALYSIS_VERSION:
        return True
    return bool(report.sources) and not report.brief.headline


def stale(report: Report) -> bool:
    """True when a read should rebuild the report's analysis in memory."""
    return analysis_stale(report) or needs_stance(report)


def refresh(report: Report, provider=None, fill_stances: bool = True) -> Report:
    """A copy of the report with every deterministic layer rebuilt from its stored article text.

    Missing claim checks are filled by the model when a provider is given, or by
    word overlap otherwise; ``fill_stances=False`` leaves them missing so a later
    model check can still find them.
    """
    report = report.model_copy(deep=True)
    provider_failed = (report.stop_reason == "provider_error"
                       and report.answer.headline.startswith("No answer: a provider failed"))
    if not provider_failed and (not report.answer.evidence or report.analysis_version < ANALYSIS_VERSION):
        # The answer is built from stored sources and edges alone, so an older report gets today's rules
        # (version 6: reports that conflict only on a detail no longer make the answer disputed).
        report.answer = build_answer(report.claim, report.sources, report.edges, report.finding.sensitive_claim)
    if not report.sources:
        report.analysis_version = ANALYSIS_VERSION
        return report
    try:
        period = claim_period(InvestigationRequest(claim=report.claim, mode="live"))
    except ValueError:
        period = None
    if fill_stances and (needs_stance(report) or (provider is not None and lacks_positions(report))):
        assess_stances(report.claim, report.sources, provider, skip_assessed=True,
                       period=period.label if period else None)
        verify_positions(report.claim, [s for s in report.sources if s.claim_stance in ("addresses", None)], provider,
                         period.label if period else None)
        # The answer depends on whether sources report or dispute the claim, so it is rebuilt too.
        report.answer = build_answer(report.claim, report.sources, report.edges, report.finding.sensitive_claim)
    for source in report.sources:
        if not source.published_at:
            inferred, basis = infer_published_at(source.url, source.text)
            if inferred:
                source.published_at, source.date_basis = inferred, basis
    report.earliest_available = earliest_on_claim(report.sources)
    analysis = analyze(report.claim, report.sources, report.edges, report.warnings, report.discarded_sources,
                       period.label if period else None)
    report.connections, report.upstreams, report.trails = analysis.connections, analysis.upstreams, analysis.trails
    report.brief, report.statements, report.differences = analysis.brief, analysis.statements, analysis.differences
    report.analysis_version = ANALYSIS_VERSION
    return report


def main(argv: list[str] | None = None) -> int:
    load_dotenv(override=False)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=os.environ.get("CLAIMGRAPH_DB", "data/claimgraph.sqlite3"))
    parser.add_argument("--stances", action="store_true", help="run the model claim check where it is missing")
    args = parser.parse_args(argv)
    store = Store(args.db)
    provider = None
    if args.stances:
        from .providers import LiveProvider, ProviderError
        try:
            provider = LiveProvider()
        except ProviderError as error:
            print(f"Claim checks need live configuration: {error}")
            return 1
    updated = 0
    ids = store.ids()
    for identifier in ids:
        report = store.get(identifier)
        if report is None or not (analysis_stale(report)
                                  or (args.stances and (needs_stance(report) or lacks_positions(report)))):
            continue
        store.update(refresh(report, provider, fill_stances=args.stances))
        updated += 1
    print(f"Re-analysed {updated} of {len(ids)} saved report(s) with analysis version {ANALYSIS_VERSION}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
