import calendar
import hashlib
import inspect
import logging
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .models import (
    AgentAction, AnswerStatus, Article, ClaimAnswer, DiscardedSource, Edge, Event, Evidence,
    Finding, FindingStatus, InvestigationRequest, Lineage, Relation, Report, Source, SourceKind,
)
from .providers import Provider, ProviderError
from .signals import (
    ANALYSIS_VERSION, ASSET_PATH, GENERIC_HOST_LABELS, WIRE_DATELINE, WIRE_DOMAINS, analyze, assess_stances,
    detect_connections, earliest_on_claim, infer_published_at, registrable_label, settle_stance, shared_passage,
    check_claim, stance_parts, verify_positions,
)
from .statements import _stem, build_statements, compare_statements, extract_statement
from .guards import seed_url_problem
from .workflow import WorkflowState


STOP_WORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "been", "being", "by",
    "did", "do", "does", "for", "from", "had", "has", "have", "in", "is", "it",
    "of", "on", "or", "said", "says", "that", "the", "their", "this", "to", "was",
    "were", "what", "when", "where", "which", "who", "why", "will", "with", "would",
}
SENSITIVE_TERMS = {
    "affair", "assault", "abuse", "crime", "criminal", "fraud", "harassment", "rape",
    "sexual", "stole", "theft",
}
REPORTING_DOMAINS = {
    "apnews.com", "bbc.com", "bbc.co.uk", "bloomberg.com", "cnn.com", "cnbc.com",
    "ft.com", "npr.org", "nytimes.com", "reuters.com", "theguardian.com", "wsj.com",
}
MAX_COMPARISONS_PER_SOURCE = 3
ANSWER_TERM_ALIASES = {
    "won": "win",
    "wins": "win",
}
LOW_VALUE_LINK_HOSTS = {
    "bsky.app", "facebook.com", "instagram.com", "linkedin.com", "threads.net",
    "twitter.com", "x.com", "youtube.com",
}
PUBLISHER_ALIASES = {
    "apnews.com": {"ap", "ap news", "associated press"},
    "bbc.com": {"bbc"},
    "bbc.co.uk": {"bbc"},
    "bloomberg.com": {"bloomberg"},
    "cnbc.com": {"cnbc"},
    "cnn.com": {"cnn"},
    "ft.com": {"financial times", "ft"},
    "npr.org": {"npr"},
    "nytimes.com": {"new york times", "nyt"},
    "reuters.com": {"reuters"},
    "theguardian.com": {"the guardian", "guardian"},
    "wsj.com": {"wall street journal", "wsj"},
}


def claim_terms(value: str) -> set[str]:
    """Extract stable lexical anchors for a conservative relevance screen."""
    normalized = re.sub(r"(?<=\w)-(?=\w)", "", value.lower())
    tokens = re.findall(r"[a-z0-9]+", normalized)
    return {token for token in tokens if token not in STOP_WORDS and (len(token) >= 3 or token.isdigit())}


BLOCKED_TITLE = re.compile(
    r"^\s*(access denied|just a moment\W*|attention required!?(\s*\|\s*cloudflare)?|403 forbidden|forbidden|"
    r"request rejected|pardon our interruption|are you a robot\??|robot or human\??|bot verification|"
    r"security check|checking your browser\W*|human verification|you have been blocked)\s*$", re.I)
BLOCKED_TEXT = re.compile(
    r"(you don't have permission to access|enable javascript and cookies to continue|verify you are (a )?human|"
    r"checking (if the site connection is secure|your browser)|unusual traffic from your computer|"
    r"access to this page has been denied|request unsuccessful\. incapsula|sorry, you have been blocked)", re.I)


def is_unreadable(article: Article) -> bool:
    """A block page or a script-only shell instead of the page: what was read is not the page at all."""
    if BLOCKED_TITLE.match(article.title or ""):
        return True
    return len(article.text) < 1500 and bool(BLOCKED_TEXT.search(article.text))


def faithful_rewrite(original: str, rewritten: str | None) -> bool:
    """A rewritten claim may respell, tidy and spell out, never add or drop.

    Every term of the original must survive ("srilanka" as "Sri Lanka", "nov" as "November"), and
    every term of the rewrite must come from the original, so no name, place, number or stage
    such as "semi-final" can be added.
    """
    if not rewritten or len(rewritten) > 2 * len(original) + 60:
        return False
    before = claim_terms(original)
    tokens = re.findall(r"[a-z0-9]+", re.sub(r"(?<=\w)-(?=\w)", "", rewritten.lower()))
    pairs = {first + second for first, second in zip(tokens, tokens[1:], strict=False)}
    joined = {token for first, second in zip(tokens, tokens[1:], strict=False) if first + second in before
              for token in (first, second)}
    after = claim_terms(rewritten)

    def extends(new: str, old: str) -> bool:
        return old.isalpha() and len(old) >= 3 and new.startswith(old)

    if not all(term in before or term in joined or any(extends(term, old) for old in before) for term in after):
        return False
    return all(old in after or old in pairs or any(extends(new, old) for new in after) for old in before)


def text_hash(article: Article) -> str:
    return hashlib.sha256(article.text.encode()).hexdigest()


def text_terms(value: str) -> set[str]:
    """Claim terms of a text, plus adjacent words joined, so "Sri Lanka" matches a claim that writes "srilanka"."""
    tokens = re.findall(r"[a-z0-9]+", re.sub(r"(?<=\w)-(?=\w)", "", value.lower()))
    joined = {first + second for first, second in zip(tokens, tokens[1:], strict=False)
              if first.isalpha() and second.isalpha() and len(first + second) >= 6}
    return claim_terms(value) | joined


def assess_relevance(claim: str, article: Article) -> tuple[bool, float, list[str]]:
    """Reject obvious search drift without pretending to judge source credibility.

    A result is retained when a claim anchor appears in its title/domain, or at
    least two anchors occur near the beginning of the retrieved article body.
    The rule is deliberately permissive so uncertain but relevant evidence stays
    available to the relationship classifier.
    """
    anchors = claim_terms(claim)
    if not anchors:
        return True, 1.0, []
    title_host = f"{article.title} {urlsplit(str(article.url)).hostname or ''}"
    title_terms = text_terms(title_host)
    lead_terms = text_terms(article.text[:3000])
    all_matches = sorted(anchors & (title_terms | lead_terms))
    title_matches = anchors & title_terms
    required_lead = min(2, len(anchors))
    relevant = bool(title_matches) or len(anchors & lead_terms) >= required_lead
    score = round(len(all_matches) / len(anchors), 3)
    return relevant, score, all_matches


def source_kind(article: Article, claim: str) -> SourceKind:
    host = (urlsplit(str(article.url)).hostname or "").lower().removeprefix("www.")
    if host == "wikipedia.org" or host.endswith(".wikipedia.org"):
        return SourceKind.reference
    if host.endswith(".gov") or host == "sec.gov" or host.endswith(".sec.gov"):
        return SourceKind.primary
    host_terms = claim_terms(host)
    if host_terms & claim_terms(claim):
        return SourceKind.primary
    if host in REPORTING_DOMAINS or any(host.endswith(f".{domain}") for domain in REPORTING_DOMAINS):
        return SourceKind.reporting
    return SourceKind.reporting if article.author else SourceKind.other


INDEX_PATH = re.compile(
    r"/(author|authors|tag|tags|topic|topics|hub|category|categories|section|search|people|profile|profiles|"
    r"player|players|player-profile|squad|squads|team|teams|stats|statistics|career-stats|fixtures|fixtures-results|"
    r"fixtures-and-results|results-fixtures|schedule|points-table|"
    r"rankings)(/|$)", re.I)


UTILITY_PAGE = re.compile(
    r"(terms|terms-of-use|terms-of-service|terms-and-conditions|termsandconditions?|privacy|privacy-policy|cookies?|"
    r"cookie-policy|about|about-us|contact|contact-us|careers|advertise|subscribe|subscription|newsletters?|login|"
    r"signin|sign-in|register|help|faq|sitemap|feedback|disclaimer|accessibility)(\.\w+)?", re.I)
SECTION_WORDS = frozenset(
    "news latest top world india us uk business economy markets money tech technology science health politics opinion "
    "sport sports cricket football tennis entertainment lifestyle travel auto education city videos video photos live"
    .split())


def is_listing_url(url) -> bool:
    """Pages that are never an account of one event: author, tag, profile, stats or fixture pages, homepages,
    section fronts such as /sports/cricket, site pages such as terms or contact, and image, script or media files."""
    parts = urlsplit(str(url))
    if INDEX_PATH.search(parts.path) or ASSET_PATH.search(parts.path):
        return True
    segments = [segment for segment in parts.path.split("/") if segment]
    if not segments:
        return not parts.query  # a homepage, but not a page addressed by query such as /?p=1234
    if UTILITY_PAGE.fullmatch(segments[-1]):
        return True
    return len(segments) <= 2 and all(segment.lower() in SECTION_WORDS for segment in segments)


