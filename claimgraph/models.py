from datetime import UTC, date, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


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

    @model_validator(mode="after")
    def timestamp_timezone(self):
        if self.published_at and self.published_at.tzinfo is None:
            raise ValueError("published_at must include a timezone")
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


class DiscardedSource(BaseModel):
    url: HttpUrl
    title: str
    reason: str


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

    @model_validator(mode="after")
    def action_arguments(self):
        if self.action == "search" and not (self.query and self.query.strip()):
            raise ValueError("Search actions require a query")
        if self.action == "extract" and not self.urls:
            raise ValueError("Extract actions require URLs")
        if self.action == "stop" and (self.query or self.urls):
            raise ValueError("Stop actions cannot include query or URLs")
        return self


class Report(BaseModel):
    id: str
    claim: str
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
