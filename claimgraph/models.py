import re
from datetime import UTC, date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator


class Relation(str, Enum):
    independent = "independent"
    dependent = "dependent"
    update = "update"
    contradiction = "contradiction"
    unclear = "unclear"


class SourceKind(str, Enum):
    primary = "primary"
    reporting = "reporting"
    reference = "reference"
    other = "other"


class FindingStatus(str, Enum):
    lineage_identified = "lineage_identified"
    conflicting_reporting = "conflicting_reporting"
    inconclusive = "inconclusive"
    insufficient_evidence = "insufficient_evidence"


class AnswerStatus(str, Enum):
    reported = "reported"
    disputed = "disputed"
    inconclusive = "inconclusive"


class Article(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: HttpUrl
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=50000)
    published_at: datetime | None = None
    author: str | None = None
    links: list[HttpUrl] = Field(default_factory=list, max_length=50)
    # Where published_at came from: search-provider metadata, caller-supplied,
    # the page's own publish-date markup, or read from the article URL/byline.
    # None means no date is known.
    date_basis: Literal["provider", "supplied", "metadata", "url", "text"] | None = None

    @model_validator(mode="after")
    def timestamp_timezone(self):
        if self.published_at and self.published_at.tzinfo is None:
            raise ValueError("published_at must include a timezone")
        if self.published_at and self.date_basis is None:
            self.date_basis = "supplied"
        return self


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(min_length=10, max_length=1500)
    context: str = Field(default="", max_length=2000)
    approximate_date: date | None = None
    seed_urls: list[HttpUrl] = Field(default_factory=list, max_length=5)
    mode: Literal["offline", "live"] = "offline"
    articles: list[Article] = Field(default_factory=list, max_length=20)
    max_sources: int = Field(default=8, ge=2, le=20)
    max_searches: int = Field(default=3, ge=1, le=5)
    max_extractions: int = Field(default=3, ge=0, le=10)
    max_steps: int = Field(default=8, ge=1, le=20)
    max_seconds: int = Field(default=90, ge=5, le=180)

    @field_validator("seed_urls")
    @classmethod
    def public_seed_urls(cls, urls):
        """Hard limit: a seed link must be a public web page (see guards.seed_url_problem)."""
        from .guards import seed_url_problem
        for url in urls:
            if problem := seed_url_problem(str(url)):
                raise ValueError(f"Refused: the seed link {url} {problem}. ClaimGraph only reads public web pages.")
        return urls

    @model_validator(mode="after")
    def offline_input(self):
        if self.mode == "offline" and not self.articles:
            raise ValueError("Offline mode requires supplied article texts")
        return self


class Source(Article):
    id: str
    content_hash: str
    source_kind: SourceKind = SourceKind.other
    relevance_score: float = Field(default=1.0, ge=0, le=1)
    matched_claim_terms: list[str] = Field(default_factory=list)
    # Does this source address the investigated claim itself? "addresses" means it
    # reports, confirms or disputes this specific claim; "related" means same
    # people or topic but not this claim. None = not assessed (older reports,
    # supplied offline articles), treated as addressing the claim.
    claim_stance: Literal["addresses", "related", "unrelated"] | None = None
    claim_quote: str | None = None
    stance_basis: Literal["model", "lexical"] | None = None
    # For a source that addresses the claim: whether its own account reports the claim as
    # stated (supports), contradicts it (disputes), or only attributes or mentions it (neutral).
    claim_position: Literal["supports", "disputes", "neutral"] | None = None
    # First Internet Archive capture of an undated page. The page existed by
    # then, so this is an upper bound on publication, never a publication date.
    archived_by: datetime | None = None


class DiscardedSource(BaseModel):
    url: HttpUrl
    title: str
    reason: str
    # Why it was left out: off_topic (not about the claim), different_story (same topic, another
    # story), earlier_occasion (about an event before the claimed one), not_an_article (a listing,
    # profile or stats page), unreadable (the site blocked automated access or needs a browser).
    # None on reports saved before categories existed.
    category: Literal["off_topic", "different_story", "earlier_occasion", "not_an_article", "unreadable"] | None = None
    published_at: datetime | None = None
    # The page as it was read (capped), so a person's correction can be re-checked later.
    text: str | None = Field(default=None, max_length=50000)


class Finding(BaseModel):
    status: FindingStatus = FindingStatus.insufficient_evidence
    headline: str = "Insufficient evidence"
    explanation: str = "The investigation did not retain enough relevant evidence to establish source lineage."
    verified_relationships: int = 0
    unresolved_relationships: int = 0
    primary_sources: int = 0
    sensitive_claim: bool = False