HUB_TERMS = re.compile(r"\b(fixtures|schedule|points table|standings|results|live scores?|scorecard|scores|news|"
                       r"squads?|stats|rankings|highlights|matches)\b", re.I)


def is_hub_title(title: str) -> bool:
    """A title that lists a site's sections ("Fixtures, Live Score, Schedule, Points Table & News") is a hub."""
    return len({term.lower() for term in HUB_TERMS.findall(title)}) >= 3


def filed_as_article(article: Article, claim: str) -> bool:
    """An article a site files under a topic or statistics path: its title or address reads as a headline
    naming most of the claim's terms, as databoks' "/statistics/…/the-federal-reserve-cut-its-benchmark-
    interest-rate-…-september-2024" and Britannica's "/topic/Twitter", titled "X (formerly Twitter) … Elon
    Musk", do. A player, team or career-stats page names a name or two, never most of a claim."""
    parts = urlsplit(str(article.url))
    found = INDEX_PATH.search(parts.path)
    rest = parts.path[found.end():].strip("/") if found else ""
    terms = {_stem(term) for term in claim_terms(claim)}
    if not rest or ASSET_PATH.search(parts.path) or len(terms) < 3:
        return False
    named = max(len(terms & {_stem(term) for term in text_terms(value)})
                for value in (article.title, re.sub(r"[-_/.]+", " ", rest)))
    return named >= 3 and named * 5 >= len(terms) * 3


def is_index_page(article: Article, claim: str) -> bool:
    """Listing pages, hubs and section fronts list many stories; they are not an account of the claim."""
    if is_hub_title(article.title):
        return True
    if is_listing_url(article.url):
        return not filed_as_article(article, claim)
    path = urlsplit(str(article.url)).path.rstrip("/")
    segments = [segment for segment in path.split("/") if segment]
    if len(segments) == 1 and not re.search(r"[\d-]", segments[0]) and len(segments[0]) <= 24:
        # Section fronts read like "Politics – Publisher": a short label, a separator, a brand.
        section = re.match(r"^\s*([^|–—-]{1,40}?)\s+[|–—-]\s+\S", article.title)
        return bool(section) and len(section[1].split()) <= 3 and not (
            claim_terms(section[1]) & claim_terms(claim))
    return False


CLAIM_DATE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+((?:19|20)\d{2})\b", re.I)
MONTH_NUMBERS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


DAY_MONTH_DATE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+((?:19|20)\d{2})\b",
    re.I)
MONTH_YEAR = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?,?\s+((?:19|20)\d{2})\b", re.I)
# Wording that puts the claim's date in the future ("will close starting March 2026"): coverage
# published before that date can still report it, so the date is not used to reject sources.
FUTURE_WORDING = re.compile(
    r"\b(will|shall|would|plans?|planned|planning|scheduled|set to|expected to|expects to|upcoming|starting|starts|"
    r"begins|to begin|to start|forecast|projected|aims? to|intends? to)\b", re.I)


@dataclass(frozen=True)
class ClaimPeriod:
    """When the claimed event happened, as the claim itself states it."""
    start: date
    end: date
    label: str


def claim_period(request: InvestigationRequest) -> ClaimPeriod | None:
    """The day, month or year a past-event claim names, or None.

    "India lost to Sri Lanka in Nov 2026" gives November 2026; "on March 18, 2024"
    gives that day; a lone year gives that year. A claim worded about the future
    ("will close starting March 2026") gives None, because earlier coverage can
    report a planned event.
    """
    if FUTURE_WORDING.search(request.claim):
        return None
    if request.approximate_date:
        day = request.approximate_date
        return ClaimPeriod(day - timedelta(days=3), day + timedelta(days=3), f"around {day.day} {day:%B} {day.year}")
    text = f"{request.claim} {request.context}"
    if found := CLAIM_DATE.search(text):
        try:
            day = date(int(found[3]), MONTH_NUMBERS[found[1][:3].lower()], int(found[2]))
            return ClaimPeriod(day, day, f"{day.day} {day:%B} {day.year}")
        except ValueError:
            pass
    if found := DAY_MONTH_DATE.search(text):
        try:
            day = date(int(found[3]), MONTH_NUMBERS[found[2][:3].lower()], int(found[1]))
            return ClaimPeriod(day, day, f"{day.day} {day:%B} {day.year}")
        except ValueError:
            pass
    if found := MONTH_YEAR.search(text):
        year, month = int(found[2]), MONTH_NUMBERS[found[1][:3].lower()]
        return ClaimPeriod(date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1]),
                           f"{calendar.month_name[month]} {year}")
    years = sorted({int(year) for year in re.findall(r"\b((?:19|20)\d{2})\b", text)})
    if len(years) == 1:
        return ClaimPeriod(date(years[0], 1, 1), date(years[0], 12, 31), str(years[0]))
    return None


def outside_period(day: date, period: ClaimPeriod, slack: int = 1) -> bool:
    return day < period.start - timedelta(days=slack) or day > period.end + timedelta(days=slack)


def named_days(text: str) -> list[date]:
    """Full dates a title or address names, such as "media briefing – 5 May 2023" or "...-5-may-2023"."""
    found = [(int(m[3]), m[1], int(m[2])) for m in CLAIM_DATE.finditer(text)]
    found += [(int(m[3]), m[2], int(m[1])) for m in DAY_MONTH_DATE.finditer(text)]
    days = []
    for year, month, day in found:
        try:
            days.append(date(year, MONTH_NUMBERS[month[:3].lower()], day))
        except (KeyError, ValueError):
            continue
    return days


def dated_outside(claim: str, article: Article, period: ClaimPeriod | None) -> tuple[str, str, str] | None:
    """Why a page's dates put it outside the claimed period, as (category, reason, trace note), or None.

    A page published before the period describes an earlier occasion. An undated page whose own
    statement of the claim carries dates, none of them in the period, describes another occasion
    (an earlier match, a past season), unless its title or address dates it inside the period:
    the WHO's "media briefing – 5 May 2023" states the emergency's end in a sentence that also
    names its start, 30 January 2020. Runs and the evaluation both rule on dates here.
    """
    if not period:
        return None
    if article.published_at:
        published = article.published_at
        if published.date() >= period.start - timedelta(days=1):
            return None
        return ("earlier_occasion", f"Published {published.day} {published:%B} {published.year}, before "
                f"{period.label}, so it describes an earlier occasion.", f"Excluded, published before {period.label}")
    address = re.sub(r"[-_/]+", " ", urlsplit(str(article.url)).path)
    if any(not outside_period(day, period, slack=2) for day in named_days(f"{article.title} {address}")):
        return None
    stated = extract_statement(claim, Source(**article.model_dump(), id="candidate", content_hash=""))
    days = [date.fromordinal(int(f.value)) for f in (stated.figures if stated else []) if f.unit == "date"]
    if not days or not all(outside_period(day, period, slack=2) for day in days):
        return None
    first = days[0]
    return ("earlier_occasion" if first < period.start else "different_story",
            f"Its account of the claim is dated {first.day} {first:%B} {first.year}, outside {period.label}.",
            f"Excluded, dated outside {period.label}")


def event_time_hint(request: InvestigationRequest) -> tuple[date | None, bool]:
    """Return (event date if known, whether the event is in the past).

    A past event is one dated more than 30 days ago, or a claim that names only
    an earlier year. Current claims keep news search, which returns fresh dates.
    """
    today = datetime.now(UTC).date()
    near = request.approximate_date
    if near is None and (found := CLAIM_DATE.search(request.claim)):
        try:
            near = date(int(found[3]), MONTH_NUMBERS[found[1][:3].lower()], int(found[2]))
        except ValueError:
            near = None
    if near is not None:
        return near, (today - near).days > 30
    years = [int(y) for y in re.findall(r"\b((?:19|20)\d{2})\b", f"{request.claim} {request.context}")]
    return None, bool(years) and min(years) < today.year


def is_sensitive_claim(claim: str) -> bool:
    return bool(claim_terms(claim) & SENSITIVE_TERMS)


