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


class Evidence(BaseModel):
    source_id: str
    quote: str = Field(min_length=1, max_length=2000)


class Edge(BaseModel):
    source: str
    target: str
    relation: Relation
    rationale: str
    evidence: list[Evidence] = Field(default_factory=list)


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
    earliest_available: str | None
    unresolved_sources: list[str]
    warnings: list[str]
    trace: list[Event]
    stop_reason: str
    summary: str