class Evidence(BaseModel):
    source_id: str
    quote: str = Field(min_length=1, max_length=2000)


class ClaimAnswer(BaseModel):
    """A claim-facing summary grounded in exact retained-source text."""

    status: AnswerStatus = AnswerStatus.inconclusive
    headline: str = "No evidence-backed answer available"
    explanation: str = "The retained evidence did not directly state enough of the claim to summarize it safely."
    evidence: list[Evidence] = Field(default_factory=list)


class Edge(BaseModel):
    source: str
    target: str
    relation: Relation
    rationale: str
    evidence: list[Evidence] = Field(default_factory=list)


class ConnectionKind(str, Enum):
    cites_link = "cites_link"
    credits_outlet = "credits_outlet"
    shared_passage = "shared_passage"


class Connection(BaseModel):
    """An observable, quotation-backed signal that one source reuses another.

    ``source`` is a retrieved source ID or an upstream ID (``u1``...); ``target``
    is always the retrieved source whose text shows the signal.
    """

    source: str
    target: str
    kind: ConnectionKind
    strength: float = Field(ge=0, le=1)
    directed: bool = True
    detail: str
    shared_words: int | None = None
    evidence: list[Evidence] = Field(default_factory=list)


class Upstream(BaseModel):
    """An outlet or document credited/linked by retrieved sources but not retrieved itself."""

    id: str
    name: str = Field(min_length=1, max_length=100)
    domain: str | None = None
    url: str | None = None
    kind: Literal["outlet", "document", "link"] = "outlet"
    cited_by: list[str] = Field(default_factory=list)


class EvidenceTrail(BaseModel):
    """Sources (and upstreams) joined by dependency edges or connection signals."""

    id: str
    name: str
    source_ids: list[str]
    upstream_ids: list[str] = Field(default_factory=list)
    anchor_id: str
    connection_count: int = 0


class BriefPoint(BaseModel):
    tone: Literal["info", "warn", "alert", "good", "muted"] = "info"
    text: str
    source_ids: list[str] = Field(default_factory=list)


class ReportBrief(BaseModel):
    headline: str = ""
    lede: str = ""
    article_count: int = 0
    trail_count: int = 0
    connected_count: int = 0
    upstream_count: int = 0
    signal_count: int = 0
    off_claim_count: int = 0
    claim_found: bool = True
    points: list[BriefPoint] = Field(default_factory=list)


class Figure(BaseModel):
    """A quantity written in a claim or statement, such as "six months" or "$500 billion"."""

    text: str = Field(min_length=1, max_length=120)
    value: float
    unit: str = Field(min_length=1, max_length=40)


class ClaimStatement(BaseModel):
    """How one retrieved source states the investigated claim, quoted exactly.

    ``quote`` is always an exact substring of the source text. ``states_claim``
    is true when the sentence carries most of the claim's terms or the model
    verified it; otherwise the quote is only the closest sentence available.
    """

    source_id: str
    quote: str = Field(min_length=1, max_length=2000)
    basis: Literal["model", "lexical"] = "lexical"
    coverage: float = Field(default=0, ge=0, le=1)
    states_claim: bool = False
    figures: list[Figure] = Field(default_factory=list)
    differs_from_claim: list[str] = Field(default_factory=list)
    # "hedged" when the sentence carries an epistemic hedge such as "reportedly" or "may".
    certainty: Literal["definite", "hedged"] = "definite"
    hedge: str | None = None
    # Who the sentence itself credits ("according to ...", "..., officials said").
    attributed_to: str | None = None
    anonymous: bool = False


class ClaimDifference(BaseModel):
    """Two sources state the claim with different figures for the same quantity.

    This is an observation for the reader, not a verdict: the change may be an
    update, a correction, or an error. Both statements are quoted exactly.
    """

    source: str
    target: str
    directed: bool = False
    units: list[str] = Field(default_factory=list)
    source_figures: list[str] = Field(default_factory=list)
    target_figures: list[str] = Field(default_factory=list)
    detail: str
    evidence: list[Evidence] = Field(default_factory=list)


class Lineage(BaseModel):
    """A deterministic, human-readable dependency family in the final graph."""

    id: str
    name: str = Field(min_length=1, max_length=100)
    source_ids: list[str] = Field(min_length=1)
    origin_source_id: str | None = None
    description: str = Field(min_length=1, max_length=500)
    verified_relationships: int = Field(default=0, ge=0)
    unresolved_relationships: int = Field(default=0, ge=0)