def build_finding(sources: list[Source], edges: list[Edge], discarded_count: int,
                  sensitive: bool) -> Finding:
    verified = [edge for edge in edges if edge.relation != Relation.unclear]
    unresolved = len(edges) - len(verified)
    primary_sources = sum(source.source_kind == SourceKind.primary for source in sources)
    if len(sources) < 2:
        status = FindingStatus.insufficient_evidence
        headline = "Insufficient relevant evidence"
        explanation = (
            f"Only {len(sources)} relevant full-text source{' was' if len(sources) == 1 else 's were'} retained; "
            "at least two are needed to establish source lineage."
        )
    elif sensitive and primary_sources == 0:
        status = FindingStatus.inconclusive
        headline = "Sensitive allegation remains unverified"
        explanation = (
            f"ClaimGraph inspected {len(sources)} relevant web sources and verified {len(verified)} lineage "
            f"relationship{'s' if len(verified) != 1 else ''}, but found no likely primary source for the allegation. "
            "Repeated or independently written reports do not establish that the allegation is true."
        )
    elif not verified:
        status = FindingStatus.inconclusive
        headline = "No verified source lineage found"
        explanation = (
            f"ClaimGraph inspected {len(sources)} relevant sources, but all {unresolved} source comparisons "
            "remained unresolved. This result does not establish the claim."
        )
    elif any(edge.relation == Relation.contradiction for edge in verified):
        status = FindingStatus.conflicting_reporting
        headline = "Conflicting reporting found"
        explanation = (
            f"The investigation verified {len(verified)} relationship{'s' if len(verified) != 1 else ''}, "
            "including at least one contradiction. Review the cited evidence before relying on the claim."
        )
    else:
        status = FindingStatus.lineage_identified
        headline = "Source lineage identified"
        explanation = (
            f"The investigation verified {len(verified)} of {len(edges)} source relationships across "
            f"{len(sources)} relevant sources. Lineage evidence does not by itself prove the claim true."
        )
    if discarded_count:
        explanation += f" {discarded_count} off-topic search result{' was' if discarded_count == 1 else 's were'} excluded."
    if sensitive:
        explanation += " Because this is a sensitive allegation, treat it as unverified without credible primary evidence and human review."
    return Finding(
        status=status,
        headline=headline,
        explanation=explanation,
        verified_relationships=len(verified),
        unresolved_relationships=unresolved,
        primary_sources=primary_sources,
        sensitive_claim=sensitive,
    )


def _counted(count: int, one: str, several: str) -> str:
    return f"{count} source{'' if count == 1 else 's'} {one if count == 1 else several}"


def _answer_from_positions(claim: str, sources: list[Source], positioned: list[Source], edges: list[Edge],
                           sensitive: bool, kind_rank: dict) -> ClaimAnswer:
    """The answer from the model's reading of each source: reports the claim, disputes it, or only mentions it."""
    subject = "allegation" if sensitive else "claim"
    caveat = ("This shows what the sources report, not that the allegation is true; human review is required."
              if sensitive else "This shows what the sources report, not independent confirmation or truth.")
    if not re.search(r"\b(?:19|20)\d{2}\b", claim):
        caveat += " The claim has no year, so confirm that this is the intended event."
    supporting = [s for s in positioned if s.claim_position == "supports"]
    disputing = [s for s in positioned if s.claim_position == "disputes"]
    mentioning = [s for s in positioned if s.claim_position == "neutral"]

    def best(group: list[Source]) -> Source:
        return max(group, key=lambda s: (kind_rank[s.source_kind], s.relevance_score, -sources.index(s)))

    def quoted(source: Source) -> Evidence:
        return Evidence(source_id=source.id, quote=source.claim_quote[:1000])

    also = (f" {_counted(len(mentioning), 'mentions', 'mention')} it without confirming it."
            if mentioning and (supporting or disputing) else "")
    if supporting and disputing:
        return ClaimAnswer(
            status=AnswerStatus.disputed,
            headline=f"Retrieved reporting conflicts on this {subject}",
            explanation=(f"{_counted(len(supporting), 'reports', 'report')} the {subject} and "
                         f"{_counted(len(disputing), 'disputes', 'dispute')} it; read both before relying on it."
                         f"{also} {caveat}"),
            evidence=[quoted(best(supporting)), quoted(best(disputing))],
        )
    if disputing:
        return ClaimAnswer(
            status=AnswerStatus.disputed,
            headline=f"Retrieved reporting disputes the {subject}",
            explanation=(f"{_counted(len(disputing), 'disputes', 'dispute')} the {subject}, and none reports it "
                         f"as stated.{also} {caveat}"),
            evidence=[quoted(best(disputing))],
        )
    if supporting:
        # Only a source that disputes the claim makes the answer disputed. Two reports that contradict each other
        # on a detail are noted but do not: a live-score page's sidebar result for another match ("India A won by
        # 66 runs") once "contradicted" five reports of the semi-final and turned the answer to disputed.
        contradicted = any(edge.relation == Relation.contradiction for edge in edges)
        return ClaimAnswer(
            status=AnswerStatus.reported,
            headline=f"Retrieved reporting states the {subject}",
            explanation=(f"{_counted(len(supporting), 'reports', 'report')} the {subject}; none disputes it."
                         + (" Two sources contradict each other on some detail; the map shows where."
                            if contradicted else "") + f"{also} {caveat}"),
            evidence=[quoted(best(supporting))],
        )
    return ClaimAnswer(
        status=AnswerStatus.inconclusive,
        headline=f"Retrieved reporting mentions the {subject} without confirming it",
        explanation=(f"{_counted(len(mentioning), 'mentions', 'mention')} the {subject}, but none reports it as "
                     f"happening or disputes it. {caveat}"),
        evidence=[quoted(best(mentioning))],
    )


def build_answer(claim: str, sources: list[Source], edges: list[Edge],
                 sensitive: bool) -> ClaimAnswer:
    """Summarize what retained sources directly say without turning repetition into truth.

    When the model read the sources, its verdicts decide: each source about the claim
    reports it as stated, disputes it, or only mentions it, and the answer quotes the
    sentence the model named. Word overlap cannot tell "India beat Australia" from
    "Australia beat India", so it is used only when no such verdict exists. Every
    quotation is an exact substring of a retained article.
    """
    def answer_terms(value: str) -> set[str]:
        return {ANSWER_TERM_ALIASES.get(term, term) for term in claim_terms(value)}

    anchors = answer_terms(claim)
    candidates = []
    kind_rank = {
        SourceKind.primary: 3,
        SourceKind.reporting: 2,
        SourceKind.other: 1,
        SourceKind.reference: 0,
    }
    positioned = [item for item in sources if item.stance_basis == "model" and item.claim_stance == "addresses"
                  and item.claim_position and item.claim_quote and item.claim_quote in item.text]
    if positioned:
        return _answer_from_positions(claim, sources, positioned, edges, sensitive, kind_rank)
    for source_index, source in enumerate(sources):
        for sentence_index, raw_sentence in enumerate(re.split(r"(?<=[.!?])\s+|\n+", source.text)):
            quote = raw_sentence.strip().lstrip("#*>- ").strip()
            if not 25 <= len(quote) <= 1000:
                continue
            matched = anchors & answer_terms(quote)
            coverage = len(matched) / len(anchors) if anchors else 0
            if len(matched) < min(2, len(anchors)) or coverage < 0.75:
                continue
            rank = (
                coverage,
                kind_rank[source.source_kind],
                source.relevance_score,
                -source_index,
                -sentence_index,
            )
            candidates.append((rank, source, quote, len(matched)))

    if not candidates:
        # The claim check quotes the exact sentence in which a source addresses the claim. It stands in when no
        # sentence repeats the claim's own words (a claim may say "srilanka" where reports say "Sri Lanka").
        # Addressing a claim includes disputing it, so the wording says what the source does, not that it agrees.
        checked = [item for item in sources if item.claim_stance == "addresses" and item.stance_basis == "model"
                   and item.claim_quote and item.claim_quote in item.text]
        if checked:
            source = max(checked, key=lambda item: (kind_rank[item.source_kind], item.relevance_score,
                                                     -sources.index(item)))
            disputed = any(edge.relation == Relation.contradiction for edge in edges)
            subject = "allegation" if sensitive else "claim"
            caveat = ("It shows what the source reports, not that the allegation is true; human review is required."
                      if sensitive else "It shows what the source reports, not independent confirmation or truth.")
            return ClaimAnswer(
                status=AnswerStatus.disputed if disputed else AnswerStatus.reported,
                headline=(f"Retrieved reporting conflicts on this {subject}" if disputed
                          else f"Retrieved reporting addresses the {subject}"),
                explanation=(f"The claim check found where {source.title} addresses the {subject}; read the sentence "
                             f"to see whether it reports or disputes it. {caveat}"
                             + (" Other retained evidence includes a verified contradiction." if disputed else "")),
                evidence=[Evidence(source_id=source.id, quote=source.claim_quote[:1000])],
            )
        return ClaimAnswer(
            explanation=(
                "Sources were retained for lineage analysis, but none contained a sufficiently direct, "
                "claim-specific statement to present as an answer. Refine the actor, event, and date."
            )
        )

    _, source, quote, matched_count = max(candidates, key=lambda item: item[0])
    contradictory = any(edge.relation == Relation.contradiction for edge in edges)
    if contradictory:
        return ClaimAnswer(
            status=AnswerStatus.disputed,
            headline="Retrieved reporting conflicts on this claim",
            explanation=(
                f"{source.title} contains a direct claim match, but the retained evidence also includes a "
                "verified contradiction. Review both relationship evidence and source context."
            ),
            evidence=[Evidence(source_id=source.id, quote=quote)],
        )
    if sensitive:
        headline = "Retrieved reporting states the allegation"
        caveat = "This establishes that the allegation was published, not that it is true; human review is required."
    else:
        headline = "Retrieved reporting directly states the claim"
        caveat = "This establishes what the source reports, not independent confirmation or truth."
    if not re.search(r"\b(?:19|20)\d{2}\b", claim):
        caveat += " The claim has no year, so confirm that this is the intended event."
    return ClaimAnswer(
        status=AnswerStatus.reported,
        headline=headline,
        explanation=(
            f"{source.title} contains a direct match to {matched_count} specific claim term"
            f"{'s' if matched_count != 1 else ''}. {caveat}"
        ),
        evidence=[Evidence(source_id=source.id, quote=quote)],
    )


