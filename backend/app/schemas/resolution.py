"""Data shapes for the contradiction engine."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from app.schemas.ingestion import Cardinality
from app.schemas.store import MemoryEdgeType, MemoryStatus, Score

Action = Literal["REPLACE", "UPDATE", "COEXIST", "REJECT", "MERGE", "FLAG_FOR_REVIEW"]


class ResolutionLimits(BaseModel):
    # A source this weak may not contradict a memory that is this well supported.
    reject_max_trust: Score = 0.5
    protect_min_trust: Score = 0.8
    protect_min_confidence: Score = 0.7
    # A fact worded less surely than this may not replace anything on its own.
    replace_min_confidence: Score = 0.6
    # The judge must be this sure, and may not overrule a source that is much more trusted.
    judge_min_confidence: Score = 0.75
    judge_max_trust_gap: Score = 0.2
    # Measured on MiniLM. Similarity only decides when to ask the judge: "running" and "stopped"
    # score 0.90, so it can never decide the answer.
    ask_value_similarity: Score = 0.80
    ask_predicate_similarity: Score = 0.60
    # How much of the remaining doubt a second, fully trusted source removes.
    merge_boost: Score = 0.3


class Claim(BaseModel):
    """A fact as the planner sees it: the new one, or a candidate already stored."""

    id: UUID
    predicate: str
    cardinality: Cardinality
    value: str
    object_entity_id: UUID | None = None
    negated: bool
    context: dict[str, str]
    start: datetime
    latest: datetime  # the fact began between start and latest
    assumed: bool  # the text gave no time
    valid_to: datetime | None = None
    status: MemoryStatus = "active"
    trust: float
    confidence: float
    source_id: UUID
    source: str
    supporters: set[UUID] = Field(default_factory=set)  # sources that already confirmed it
    merged_into: UUID | None = None
    raw_text: str
    observed_at: datetime
    similarity: float = 0.0  # to the new fact


class Verdict(BaseModel):
    """The judge's answer about one new fact and one existing memory."""

    model_config = ConfigDict(extra="forbid")

    relation: Literal["same", "new_adds_detail", "new_is_vaguer", "conflict", "unrelated", "unsure"]
    order: Literal["new_replaces", "new_is_older", "unsure"]
    confidence: Score
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


UNSURE = Verdict(
    relation="unsure", order="unsure", confidence=0, reason="The judge could not be reached."
)


class Ending(BaseModel):
    memory_id: UUID
    valid_to: datetime


class Revival(BaseModel):
    """A merged memory that turns out to be a period of its own."""

    memory_id: UUID
    status: MemoryStatus
    valid_to: datetime | None


class Link(BaseModel):
    start: UUID
    end: UUID
    type: MemoryEdgeType


class Plan(BaseModel):
    """Everything to write. The planner decides it, the engine applies it."""

    action: Action
    method: Literal["rule", "llm"]
    explanation: str
    status: MemoryStatus
    valid_to: datetime | None = None
    endings: list[Ending] = Field(default_factory=list)
    revived: list[Revival] = Field(default_factory=list)
    links: list[Link] = Field(default_factory=list)
    boost: UUID | None = None  # the memory whose confidence rises
    absorbed: UUID | None = None  # the old memory that is merged into the new one
    candidate_ids: list[UUID] = Field(default_factory=list)
    signals: dict[str, JsonValue] = Field(default_factory=dict)
