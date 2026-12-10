"""Claim intake: what ClaimGraph will look for, checked before a run starts."""
import re
from datetime import date

from .engine import claim_period, claim_terms, event_time_hint
from .guards import claim_scope_problem
from .models import InvestigationRequest
from .statements import dates, figures

COORDINATED = re.compile(
    r"\b([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*){0,2})\s+and\s+(?:the\s+)?([A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*){0,2})\b")


def split_claim(claim: str) -> list[str]:
    """Suggest one claim per coordinated name: "won the House and Senate" gives two claims.

    Only names joined by "and" after the opening words are split, so a joint
    subject such as "Microsoft and Activision announced" stays whole. The parts
    are suggestions for the person to accept or ignore.
    """
    match = COORDINATED.search(claim)
    if not match or len(claim[:match.start()].split()) < 2:
        return [claim]
    prefix, suffix = claim[:match.start()], claim[match.end():]
    return [f"{prefix}{match.group(1)}{suffix}".strip(), f"{prefix}{match.group(2)}{suffix}".strip()]


def preview(claim: str, context: str = "", approximate_date: date | None = None) -> dict:
    claim = " ".join(claim.split())
    terms = sorted(claim_terms(claim))
    event_date, past, period = None, False, None
    if len(claim) >= 10:
        request = InvestigationRequest(claim=claim, context=context, approximate_date=approximate_date, mode="live")
        event_date, past = event_time_hint(request)
        found = claim_period(request)
        period = found.label if found else None
    found = [figure.text for figure in figures(claim)] + [found.text for found in dates(claim)]
    problem = claim_scope_problem(claim)
    warnings = [f"ClaimGraph will refuse this: {problem}"] if problem else []
    if not problem and len(terms) < 3:
        warnings.append("Very few specific words. Name who did what, and when.")
    if not event_date and not re.search(r"\b(19|20)\d{2}\b", f"{claim} {context}"):
        warnings.append("No date. Adding one narrows the search to the right coverage.")
    parts = split_claim(claim)
    if len(parts) > 1:
        warnings.append("This claim has more than one part. Tracing each part separately gives clearer results.")
    # The period whose coverage counts: results about an earlier occasion are left out.
    return {"terms": terms, "date": event_date.isoformat() if event_date else None, "past_event": past, "period": period,
            "figures": found, "warnings": warnings, "parts": parts if len(parts) > 1 else []}
