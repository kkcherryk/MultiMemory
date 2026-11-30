"""Data shapes for questions about time."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.schemas.ingestion import Precision


class FactState(BaseModel):
    """A memory as it was believed at some moment. Input for the pure time logic."""

    memory_id: UUID
    predicate: str
    value: str
    negated: bool
    context: dict[str, str]
    status: str
    start: datetime
    start_latest: datetime
    precision: Precision | None
    assumed: bool
    end: datetime | None
    # If what came next began "sometime in October", this fact may have lasted until then.
    end_latest: datetime | None
    replaced_by: list[UUID]
    ended_by: UUID | None = None  # the status that retired the entity
    trust: float = 0.5
    trusted: bool = True  # said or confirmed by a source that is not weak
    confidence: float
    last_confirmed: list[datetime]  # when trusted texts said so, the first one included
    half_life_days: float | None
    source: str
    raw_text: str


class FactAt(BaseModel):
    """One answer to "what was true at that time?"."""

    memory_id: UUID
    predicate: str
    value: str
    negated: bool
    context: dict[str, str]
    certainty: Literal["definite", "possible"]
    disputed: bool
    start: datetime
    end: datetime | None
    assumed_start: bool
    confidence: float  # as stored
    current_confidence: float  # after decay
    source: str


class Period(BaseModel):
    memory_id: UUID
    value: str
    negated: bool
    start: datetime
    start_latest: datetime
    precision: Precision | None
    assumed_start: bool
    end: datetime | None
    end_latest: datetime | None
    state: Literal["past", "present", "future", "disputed"]
    replaced_by: list[UUID]
    ended_by: UUID | None
    confidence: float
    current_confidence: float
    source: str
    raw_text: str


class Timeline(BaseModel):
    """The history of one predicate in one context."""

    predicate: str
    context: dict[str, str]
    periods: list[Period]
