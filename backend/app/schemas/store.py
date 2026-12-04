"""Data shapes for the memory store."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, JsonValue, StringConstraints

from app.schemas.ingestion import SourceType

MemoryStatus = Literal["active", "historical", "rejected", "merged", "disputed"]
IN_SERVICE: tuple[MemoryStatus, ...] = ("active", "disputed")  # not retired
Score = Annotated[float, Field(ge=0, le=1)]


class TrustDefaults(BaseModel):
    """Starting trust for a new source. A machine log is less likely to be wrong than a chat."""

    system_log: Score
    api: Score
    document: Score
    user_chat: Score
    web: Score

    def for_type(self, source_type: SourceType) -> float:
        return float(getattr(self, source_type))


class MemoryFilter(BaseModel):
    """Which memories to list. An empty field means no restriction."""

    subject_entity_id: UUID | None = None
    predicate: str | None = None
    status: MemoryStatus | None = None
    source_id: UUID | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


MemoryEdgeType = Literal[
    "supersedes", "refines", "contradicts", "duplicate_of", "depends_on", "coexists_with"
]


DecisionAction = Literal[
    "REPLACE",
    "UPDATE",
    "COEXIST",
    "REJECT",
    "MERGE",
    "FLAG_FOR_REVIEW",
    "CASCADE",
    "IMPACT",
    "RESTORE",
]


class NewDecision(BaseModel):
    """What the contradiction engine did with a new fact, and why."""

    new_memory_id: UUID
    candidate_memory_ids: list[UUID] = Field(default_factory=list)
    action: DecisionAction
    method: Literal["rule", "llm", "human"]
    explanation: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    signals: dict[str, JsonValue] = Field(default_factory=dict)
