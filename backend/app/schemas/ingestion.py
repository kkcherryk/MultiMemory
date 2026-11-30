"""Data shapes for ingestion: what comes in, what the LLM proposes, and what we return."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.services.extraction.names import normalize_name, normalize_predicate

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
EntityType = Literal[
    "person", "organization", "server", "application", "database", "place", "device", "other"
]
Cardinality = Literal["single", "multi"]

# Until login exists (S1), everything belongs to this workspace.
DEFAULT_WORKSPACE_ID = UUID("00000000-0000-0000-0000-000000000001")


def utc_now() -> datetime:
    return datetime.now(UTC)


class SourceInfo(BaseModel):
    type: Literal["user_chat", "document", "system_log", "api", "web"] = "user_chat"
    name: Text = "unknown"


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelled field is an error, not ignored

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    source: SourceInfo = Field(default_factory=SourceInfo)
    # When the text was written. A timezone is required, or "yesterday" would be ambiguous.
    timestamp: AwareDatetime = Field(default_factory=utc_now)
    context: dict[Text, Text] = Field(default_factory=dict)


class ContextItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: Text
    value: Text


class ProposedFact(BaseModel):
    """One fact as proposed by the LLM. Nothing here is trusted until it validates."""

    model_config = ConfigDict(extra="forbid")

    subject: Text
    subject_type: EntityType
    predicate: Text
    object: Text
    cardinality: Cardinality
    context: list[ContextItem]  # a list, because strict JSON mode forbids free-form objects
    event_time: AwareDatetime | None
    time_expression: Text | None  # the exact words in the text that event_time came from
    confidence: float = Field(ge=0, le=1)

    @field_validator("subject")
    @classmethod
    def subject_has_content(cls, value: str) -> str:
        if not normalize_name(value):
            raise ValueError("subject must contain letters or digits")
        return value

    @field_validator("predicate")
    @classmethod
    def predicate_has_content(cls, value: str) -> str:
        if not normalize_predicate(value):
            raise ValueError("predicate must contain letters or digits")
        return value


class ProposedFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[ProposedFact] = Field(max_length=50)


class ExtractedFact(BaseModel):
    """A clean fact with its entity and predicate resolved. M2 will store this."""

    workspace_id: UUID
    subject_entity_id: UUID
    subject_name: str
    entity_match: Literal["exact", "alias", "embedding", "new"]
    predicate: str
    cardinality: Cardinality
    predicate_is_new: bool
    object_value: str
    context: dict[str, str]
    event_time: datetime | None  # None means the text did not say when
    observed_at: datetime  # when the text was written
    confidence: float
    raw_text: str
    source: SourceInfo


class BatchRowResult(BaseModel):
    row: int  # 1 is the first event
    facts: list[ExtractedFact] = Field(default_factory=list)
    error: str | None = None


class BatchResult(BaseModel):
    results: list[BatchRowResult]

    @property
    def failed(self) -> int:
        return sum(result.error is not None for result in self.results)
