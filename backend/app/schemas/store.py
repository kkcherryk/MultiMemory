"""Data shapes for the memory store."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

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
