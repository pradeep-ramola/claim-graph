import hashlib
import inspect
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .models import (
    AgentAction, AnswerStatus, Article, ClaimAnswer, DiscardedSource, Edge, Event, Evidence,
    Finding, FindingStatus, InvestigationRequest, Lineage, Relation, Report, Source, SourceKind,
)
from .providers import Provider, ProviderError
from .signals import (
    ANALYSIS_VERSION, WIRE_DATELINE, WIRE_DOMAINS, analyze, assess_stances, earliest_on_claim,
    infer_published_at,
)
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
    title_terms = claim_terms(title_host)
    lead_terms = claim_terms(article.text[:3000])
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


INDEX_PATH = re.compile(r"/(author|authors|tag|tags|topic|topics|hub|category|categories|section|search|people|profile)(/|$)", re.I)


def is_index_page(article: Article, claim: str) -> bool:
    """Section fronts, tag and author pages list many stories; they are not an account of the claim."""
    path = urlsplit(str(article.url)).path.rstrip("/")
    if not path or INDEX_PATH.search(path):
        return True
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


def build_answer(claim: str, sources: list[Source], edges: list[Edge],
                 sensitive: bool) -> ClaimAnswer:
    """Summarize what retained sources directly say without turning repetition into truth.

    The selected quotation is always an exact substring of a retained article.
    This is deliberately lexical: semantic truth assessment remains a separate,
    evidence-gated task for BullsAI or a human reviewer.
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


GENERIC_HOST_LABELS = {"news", "www", "edition", "amp", "mobile", "beta", "blog", "blogs", "press", "media"}
ATTRIBUTION_PHRASE = (r"(?:according\s+to|reported\s+by|reports?\s+from|first\s+reported\s+by|as\s+reported\s+by|"
                      r"citing|cited\s+by|source:|via)")


def publisher_label(host: str) -> str:
    """The registrable name of a host: "halvern" for port.halvern.example, "bbc" for bbc.co.uk."""
    labels = [label for label in host.split(".") if label]
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "net", "gov", "ac", "edu"}:
        label = labels[-3]
    else:
        label = labels[-2] if len(labels) >= 2 else (labels[0] if labels else "")
    label = re.sub(r"[^a-z0-9]+", " ", label).strip()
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
    sources = {earlier.id: earlier, later.id: later}
    if edge.source != earlier.id or edge.target != later.id:
        raise ProviderError("Classifier returned unexpected source IDs")
    invalid = [e for e in edge.evidence
               if e.source_id not in sources or e.quote not in sources[e.source_id].text]
    if edge.relation == Relation.unclear:
        edge.evidence = [e for e in edge.evidence if e not in invalid]
        return edge
    if invalid:
        raise ProviderError("Classifier evidence failed verbatim verification")
    if not edge.evidence:
        raise ProviderError("Non-unclear relationships require verified evidence")
    if edge.relation in (Relation.independent, Relation.update, Relation.contradiction):
        if set(e.source_id for e in edge.evidence) != set(sources):
            raise ProviderError("Comparison requires evidence from both sources")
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


def investigate(request: InvestigationRequest, provider: Provider | None = None,
                progress_callback: ProgressCallback | None = None) -> Report:
    start = time.monotonic()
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
    pending = list(request.articles)
    stop = "evidence_exhausted"
    initial_query = " ".join(filter(None, [request.claim, request.context,
                                            str(request.approximate_date) if request.approximate_date else ""]))[:400]

    def event(action, detail, state="", next_state=""):
        """Append a safe, bounded decision event without provider secrets or bodies."""
        trace.append(Event(
            action=action,
            detail=detail,
            sequence=len(trace) + 1,
            state=state.value if isinstance(state, WorkflowState) else state,
            next_state=next_state.value if isinstance(next_state, WorkflowState) else next_state,
            remaining_budgets={
                "sources": max(0, request.max_sources - len(sources)),
                "searches": max(0, request.max_searches - searches),
                "extractions": max(0, request.max_extractions - extractions),
                "steps": max(0, request.max_steps - steps),
                "seconds": max(0, int(request.max_seconds - (time.monotonic() - start))),
            },
        ))
        if progress_callback:
            progress_callback(trace[-1], list(sources), list(edges))

    time_hint = event_time_hint(request)
    try:
        search_parameters = inspect.signature(provider.search).parameters if provider else {}
    except (TypeError, ValueError):
        search_parameters = {}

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

    def allowed_urls():
        seeded = {canonical(url) for url in request.seed_urls}
        candidates = [str(url) for url in request.seed_urls]
        candidates.extend(str(link) for source in sources for link in source.links)
        unique = list(dict.fromkeys(url for url in candidates if canonical(url) not in visited))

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

    def fallback_action(reason):
        urls = allowed_urls()
        if urls and extractions < request.max_extractions and hasattr(provider, "extract"):
            return AgentAction(action="extract", urls=urls[:5], reason=reason)
        if searches < request.max_searches:
            query = initial_query or request.claim
            if urls:
                query = f"{request.claim} {urls[0]}"[:400]
            elif sources and any(edge.relation == Relation.unclear for edge in edges):
                query = f"{request.claim} primary evidence original source {sources[-1].title}"[:400]
            return AgentAction(action="search", query=query, reason=reason)
        return AgentAction(action="stop", reason="No safe retrieval action remains within the configured budgets.")

    def plan_action():
        state = {
            "sources": [{"id": source.id, "title": source.title, "url": str(source.url),
                         "published_at": source.published_at.isoformat() if source.published_at else None}
                        for source in sources],
            "relationships": [{"source": edge.source, "target": edge.target,
                               "relation": edge.relation.value, "rationale": edge.rationale[:300]}
                              for edge in edges],
            "allowed_urls": allowed_urls(),
            "remaining_budgets": {
                "sources": request.max_sources - len(sources),
                "searches": request.max_searches - searches,
                "extractions": request.max_extractions - extractions,
                "steps": request.max_steps - steps,
            },
            "recent_trace": [item.model_dump(mode="json") for item in trace[-6:]],
            "context": request.context,
            "approximate_date": str(request.approximate_date) if request.approximate_date else None,
        }
        if not hasattr(provider, "plan"):
            return fallback_action("Provider has no planner; used the conservative retrieval policy.")
        try:
            action = provider.plan(request.claim, state)
        except ProviderError as error:
            warnings.append(str(error))
            event("recover", "Planner failed; used the conservative retrieval policy.",
                  WorkflowState.PLAN, WorkflowState.RECOVER)
            return fallback_action("Planner failed; continue with the safest useful retrieval action.")

        if action.action == "extract":
            permitted = {canonical(url): url for url in allowed_urls()}
            selected = [permitted[canonical(url)] for url in action.urls if canonical(url) in permitted]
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

    while True:
        if time.monotonic() - start >= request.max_seconds:
            stop = "time_budget"
            break
        if len(sources) >= request.max_sources:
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
                if len(sources) < 2 and searches < request.max_searches:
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
                    searches += 1
                    event("search", f"Search {searches}: {action.query}",
                          WorkflowState.PLAN, WorkflowState.SEARCH)
                    try:
                        remaining_sources = request.max_sources - len(sources)
                        follow_up_available = (
                            extractions < request.max_extractions or searches < request.max_searches
                        )
                        reserve = 1 if follow_up_available and remaining_sources > 1 else 0
                        search_limit = max(1, min(3, remaining_sources - reserve))
                        if time_hint[1] and "past_event" in search_parameters:
                            pending = provider.search(action.query, search_limit,
                                                      published_near=time_hint[0], past_event=True)
                        else:
                            pending = provider.search(action.query, search_limit)
                        pending = with_page_dates(pending)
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
                    pending = provider.extract(urls, request.claim)
                    pending = with_page_dates(pending)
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
        relevant, relevance_score, matched_terms = assess_relevance(request.claim, article)
        if request.mode == "live" and relevant and is_index_page(article, request.claim):
            discarded_sources.append(DiscardedSource(
                url=article.url, title=article.title,
                reason="Section, tag or author index page rather than an article about the claim.",
            ))
            event("discard_irrelevant", f"Excluded index page: {article.title[:160]}",
                  WorkflowState.INSPECT, WorkflowState.BUDGET_CHECK)
            continue
        # Date precedence: supplied > page metadata > URL > search provider > labelled byline.
        if article.date_basis not in ("supplied", "metadata"):
            inferred, basis = infer_published_at(article.url, article.text)
            if inferred and (basis == "url" or not article.published_at):
                article = article.model_copy(update={"published_at": inferred, "date_basis": basis})
        if request.mode == "live" and not relevant:
            discarded_sources.append(DiscardedSource(
                url=article.url,
                title=article.title,
                reason="The title, domain, and article lead did not contain enough claim-specific terms.",
            ))
            event("discard_irrelevant", f"Excluded off-topic result: {article.title[:160]}",
                  WorkflowState.INSPECT, WorkflowState.BUDGET_CHECK)
            continue
        source = Source(**article.model_dump(), id=f"s{len(sources)+1}",
                        content_hash=hashlib.sha256(article.text.encode()).hexdigest(),
                        source_kind=source_kind(article, request.claim),
                        relevance_score=relevance_score,
                        matched_claim_terms=matched_terms)
        sources.append(source)
        event("inspect", f"{source.id}: {url}", WorkflowState.INSPECT, WorkflowState.COMPARE)

        previous_sources = sources[:-1]
        if len(previous_sources) > MAX_COMPARISONS_PER_SOURCE:
            source_links = {canonical(link) for link in source.links}

            def comparison_priority(other: Source):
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
                edge = (provider.classify(request.claim, a, b) if request.mode == "live"
                        else conservative_relation(a, b, request.claim))
                edges.append(validate_edge(edge, a, b))
                event("validate_edge", f"Accepted {a.id} → {b.id} as {edge.relation.value}.",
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
                        repaired = validate_edge(provider.repair(request.claim, a, b, str(error)), a, b)
                    except ProviderError as repair_error:
                        warnings.append(str(repair_error))
                if repaired is not None:
                    edges.append(repaired)
                    event("validate_edge", f"Accepted repaired {a.id} → {b.id} as {repaired.relation.value}.",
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
        warnings.append(f"Excluded {len(discarded_sources)} off-topic search result(s) before relationship analysis.")
    warnings.append("Earliest available means earliest dated source in this retrieval scope, not the original source globally.")
    sensitive = is_sensitive_claim(request.claim)
    if sensitive:
        warnings.append("Sensitive allegation: absence of verified lineage is not confirmation; require credible primary evidence and human review.")
    if request.mode == "offline":
        warnings.append("Offline baseline detects explicit URL attribution only; semantic independence, updates and contradictions require live classification or human review.")
    finding = build_finding(sources, edges, len(discarded_sources), sensitive)
    answer = build_answer(request.claim, sources, edges, sensitive)
    lineages = build_lineages(sources, edges, groups)
    if request.mode == "live" and sources:
        counts = assess_stances(request.claim, sources, provider)
        event("check_claim",
              f"{counts['addresses']} of {len(sources)} source(s) address the claim itself; "
              f"{counts['related']} only share its topic; {counts['unrelated']} are unrelated.",
              WorkflowState.FINALIZE, WorkflowState.FINALIZE)
        if counts["addresses"] == 0:
            warnings.append("No retrieved source addresses the claim itself; related coverage is shown for context only.")
    # Earliest is judged after the claim check so an off-topic article is never the origin.
    earliest = earliest_on_claim(sources)
    analysis = analyze(request.claim, sources, edges, warnings)
    brief = analysis.brief
    event("stop", stop, WorkflowState.FINALIZE, WorkflowState.STORE)
    return Report(id=report_id, claim=request.claim, mode=request.mode, sources=sources, edges=edges,
                  evidence_chains=groups, lineages=lineages, earliest_available=earliest,
                  unresolved_sources=unresolved,
                  warnings=list(dict.fromkeys(warnings)), trace=trace, stop_reason=stop,
                  summary=(f"{brief.headline}. {brief.lede} {answer.headline}. {answer.explanation} "
                           f"{finding.headline}. {finding.explanation}"),
                  answer=answer, finding=finding,
                  discarded_sources=discarded_sources,
                  connections=analysis.connections, upstreams=analysis.upstreams, trails=analysis.trails,
                  brief=brief, statements=analysis.statements, differences=analysis.differences,
                  analysis_version=ANALYSIS_VERSION)