def canonical(url) -> str:
    parts = urlsplit(str(url))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/") or "/", parts.query, ""))


ATTRIBUTION_PHRASE = (r"(?:according\s+to|reported\s+by|reports?\s+from|first\s+reported\s+by|as\s+reported\s+by|"
                      r"citing|cited\s+by|source:|via)")


def publisher_label(host: str) -> str:
    """The registrable name of a host: "halvern" for port.halvern.example, "bbc" for bbc.co.uk."""
    label = re.sub(r"[^a-z0-9]+", " ", registrable_label(host)).strip()
    return "" if label in GENERIC_HOST_LABELS else label


def credits_name(sentence: str, alias: str) -> bool:
    """True when the sentence credits this name ("according to Reuters", "Reuters reported").

    Naming an outlet somewhere in a sentence that credits someone else does not count:
    "The Port of Halvern will close Terminal 3, according to Northline Wire" credits
    Northline Wire, not the Port of Halvern.
    """
    name = re.escape(alias)
    credited = re.search(ATTRIBUTION_PHRASE + r"\s+(?:the\s+|a\s+|an\s+)?(?:[\w'’.&-]+\s+){0,3}?" + name + r"(?!\w)",
                         sentence, re.I)
    said = re.search(r"(?<!\w)" + name + r"(?:'s)?\s+(?:first\s+|previously\s+|exclusively\s+)?"
                     r"(?:reported|reports|said|says|confirmed|announced)\b", sentence, re.I)
    return bool(credited or said)


def conservative_relation(earlier: Source, later: Source, claim: str = "") -> Edge:
    """Establish dependency only from explicit, claim-relevant attribution.

    This fallback runs when semantic classification is unavailable. It accepts
    either the exact earlier URL or a recognizable publisher name, but never a
    hyperlink, shared wording, or publication order on its own.
    """
    url = canonical(earlier.url)
    host = (urlsplit(str(earlier.url)).hostname or "").lower().removeprefix("www.")
    aliases = set(PUBLISHER_ALIASES.get(host, set()))
    domain_label = publisher_label(host)
    if len(domain_label) >= 3:
        aliases.add(domain_label)
    attribution = re.compile(
        r"\b(according to|reported by|reports? from|citing|cited by|as reported|source:)\b",
        re.I,
    )
    anchors = claim_terms(claim)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", later.text)
    wire = next((label for label, domain in WIRE_DOMAINS.items()
                 if host == domain or host.endswith(f".{domain}")), None)
    if wire:
        for match in WIRE_DATELINE.finditer(later.text[:4000]):
            if match[1] == wire:
                line_start = later.text.rfind("\n", 0, match.start()) + 1
                line_end = later.text.find("\n", match.end())
                line = later.text[line_start: line_end if line_end != -1 else None].strip()
                return Edge(source=earlier.id, target=later.id, relation=Relation.dependent,
                            rationale=f"The later article carries a ({wire}) wire dateline, so it is syndicated wire copy.",
                            evidence=[Evidence(source_id=later.id, quote=line[:2000])])
    for sentence in sentences:
        by_url = url in sentence and bool(attribution.search(sentence))
        by_name = not by_url and any(credits_name(sentence, alias) for alias in aliases)
        claim_relevant = not anchors or len(anchors & claim_terms(sentence)) >= min(2, len(anchors))
        if (by_url or by_name) and claim_relevant:
            reference = "URL" if by_url else "publisher name"
            return Edge(source=earlier.id, target=later.id, relation=Relation.dependent,
                        rationale=f"Explicit claim-relevant attribution names the earlier source by {reference}.",
                        evidence=[Evidence(source_id=later.id, quote=sentence[:2000])])
    return Edge(source=earlier.id, target=later.id, relation=Relation.unclear,
                rationale="No verified claim-specific relationship; different outlets and similar text do not establish independence.")


def validate_edge(edge: Edge, earlier: Source, later: Source) -> Edge:
    """Accept a proposed edge only when its IDs, direction and quotations check out.

    A dependency may run from the later-listed source to the earlier one when no
    publication dates fix their order; its evidence must then come from the source
    that relies on the other, as for every dependency.
    """
    sources = {earlier.id: earlier, later.id: later}
    swapped = (edge.source, edge.target) == (later.id, earlier.id)
    if (edge.source, edge.target) != (earlier.id, later.id) and not swapped:
        raise ProviderError("Classifier returned unexpected source IDs")
    invalid = [e for e in edge.evidence
               if e.source_id not in sources or e.quote not in sources[e.source_id].text]
    if edge.relation == Relation.unclear:
        edge.source, edge.target = earlier.id, later.id
        edge.evidence = [e for e in edge.evidence if e not in invalid]
        return edge
    if swapped and (edge.relation != Relation.dependent or (
            earlier.published_at and later.published_at and earlier.published_at < later.published_at)):
        raise ProviderError("Classifier reversed a pair whose order is fixed by publication dates")
    if invalid:
        raise ProviderError("Classifier evidence failed verbatim verification")
    if not edge.evidence:
        raise ProviderError("Non-unclear relationships require verified evidence")
    if edge.relation in (Relation.independent, Relation.update, Relation.contradiction):
        if set(e.source_id for e in edge.evidence) != set(sources):
            raise ProviderError("Comparison requires evidence from both sources")
    if edge.relation == Relation.dependent and not any(e.source_id == edge.target for e in edge.evidence):
        raise ProviderError("Dependency evidence must come from the article that relies on the other")
    return edge


def dependency_components(sources: list[Source], edges: list[Edge]) -> list[list[str]]:
    """Collapse only provenance dependencies, never update/contradiction/unclear edges."""
    parent = {s.id: s.id for s in sources}

    def root(key):
        while parent[key] != key:
            key = parent[key]
        return key

    for edge in edges:
        if edge.relation == Relation.dependent:
            parent[root(edge.target)] = root(edge.source)
    groups = {}
    for source in sources:
        groups.setdefault(root(source.id), []).append(source.id)
    return list(groups.values())


def build_lineages(sources: list[Source], edges: list[Edge],
                   groups: list[list[str]]) -> list[Lineage]:
    """Turn internal dependency components into stable, explainable source families.

    Names come from the earliest observed source title in each component. The
    model does not name lineages, which keeps labels deterministic and prevents
    a fluent but unsupported description from becoming graph data.
    """
    by_id = {source.id: source for source in sources}
    source_order = {source.id: index for index, source in enumerate(sources)}

    def source_key(source: Source):
        return (
            source.published_at is None,
            source.published_at.timestamp() if source.published_at else float("inf"),
            0 if source.source_kind == SourceKind.primary else 1,
            source_order[source.id],
        )

    prepared = []
    for group in groups:
        members = sorted((by_id[source_id] for source_id in group), key=source_key)
        if not members:
            continue
        prepared.append((members[0], members))
    prepared.sort(key=lambda item: source_key(item[0]))

    used_names: dict[str, int] = {}
    lineages: list[Lineage] = []
    for index, (origin, members) in enumerate(prepared, start=1):
        title = re.sub(r"\s+", " ", origin.title).strip(" .:-") or "Untitled source"
        title = title if len(title) <= 66 else f"{title[:63].rstrip()}…"
        base_name = f"{title} lineage"
        duplicate = used_names.get(base_name, 0)
        used_names[base_name] = duplicate + 1
        name = base_name if duplicate == 0 else f"{base_name} · {duplicate + 1}"
        member_ids = [member.id for member in members]
        member_set = set(member_ids)
        incident = [edge for edge in edges
                    if edge.source in member_set or edge.target in member_set]
        verified = sum(edge.relation != Relation.unclear for edge in incident)
        unresolved = sum(edge.relation == Relation.unclear for edge in incident)
        dependencies = sum(
            edge.relation == Relation.dependent
            and edge.source in member_set and edge.target in member_set
            for edge in edges
        )
        if len(members) == 1:
            description = "Standalone source family; no verified attribution dependency joins another retained source."
        else:
            description = (
                f"{len(members)} sources connected by {dependencies} verified attribution "
                f"relationship{'s' if dependencies != 1 else ''}."
            )
        lineages.append(Lineage(
            id=f"lineage-{index}",
            name=name,
            source_ids=member_ids,
            origin_source_id=origin.id,
            description=description,
            verified_relationships=verified,
            unresolved_relationships=unresolved,
        ))
    return lineages


