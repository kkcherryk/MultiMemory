"""What the REST API returns, and the few bodies that only the API needs."""

from datetime import datetime
from typing import Annotated, Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.ingestion import ExtractedFact, Text
from app.schemas.store import Score
from app.schemas.temporal import Timeline

T = TypeVar("T")
# What is true now. The stored status does not say that: facts of a retired server stay "active".
State = Literal["current", "possible", "past", "planned", "disputed", "rejected", "merged"]
Answer = Literal["replace", "correct", "older", "reject", "keep_both", "same", "restore"]


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[str] = Field(default_factory=list)
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class FromRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SourceOut(FromRow):
    id: UUID
    type: str
    name: str
    trust_score: float
    created_at: datetime


class EntityOut(FromRow):
    id: UUID
    name: str
    type: str
    aliases: list[str]
    created_at: datetime


class PredicateOut(FromRow):
    name: str
    cardinality: str
    synonyms: list[str]
    default_decay: float | None
    reviewed: bool


class MemoryOut(BaseModel):
    id: UUID
    entity_id: UUID
    entity: str
    predicate: str
    value: str
    object_entity_id: UUID | None
    negated: bool
    context: dict[str, str]
    status: str  # as stored
    state: State  # true now or not
    valid_from: datetime
    valid_from_latest: datetime
    precision: str | None
    assumed_start: bool
    valid_to: datetime | None
    recorded_at: datetime
    confidence: float
    source: SourceOut
    raw_text: str


class EdgeOut(BaseModel):
    from_memory_id: UUID
    to_memory_id: UUID
    type: str
    created_at: datetime


class DecisionOut(BaseModel):
    id: UUID
    memory_id: UUID
    summary: str  # the new fact in a few words
    candidate_memory_ids: list[UUID]
    action: str
    method: str
    explanation: str
    signals: dict[str, Any]
    created_at: datetime


class MemoryDetail(BaseModel):
    memory: MemoryOut
    edges: list[EdgeOut]
    decisions: list[DecisionOut]


class EntityTimeline(BaseModel):
    entity: EntityOut
    timelines: list[Timeline]


class ImpactOut(BaseModel):
    id: UUID
    entity_id: UUID
    entity: str
    path: list[str]  # names, from the retired entity to this one
    memory_ids: list[UUID]
    cause_memory_id: UUID
    starts_at: datetime
    ends_at: datetime | None


class GraphEntity(BaseModel):
    id: UUID
    name: str
    type: str
    retired: bool
    affected: bool


class GraphEdge(BaseModel):
    source: UUID
    target: UUID
    # "about" joins a memory to its entity, "value" to the entity that is its value, "affects" an
    # entity to one that may suffer from its retirement. The others are the edges between memories.
    type: str


class Graph(BaseModel):
    entities: list[GraphEntity]
    memories: list[MemoryOut]
    edges: list[GraphEdge]
    truncated: bool  # there are more memories than shown


class ConflictOut(BaseModel):
    memory: MemoryOut
    existing: list[MemoryOut]  # what it may contradict
    explanation: str
    version: str  # send it back when resolving, so nothing unseen is overwritten
    flagged: bool = False  # a human said that it may be wrong, so "restore" is possible


class FlagRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Text


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Answer
    reason: Text
    version: Annotated[str, Field(min_length=1, max_length=100)]
    same_as: UUID | None = None  # for "same", if there are several existing facts


class TrustRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trust_score: Score


class IngestResponse(BaseModel):
    facts: list[ExtractedFact]