class Event(BaseModel):
    action: str
    detail: str
    sequence: int = Field(default=0, ge=0)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    state: str = ""
    next_state: str = ""
    remaining_budgets: dict[str, int] = Field(default_factory=dict)


class AgentAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["search", "extract", "stop"]
    reason: str = Field(min_length=1, max_length=500)
    query: str | None = Field(default=None, max_length=400)
    urls: list[HttpUrl] = Field(default_factory=list, max_length=5)
    # Extraction targets chosen by ID from the planner's allowed_links list.
    link_ids: list[str] = Field(default_factory=list, max_length=5)
    # Search only for coverage published before this date.
    before: date | None = None
    # Search only these sites, for example the outlet an article credits.
    domains: list[str] = Field(default_factory=list, max_length=5)
    # Other phrasings of the same search, run in the same round: the names as outlets write
    # them, the event's name, or its outcome.
    queries: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="before")
    @classmethod
    def empty_fields_are_not_given(cls, data):
        """Planners often write null for an empty list and "" for an unset date; read both as not given."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for key in ("urls", "link_ids", "domains", "queries"):
            if key in data:
                value = data[key]
                if value is None:
                    data[key] = []
                elif isinstance(value, list):
                    data[key] = [item for item in value if not (isinstance(item, str) and not item.strip())]
        for key in ("query", "before"):
            if isinstance(data.get(key), str) and not data[key].strip():
                data[key] = None
        phrasings = data.get("queries")
        if data.get("action") == "search" and not data.get("query") and isinstance(phrasings, list) and phrasings:
            # Planners sometimes put every phrasing in queries and leave query out; the first one leads.
            data["query"], data["queries"] = phrasings[0], phrasings[1:]
        # An over-long reason or query is cut at a word, not rejected: rejecting it cost the run a step.
        for key, limit in (("reason", 500), ("query", 400)):
            if isinstance(data.get(key), str) and len(data[key]) > limit:
                data[key] = data[key][:limit].rsplit(" ", 1)[0]
        if isinstance(data.get("queries"), list):
            data["queries"] = [item[:400].rsplit(" ", 1)[0] if isinstance(item, str) and len(item) > 400 else item
                               for item in data["queries"]][:3]
        return data

    @model_validator(mode="after")
    def action_arguments(self):
        if self.action == "search" and not (self.query and self.query.strip()):
            raise ValueError("Search actions require a query")
        if self.action == "extract" and not (self.urls or self.link_ids):
            raise ValueError("Extract actions require URLs")
        if self.action == "stop" and (self.query or self.urls or self.link_ids or self.before or self.domains
                                      or self.queries):
            raise ValueError("Stop actions cannot include query or URLs")
        hosts = []
        for value in self.domains:
            host = re.sub(r"^https?://", "", value.strip().lower()).removeprefix("www.").split("/")[0]
            if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", host):
                raise ValueError("Search domains must be host names such as reuters.com")
            hosts.append(host)
        self.domains = list(dict.fromkeys(hosts))
        seen = {" ".join((self.query or "").split()).lower()}
        phrasings = []
        for value in self.queries:
            phrasing = " ".join(str(value).split())[:400]
            if phrasing and phrasing.lower() not in seen:
                seen.add(phrasing.lower())
                phrasings.append(phrasing)
        self.queries = phrasings
        return self


class Report(BaseModel):
    id: str
    claim: str
    # The claim as model steps read it, when that differs from the wording typed.
    checked_claim: str | None = None
    mode: str
    sources: list[Source]
    edges: list[Edge]
    evidence_chains: list[list[str]]
    lineages: list[Lineage] = Field(default_factory=list)
    earliest_available: str | None
    unresolved_sources: list[str]
    warnings: list[str]
    trace: list[Event]
    stop_reason: str
    summary: str
    answer: ClaimAnswer = Field(default_factory=ClaimAnswer)
    finding: Finding = Field(default_factory=Finding)
    discarded_sources: list[DiscardedSource] = Field(default_factory=list)
    connections: list[Connection] = Field(default_factory=list)
    upstreams: list[Upstream] = Field(default_factory=list)
    trails: list[EvidenceTrail] = Field(default_factory=list)
    brief: ReportBrief = Field(default_factory=ReportBrief)
    statements: list[ClaimStatement] = Field(default_factory=list)
    differences: list[ClaimDifference] = Field(default_factory=list)
    # Provider calls, tokens and cache hits used by this investigation.
    usage: dict[str, int] = Field(default_factory=dict)
    # Version of the deterministic analysis (signals, trails, brief, statements)
    # stored with the report. Older reports are re-analysed when read.
    analysis_version: int = 0