ProgressCallback = Callable[[Event, list[Source], list[Edge]], None]
CancelCheck = Callable[[], bool]
# Off-topic sources the model has read are kept for context, up to this many; they never use source slots.
MAX_OFF_CLAIM = 0
FINISH_SECONDS = 30  # after the time budget, for the claim checks and analysis that finish a report  # off-topic pages are left out (listed with a reason), never kept on the map
# A verbatim passage this long rules out independence on its own.
FAST_TRACK_SHARED_WORDS = 40
audit = logging.getLogger("claimgraph.audit")


def fast_track(earlier: Source, later: Source, claim: str) -> Edge | None:
    """Decide a pair from text evidence alone when a model call could add nothing safe.

    Explicit attribution found by the deterministic check is accepted as a
    dependency, unless the two statements give different figures (a possible
    update the classifier should judge). A long verbatim passage without credit
    rules out independence and leaves dependency unverified, which is "unclear".
    """
    edge = conservative_relation(earlier, later, claim)
    if edge.relation == Relation.dependent:
        if compare_statements(claim, [earlier, later], build_statements(claim, [earlier, later])):
            return None
        edge.rationale = "Decided from text evidence without a model call: " + edge.rationale
        return edge
    found = shared_passage(earlier, later)
    if found and found[0] >= FAST_TRACK_SHARED_WORDS:
        words, quote_earlier, quote_later = found
        return Edge(source=earlier.id, target=later.id, relation=Relation.unclear,
                    rationale=(f"The articles share a {words}-word passage word for word, but neither credits the "
                               "other. Copied text rules out independence, and without attribution the dependency "
                               "cannot be verified."),
                    evidence=[Evidence(source_id=earlier.id, quote=quote_earlier),
                              Evidence(source_id=later.id, quote=quote_later)])
    return None


def investigate(request: InvestigationRequest, provider: Provider | None = None,
                progress_callback: ProgressCallback | None = None,
                cancel_check: CancelCheck | None = None) -> Report:
    start = time.monotonic()
    if provider is not None and hasattr(provider, "deadline"):
        # Every provider call ends by the budget plus a short allowance to finish the report: one slow
        # gateway must not hold a run for many minutes (a live check once took 890 s against 150).
        provider.deadline = start + request.max_seconds + FINISH_SECONDS
    report_id = str(uuid4())
    sources: list[Source] = []
    edges: list[Edge] = []
    trace: list[Event] = []
    warnings: list[str] = []
    discarded_sources: list[DiscardedSource] = []
    visited = set()
    compared = set()
    searches = 0
    extractions = 0
    steps = 0
    provider_failures = 0
    off_claim_kept = 0
    earlier_search_done = False
    searched_domains: set[str] = set()
    searched_queries: set[tuple] = set()
    read_texts: set[str] = set()  # hashes of page texts already inspected, kept or left out
    fallback_actions: list[AgentAction] = []  # actions the conservative policy chose, not the planner
    stance_checked: dict[str, tuple] = {}
    pending = list(request.articles)
    stop = "evidence_exhausted"
    initial_query = " ".join(filter(None, [request.claim, request.context,
                                            str(request.approximate_date) if request.approximate_date else ""]))[:400]

    def on_claim(source: Source) -> bool:
        return source.claim_stance not in ("related", "unrelated")

    def on_claim_count() -> int:
        return sum(on_claim(source) for source in sources)

    def cancelled() -> bool:
        return bool(cancel_check and cancel_check())

    def event(action, detail, state="", next_state=""):
        """Append a safe, bounded decision event without provider secrets or bodies."""
        trace.append(Event(
            action=action,
            detail=detail,
            sequence=len(trace) + 1,
            state=state.value if isinstance(state, WorkflowState) else state,
            next_state=next_state.value if isinstance(next_state, WorkflowState) else next_state,
            remaining_budgets={
                "sources": max(0, request.max_sources - on_claim_count()),
                "searches": max(0, request.max_searches - searches),
                "extractions": max(0, request.max_extractions - extractions),
                "steps": max(0, request.max_steps - steps),
                "seconds": max(0, int(request.max_seconds - (time.monotonic() - start))),
            },
        ))
        last = trace[-1]
        audit.info("Trace event", extra={"fields": {"report": report_id, "seq": last.sequence, "action": last.action,
                                                    "state": last.state, "next": last.next_state,
                                                    "detail": last.detail[:300]}})
        if progress_callback:
            progress_callback(last, list(sources), list(edges))

    time_hint = event_time_hint(request)
    period = claim_period(request)
    today = datetime.now(UTC).date()
    # Model steps read the claim as one clear sentence; dates, relevance and statements keep the wording typed.
    model_claim = request.claim
    if request.mode == "live" and provider is not None and hasattr(provider, "normalize_claim"):
        try:
            rewritten = provider.normalize_claim(request.claim)
        except Exception:  # the claim as typed still works
            rewritten = None
        if rewritten and rewritten != request.claim and faithful_rewrite(request.claim, rewritten):
            model_claim = rewritten
            event("normalize_claim", f"Model steps read the claim as: “{rewritten}”",
                  WorkflowState.INITIALIZE, WorkflowState.INITIALIZE)
    try:
        search_parameters = inspect.signature(provider.search).parameters if provider else {}
    except (TypeError, ValueError):
        search_parameters = {}

    def leave_out(article: Article, category: str, reason: str, detail: str):
        discarded_sources.append(DiscardedSource(url=article.url, title=article.title, reason=reason, category=category,
                                                 published_at=article.published_at, text=article.text[:50000] or None))
        event("discard_irrelevant", f"{detail}: {article.title[:150]}", WorkflowState.INSPECT, WorkflowState.BUDGET_CHECK)
    reads_claims = request.mode == "live" and provider is not None and hasattr(provider, "claim_stance")

    def with_page_dates(articles: list[Article]) -> list[Article]:
        """Replace missing or search-index dates with the page's declared publish date."""
        if not articles or not hasattr(provider, "publication_dates"):
            return articles
        wanted = [str(a.url) for a in articles if a.date_basis not in ("supplied", "metadata")
                  and canonical(a.url) not in visited]
        try:
            found = provider.publication_dates(wanted) if wanted else {}
        except Exception:  # date lookup is best-effort and must never stop an investigation
            found = {}
        if found:
            event("observe", f"Read publish dates from page metadata for {len(found)} of {len(wanted)} result(s).",
                  WorkflowState.SEARCH, WorkflowState.INSPECT)
        return [a.model_copy(update={"published_at": found[str(a.url)], "date_basis": "metadata"})
                if str(a.url) in found else a for a in articles]

    def search_round(phrasings: list[str], limit: int, options: dict) -> list[Article]:
        """Search several phrasings at once; results alternate so each phrasing's best come first."""
        def run(phrasing: str):
            try:
                return provider.search(phrasing, limit, **options), None
            except ProviderError as error:
                return [], error

        with ThreadPoolExecutor(max_workers=len(phrasings)) as pool:
            outcomes = list(pool.map(run, phrasings))
        failures = [error for _, error in outcomes if error]
        if len(failures) == len(outcomes):
            raise failures[0]
        warnings.extend(str(error) for error in failures)
        batches = [found for found, _ in outcomes]
        merged, seen = [], set()
        for rank in range(max(len(batch) for batch in batches)):
            for batch in batches:
                if rank < len(batch) and canonical(batch[rank].url) not in seen:
                    seen.add(canonical(batch[rank].url))
                    merged.append(batch[rank])
        return merged

    def read_claims(articles: list[Article]):
        """Check new candidates against the claim in parallel, before any of them takes a source slot."""
        if not reads_claims or not getattr(provider, "classification_available", True):
            return
        fresh: list[Article] = []
        seen_here: set[str] = set()
        for candidate in articles:  # a page with the same text as one already read is checked once
            digest = text_hash(candidate)
            if digest not in read_texts and digest not in seen_here:
                seen_here.add(digest)
                fresh.append(candidate)
        todo = [a for a in fresh if canonical(a.url) not in visited and canonical(a.url) not in stance_checked
                and not is_unreadable(a)
                and assess_relevance(request.claim, a)[0] and not is_index_page(a, request.claim)
                and not (period and a.published_at and a.published_at.date() < period.start - timedelta(days=1))]
        if not todo:
            return
        def check(article: Article):
            try:
                return canonical(article.url), check_claim(provider, model_claim, article,
                                                           period.label if period else None)
            except Exception:  # one failed check must not stop the investigation
                return canonical(article.url), None

        with ThreadPoolExecutor(max_workers=min(4, len(todo))) as pool:
            for key, result in pool.map(check, todo):
                if result:
                    stance_checked[key] = result

    def allowed_urls():
        seeded = {canonical(url) for url in request.seed_urls}
        candidates = [str(url) for url in request.seed_urls]
        candidates.extend(str(link) for source in sources if on_claim(source) for link in source.links)
        # Listing, profile and stats pages are never followed: they cannot report one event. A link that
        # points at a private address is never offered either, so a page cannot plant one for the planner.
        unique = list(dict.fromkeys(url for url in candidates
                                    if canonical(url) not in visited and not is_listing_url(url)
                                    and seed_url_problem(url) is None))

        def evidence_priority(url: str):
            parts = urlsplit(url)
            host = (parts.hostname or "").lower().removeprefix("www.")
            host_matches_claim = bool(claim_terms(host) & claim_terms(request.claim))
            likely_evidence_path = bool(re.search(
                r"\b(news|newsroom|press|release|releases|investor|document|statement|filing)\b",
                f"{host} {parts.path}", re.I,
            ))
            low_value = host in LOW_VALUE_LINK_HOSTS or any(
                host.endswith(f".{domain}") for domain in LOW_VALUE_LINK_HOSTS
            )
            return (
                0 if canonical(url) in seeded else 1,
                0 if host_matches_claim else 1,
                0 if likely_evidence_path else 1,
                1 if low_value else 0,
                candidates.index(url),
            )

        return sorted(unique, key=evidence_priority)[:20]

    def earliest_known() -> date | None:
        dated = [source.published_at for source in sources if on_claim(source) and source.published_at]
        return min(dated).date() if dated else None

    def credited_outlets() -> list[tuple[str, str]]:
        """Outlets that sources about the claim credit or link but that were not retrieved: (name, site)."""
        relevant = [source for source in sources if on_claim(source)]
        if not relevant:
            return []
        upstreams = detect_connections(request.claim, relevant)[1]
        return [(upstream.name, upstream.domain) for upstream in upstreams if upstream.kind == "outlet" and upstream.domain]

    def gaps() -> list[str]:
        """What evidence is still missing, in plain words, for the planner."""
        relevant = [source for source in sources if on_claim(source)]
        notes = []
        if not relevant:
            notes.append("No retrieved source addresses the claim yet.")
            near = [item for item in discarded_sources if item.category == "different_story"]
            if near:
                titles = "; ".join(f'"{item.title[:100]}"' for item in near[-3:])
                notes.append(f"{len(near)} result(s) covered the topic but not the claim, such as {titles}. If they "
                             "preview or mention the claimed event, search for reports of its outcome, naming the "
                             "event exactly as they do.")
        elif not any(source.source_kind == SourceKind.primary for source in relevant):
            notes.append("No primary source (official site, filing or statement) has been retrieved.")
        undated = [source.id for source in relevant if not source.published_at]
        if undated:
            notes.append(f"{len(undated)} source(s) state no publication date: {', '.join(undated)}.")
        if len(sources) > len(relevant):
            notes.append(f"{len(sources) - len(relevant)} retrieved source(s) do not address the claim; change the query.")
        if relevant:
            names = [upstream.name + (f" ({upstream.domain})" if upstream.kind == "outlet" and upstream.domain else "")
                     for upstream in detect_connections(request.claim, relevant)[1]][:3]
            if names:
                notes.append("Credited or linked but not retrieved: " + "; ".join(names)
                             + ". An outlet's own coverage can be searched with domains set to its site.")
        if period:
            notes.append(f"The claim concerns {period.label}; results published before it describe an earlier "
                         "occasion and are left out, so search for coverage of that period.")
        known = earliest_known()
        if known and not earlier_search_done:
            notes.append(f"Earliest dated source so far: {known.isoformat()}. Earlier coverage may exist; "
                         "search with before set to that date.")
        if searched_domains:
            notes.append("Sites already searched: " + ", ".join(sorted(searched_domains)) + "; search them again only "
                         "with a different query.")
        return notes

    def fallback_action(reason):
        action = conservative_action(reason)
        fallback_actions.append(action)
        return action

    def conservative_action(reason):
        urls = allowed_urls()
        if urls and extractions < request.max_extractions and hasattr(provider, "extract"):
            return AgentAction(action="extract", urls=urls[:5], reason=reason)
        if searches < request.max_searches:
            if "domains" in search_parameters:
                for name, domain in credited_outlets():
                    if domain not in searched_domains:
                        return AgentAction(action="search", query=request.claim[:400], domains=[domain],
                                           reason=f"{reason} Look for the coverage {name} is credited with."[:500])
            known = earliest_known()
            if known and not earlier_search_done and "before" in search_parameters and on_claim_count() >= 2:
                return AgentAction(action="search", query=request.claim[:400], before=known,
                                   reason=f"{reason} Look for coverage older than the earliest source found."[:500])
            query = initial_query or request.claim
            if urls:
                query = f"{request.claim} {urls[0]}"[:400]
            elif sources and any(edge.relation == Relation.unclear for edge in edges):
                query = f"{request.claim} primary evidence original source {sources[-1].title}"[:400]
            return AgentAction(action="search", query=query, reason=reason)
        return AgentAction(action="stop", reason="No safe retrieval action remains within the configured budgets.")

    def plan_action():
        links = {f"L{index}": url for index, url in enumerate(allowed_urls(), start=1)}
        state = {
            "sources": [{"id": source.id, "title": source.title, "url": str(source.url),
                         "published_at": source.published_at.isoformat() if source.published_at else None,
                         "claim_stance": source.claim_stance}
                        for source in sources],
            "relationships": [{"source": edge.source, "target": edge.target,
                               "relation": edge.relation.value, "rationale": edge.rationale[:300]}
                              for edge in edges],
            "allowed_links": [{"id": key, "url": url} for key, url in links.items()],
            "gaps": gaps(),
            "remaining_budgets": {
                "sources": request.max_sources - on_claim_count(),
                "searches": request.max_searches - searches,
                "extractions": request.max_extractions - extractions,
                "steps": request.max_steps - steps,
            },
            "recent_trace": [item.model_dump(mode="json") for item in trace[-6:]],
            "left_out": [{"title": item.title[:160], "why": item.category or "off_topic"}
                         for item in discarded_sources[-8:]],
            "today": today.isoformat(),
            "claim_period": period.label if period else None,
            "context": request.context,
            "approximate_date": str(request.approximate_date) if request.approximate_date else None,
        }
        if not hasattr(provider, "plan"):
            return fallback_action("Provider has no planner; used the conservative retrieval policy.")
        try:
            action = provider.plan(model_claim, state)
        except ProviderError as error:
            warnings.append(str(error))
            event("recover", "Planner failed; used the conservative retrieval policy.",
                  WorkflowState.PLAN, WorkflowState.RECOVER)
            return fallback_action("Planner failed; continue with the safest useful retrieval action.")

        if action.action == "extract":
            permitted = {canonical(url): url for url in links.values()}
            selected = [links[key.strip().upper()] for key in action.link_ids if key.strip().upper() in links]
            selected += [permitted[canonical(url)] for url in action.urls if canonical(url) in permitted]
            selected = list(dict.fromkeys(selected))
            if not selected:
                warnings.append("Planner proposed unobserved extraction URLs; action was rejected.")
                event("recover", "Rejected planner URLs outside supplied or discovered evidence.",
                      WorkflowState.PLAN, WorkflowState.RECOVER)
                return fallback_action("Planner extraction targets were not permitted.")
            action.urls = selected[:5]
        return action

    event("plan", "Inspect supplied evidence, then let the bounded planner choose search, extraction, or stop actions.",
          WorkflowState.INITIALIZE,
          WorkflowState.PLAN if request.mode == "live" and not pending else WorkflowState.INSPECT)
    if request.mode == "live" and provider is None:
        raise ProviderError("Live provider is required")
    read_claims(pending)

    while True:
        if cancelled():
            stop = "cancelled"
            event("recover", "Cancelled by the user; finalizing the evidence gathered so far.",
                  WorkflowState.BUDGET_CHECK, WorkflowState.FINALIZE)
            break
        if time.monotonic() - start >= request.max_seconds:
            stop = "time_budget"
            break
        if on_claim_count() >= request.max_sources:
            stop = "source_budget"
            break

        if not pending:
            if request.mode == "offline":
                break
            if steps >= request.max_steps:
                stop = "step_budget"
                break

            action = plan_action()
            steps += 1
            planned_state = {
                "search": WorkflowState.SEARCH,
                "extract": WorkflowState.EXTRACT,
                "stop": WorkflowState.FINALIZE,
            }[action.action]
            event("plan_action", f"Step {steps}: {action.action} — {action.reason}",
                  WorkflowState.PLAN, planned_state)

            if action.action == "stop":
                if on_claim_count() < 2 and searches < request.max_searches:
                    event("recover", "Planner attempted to stop before two sources; required one bounded search.",
                          WorkflowState.PLAN, WorkflowState.RECOVER)
                    action = fallback_action("Collect enough evidence for at least one source comparison.")
                else:
                    stop = "provider_error" if not sources and provider_failures else "agent_stop"
                    break

            if action.action == "search":
                if searches >= request.max_searches:
                    action = fallback_action("Search budget is exhausted.")
                    if action.action == "stop":
                        stop = "search_budget"
                        break
                if action.action == "search":
                    before = action.before if action.before and "before" in search_parameters else None
                    domains = action.domains if action.domains and "domains" in search_parameters else []
                    if not searches and not sources:
                        domains = []  # nothing is known yet about who covered it, so the first round searches every site
                    signature = (" ".join(action.query.lower().split()), tuple(sorted(domains)), before)
                    if signature in searched_queries and not any(action is item for item in fallback_actions):
                        event("recover", "The planner repeated an earlier search, so it was not run again.",
                              WorkflowState.PLAN, WorkflowState.RECOVER)
                        continue
                    searches += 1
                    # Other phrasings run in the same round, as long as two searches stay for follow-ups.
                    extra = action.queries[:max(0, min(2, request.max_searches - searches - 2))]
                    phrasings = [action.query, *extra]
                    for offset, phrasing in enumerate(phrasings):
                        searches += 1 if offset else 0
                        event("search", f"Search {searches}: {phrasing}"
                              + (f" — published before {before.isoformat()}" if before else "")
                              + (f" — on {', '.join(domains)}" if domains else "")
                              + (" — same round" if offset else ""),
                              WorkflowState.PLAN, WorkflowState.SEARCH)
                    try:
                        remaining_sources = request.max_sources - on_claim_count()
                        follow_up_available = (
                            extractions < request.max_extractions or searches < request.max_searches
                        )
                        reserve = 1 if follow_up_available and remaining_sources > 1 else 0
                        # Up to five results (the claim check leaves many out), never more than the free slots
                        # minus one kept for a follow-up such as a primary page an article links to.
                        search_limit = max(1, min(5, remaining_sources - reserve))
                        options: dict = {}
                        if domains:
                            options["domains"] = domains
                            searched_domains.update(domains)
                        if before:
                            earlier_search_done = True
                            options["before"] = before
                            if period and "since" in search_parameters:
                                options["since"] = period.start - timedelta(days=2)
                        else:
                            if time_hint[1] and "past_event" in search_parameters:
                                options.update(published_near=time_hint[0], past_event=True)
                            if period and not time_hint[0] and "since" in search_parameters:
                                # A month or year without a day: search from the start of that period.
                                options.update(since=period.start - timedelta(days=2),
                                               until=min(period.end + timedelta(days=90), today))
                        pending = (provider.search(action.query, search_limit, **options) if len(phrasings) == 1
                                   else search_round(phrasings, search_limit, options))
                        searched_queries.add(signature)  # only a search that ran; a failed one may be retried
                        pending = with_page_dates(pending)
                        read_claims(pending)
                    except ProviderError as error:
                        provider_failures += 1
                        warnings.append(str(error))
                        event("recover", "Search failed; returned control to the planner.",
                              WorkflowState.SEARCH, WorkflowState.RECOVER)
                        if searches >= request.max_searches and extractions >= request.max_extractions:
                            stop = "provider_error"
                            break
                        continue
                    if not pending:
                        event("observe", "Search returned no accessible full text; snippets were excluded.",
                              WorkflowState.SEARCH, WorkflowState.RECOVER)
                    continue

            if action.action == "extract":
                if extractions >= request.max_extractions or not hasattr(provider, "extract"):
                    event("recover", "Extraction was unavailable or its budget was exhausted.",
                          WorkflowState.PLAN, WorkflowState.RECOVER)
                    continue
                extractions += 1
                urls = [str(url) for url in action.urls]
                event("extract", f"Extraction {extractions}: {len(urls)} supplied or discovered URL(s).",
                      WorkflowState.PLAN, WorkflowState.EXTRACT)
                try:
                    pending = provider.extract(urls, model_claim)
                    pending = with_page_dates(pending)
                    read_claims(pending)
                except ProviderError as error:
                    provider_failures += 1
                    warnings.append(str(error))
                    event("recover", "Extraction failed; returned control to the planner.",
                          WorkflowState.EXTRACT, WorkflowState.RECOVER)
                    continue
                if not pending:
                    event("observe", "No accessible full text was extracted from the selected URLs.",
                          WorkflowState.EXTRACT, WorkflowState.RECOVER)
                continue

        article = pending.pop(0)
        url = canonical(article.url)
        if url in visited:
            event("deduplicate", url, WorkflowState.INSPECT, WorkflowState.BUDGET_CHECK)
            continue
        visited.add(url)
        digest = text_hash(article)
        if digest in read_texts:
            twin = next((source.id for source in sources if source.content_hash == digest), "a page already read")
            event("deduplicate", f"{url}: same text as {twin}", WorkflowState.INSPECT, WorkflowState.BUDGET_CHECK)
            continue
        read_texts.add(digest)
        if is_unreadable(article):
            leave_out(article, "unreadable",
                      "The page could not be read: the site blocked automated access or needs a browser.",
                      "Excluded unreadable page")
            continue
        relevant, relevance_score, matched_terms = assess_relevance(request.claim, article)
        if request.mode == "live" and relevant and is_index_page(article, request.claim):
            leave_out(article, "not_an_article",
                      "A listing, section, profile or stats page rather than an article about the claim.",
                      "Excluded listing page")
            continue
        # Date precedence: supplied > page metadata > URL > search provider > labelled byline.
        if article.date_basis not in ("supplied", "metadata"):
            inferred, basis = infer_published_at(article.url, article.text)
            if inferred and (basis == "url" or not article.published_at):
                article = article.model_copy(update={"published_at": inferred, "date_basis": basis})
        if request.mode == "live" and not relevant:
            leave_out(article, "off_topic",
                      "The title, domain, and article lead did not contain enough claim-specific terms.",
                      "Excluded off-topic result")
            continue
        if ruled := dated_outside(request.claim, article, period):
            leave_out(article, *ruled)
            continue
        stance = quote = position = None
        if url in stance_checked:
            stance, quote, position = stance_parts(stance_checked[url])
            stance, quote = settle_stance(stance, quote, article.text)
            position = position if stance == "addresses" else None
            if stance != "addresses":
                if off_claim_kept >= MAX_OFF_CLAIM:
                    leave_out(article, "different_story" if stance == "related" else "off_topic",
                              ("Read by the model: it covers the topic but not this claim." if stance == "related"
                               else "Read by the model: it does not address the claim."),
                              "Excluded after reading")
                    continue
                off_claim_kept += 1
        source = Source(**article.model_dump(), id=f"s{len(sources)+1}",
                        content_hash=digest,
                        source_kind=source_kind(article, request.claim),
                        relevance_score=relevance_score,
                        matched_claim_terms=matched_terms,
                        claim_stance=stance, claim_quote=quote, claim_position=position,
                        stance_basis="model" if stance else None)
        sources.append(source)
        event("inspect", f"{source.id}: {url}", WorkflowState.INSPECT,
              WorkflowState.COMPARE if on_claim(source) else WorkflowState.BUDGET_CHECK)
        if stance:
            verdict = {"addresses": "addresses the claim", "related": "covers the topic but not this claim",
                       "unrelated": "does not address the claim"}[stance]
            if stance == "addresses" and position:
                verdict += {"supports": " and reports it", "disputes": " and disputes it",
                            "neutral": " but only mentions it"}[position]
            event("check_claim", f"{source.id} {verdict} (read by the model)"
                  + ("." if on_claim(source) else "; kept for context, not compared and not counted."),
                  WorkflowState.INSPECT, WorkflowState.COMPARE if on_claim(source) else WorkflowState.BUDGET_CHECK)
        if not on_claim(source):
            continue

        previous_sources = [other for other in sources[:-1] if on_claim(other)]
        if len(previous_sources) > MAX_COMPARISONS_PER_SOURCE:
            source_links = {canonical(link) for link in source.links}

            def comparison_priority(other: Source, source: Source = source, source_links: set = source_links):
                directly_linked = canonical(other.url) in source_links or canonical(source.url) in {
                    canonical(link) for link in other.links
                }
                published_order = other.published_at.timestamp() if other.published_at else float("inf")
                return (
                    0 if directly_linked else 1,
                    0 if other.source_kind == SourceKind.primary else 1,
                    published_order,
                    other.id,
                )

            comparison_sources = sorted(previous_sources, key=comparison_priority)[:MAX_COMPARISONS_PER_SOURCE]
            event("limit_pairs",
                  f"Compared {source.id} with {len(comparison_sources)} high-value candidates; "
                  f"skipped {len(previous_sources) - len(comparison_sources)} low-priority pair(s).",
                  WorkflowState.COMPARE, WorkflowState.COMPARE)
        else:
            comparison_sources = previous_sources

        for other in comparison_sources:
            if cancelled():
                stop = "cancelled"
                break
            if time.monotonic() - start >= request.max_seconds:
                stop = "time_budget"
                break
            a, b = other, source
            if a.published_at and b.published_at and a.published_at > b.published_at:
                a, b = b, a
            pair = (a.id, b.id)
            if pair in compared:
                continue
            compared.add(pair)
            event("compare", f"Classify relationship {a.id} → {b.id}.",
                  WorkflowState.COMPARE, WorkflowState.VALIDATE_EDGE)
            if request.mode == "live":
                quick = fast_track(a, b, request.claim)
                if quick is not None:
                    edges.append(quick)
                    event("fast_track_edge",
                          f"Decided {a.id} → {b.id} as {quick.relation.value} from text evidence without a model call.",
                          WorkflowState.COMPARE, WorkflowState.UPDATE_GRAPH)
                    continue
            if request.mode == "live" and not getattr(provider, "classification_available", True):
                fallback_edge = conservative_relation(a, b, request.claim)
                fallback_edge.rationale = (
                    "BullsAI classification was unavailable after an earlier provider failure; "
                    + ("explicit attribution still established this dependency."
                       if fallback_edge.relation == Relation.dependent
                       else "no explicit attribution safely established a relationship.")
                )
                edges.append(fallback_edge)
                event("fallback_edge",
                      f"Recorded {a.id} → {b.id} as {fallback_edge.relation.value} without another provider call.",
                      WorkflowState.VALIDATE_EDGE, WorkflowState.UPDATE_GRAPH)
                continue
            try:
                edge = (provider.classify(model_claim, a, b) if request.mode == "live"
                        else conservative_relation(a, b, request.claim))
                edge = validate_edge(edge, a, b)
                edges.append(edge)
                event("validate_edge", f"Accepted {edge.source} → {edge.target} as {edge.relation.value}.",
                      WorkflowState.VALIDATE_EDGE, WorkflowState.UPDATE_GRAPH)
            except ProviderError as error:
                repaired = None
                repair_attempted = False
                if (request.mode == "live" and error.repairable and hasattr(provider, "repair")
                        and time.monotonic() - start < request.max_seconds):
                    repair_attempted = True
                    event("repair_edge", f"Requested one evidence repair for {a.id} → {b.id}.",
                          WorkflowState.VALIDATE_EDGE, WorkflowState.REPAIR_EDGE)
                    try:
                        repaired = validate_edge(provider.repair(model_claim, a, b, str(error)), a, b)
                    except ProviderError as repair_error:
                        warnings.append(str(repair_error))
                if repaired is not None:
                    edges.append(repaired)
                    event("validate_edge", f"Accepted repaired {repaired.source} → {repaired.target} as {repaired.relation.value}.",
                          WorkflowState.REPAIR_EDGE, WorkflowState.UPDATE_GRAPH)
                else:
                    warnings.append(str(error))
                    if not error.repairable:
                        fallback_edge = conservative_relation(a, b, request.claim)
                        if fallback_edge.relation == Relation.dependent:
                            fallback_edge.rationale = (
                                "The semantic classifier was unavailable, but a deterministic check found: "
                                + fallback_edge.rationale
                            )
                            warnings.append(
                                "A dependency was retained by the explicit-attribution fallback while BullsAI was unavailable."
                            )
                        else:
                            fallback_edge.rationale = (
                                "The semantic classifier was unavailable and no explicit attribution safely established "
                                "a relationship; this comparison remains unresolved."
                            )
                    else:
                        fallback_edge = Edge(
                            source=a.id,
                            target=b.id,
                            relation=Relation.unclear,
                            rationale="Classifier output failed bounded evidence validation; this comparison remains unresolved.",
                        )
                    edges.append(fallback_edge)
                    event("recover", "Rejected invalid classification after bounded validation; preserved uncertainty.",
                          WorkflowState.REPAIR_EDGE if repair_attempted else WorkflowState.VALIDATE_EDGE,
                          WorkflowState.RECOVER)

        discovered = [str(link) for link in source.links if canonical(link) not in visited]
        if discovered:
            event("observe", f"Found {len(discovered)} unvisited citation URL(s) for planner consideration.",
                  WorkflowState.UPDATE_GRAPH, WorkflowState.BUDGET_CHECK)
        if len(sources) >= 2 and edges and all(edge.relation == Relation.dependent for edge in edges):
            if not pending and not allowed_urls():
                stop = "lineage_resolved_within_observed_sources"
                break

    groups = dependency_components(sources, edges)
    membership = {sid: index for index, group in enumerate(groups) for sid in group}
    for edge in edges:
        if edge.relation == Relation.independent and membership[edge.source] == membership[edge.target]:
            edge.relation = Relation.unclear
            edge.rationale = "Claimed independence conflicts with an observed dependency path; human review required."
            warnings.append("A claimed independent relation conflicted with dependency grouping and was downgraded.")
    known = [source for source in sources if source.published_at]
    unresolved = sorted({sid for edge in edges if edge.relation == Relation.unclear
                         for sid in (edge.source, edge.target)})
    if len(sources) < 2:
        unresolved = [source.id for source in sources]
    if len(known) < len(sources):
        warnings.append("Missing publication timestamps limit earliest-source ordering.")
    if discarded_sources:
        warnings.append(f"Left out {len(discarded_sources)} search result(s) that did not report the claim "
                        "before relationship analysis.")
    warnings.append("Earliest available means earliest dated source in this retrieval scope, not the original source globally.")
    sensitive = is_sensitive_claim(request.claim)
    if sensitive:
        warnings.append("Sensitive allegation: absence of verified lineage is not confirmation; require credible primary evidence and human review.")
    if request.mode == "offline":
        warnings.append("Offline baseline detects explicit URL attribution only; semantic independence, updates and contradictions require live classification or human review.")
    if stop == "cancelled":
        warnings.append("The investigation was cancelled before its budgets were used; the evidence is partial.")
    finding = build_finding(sources, edges, len(discarded_sources), sensitive)
    lineages = build_lineages(sources, edges, groups)
    if request.mode == "live" and sources:
        counts = assess_stances(model_claim, sources, provider, skip_assessed=True,
                                period=period.label if period else None)
        event("check_claim",
              f"{counts['addresses']} of {len(sources)} source(s) address the claim itself; "
              f"{counts['related']} only share its topic; {counts['unrelated']} are unrelated.",
              WorkflowState.FINALIZE, WorkflowState.FINALIZE)
        if counts["addresses"] == 0:
            warnings.append("No retrieved source addresses the claim itself; related coverage is shown for context only.")
        on_claim_sources = [source for source in sources if on_claim(source)]
        if stop != "cancelled":
            checked, changed = verify_positions(model_claim, on_claim_sources, provider,
                                                period.label if period else None)
            if checked:
                event("check_claim", f"Read {len(checked)} quoted sentence{'s' if len(checked) != 1 else ''} again "
                      f"on {'their' if len(checked) != 1 else 'its'} own; {len(changed)} reading"
                      f"{'s' if len(changed) != 1 else ''} changed.",
                      WorkflowState.FINALIZE, WorkflowState.FINALIZE)
    answer = build_answer(request.claim, sources, edges, sensitive)
    if stop == "provider_error" and not any(on_claim(source) for source in sources):
        # Nothing was found because a provider failed, not because nothing reports the claim: say so.
        failure = next((warning for warning in warnings if warning.startswith(("Tavily", "BullsAI"))),
                       "A search or model provider failed.")
        answer = ClaimAnswer(status=AnswerStatus.inconclusive,
                             headline="No answer: a provider failed before any source was read",
                             explanation=f"{failure} This is not evidence that nothing reports the claim. "
                                         "Run it again when the provider is available.")
    undated = [source for source in sources if on_claim(source) and not source.published_at]
    if request.mode == "live" and undated and hasattr(provider, "archive_dates") and stop != "cancelled":
        try:
            captured = provider.archive_dates([str(source.url) for source in undated])
        except Exception:  # archive lookups are best-effort
            captured = {}
        for source in undated:
            if str(source.url) in captured:
                source.archived_by = captured[str(source.url)]
        if captured:
            event("observe", f"Found first Internet Archive captures for {len(captured)} of {len(undated)} undated "
                  "source(s); a capture shows only that the page existed by then.",
                  WorkflowState.FINALIZE, WorkflowState.FINALIZE)
    # Earliest is judged after the claim check so an off-topic article is never the origin.
    earliest = earliest_on_claim(sources)
    analysis = analyze(request.claim, sources, edges, warnings, discarded_sources, period.label if period else None)
    brief = analysis.brief
    event("stop", stop, WorkflowState.FINALIZE, WorkflowState.STORE)
    usage = {key: int(value) for key, value in (getattr(provider, "usage", None) or {}).items()
             if isinstance(value, int)}
    return Report(id=report_id, claim=request.claim, mode=request.mode, sources=sources, edges=edges,
                  checked_claim=model_claim if model_claim != request.claim else None,
                  evidence_chains=groups, lineages=lineages, earliest_available=earliest,
                  unresolved_sources=unresolved,
                  warnings=list(dict.fromkeys(warnings)), trace=trace, stop_reason=stop,
                  summary=(f"{brief.headline}. {brief.lede} {answer.headline}. {answer.explanation} "
                           f"{finding.headline}. {finding.explanation}"),
                  answer=answer, finding=finding,
                  discarded_sources=discarded_sources,
                  connections=analysis.connections, upstreams=analysis.upstreams, trails=analysis.trails,
                  brief=brief, statements=analysis.statements, differences=analysis.differences,
                  analysis_version=ANALYSIS_VERSION, usage=usage)
