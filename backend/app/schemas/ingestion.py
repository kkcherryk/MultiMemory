"""Data shapes for ingestion: what comes in, what the LLM proposes, and what we return."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.services.extraction.names import normalize_name, normalize_predicate


def no_nul(value: str) -> str:
    if "\x00" in value:
        raise ValueError("NUL characters cannot be stored")
    return value


Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(no_nul),
]
EntityType = Literal[
    "person", "organization", "server", "application", "database", "place", "device", "other"
]
Cardinality = Literal["single", "multi"]
SourceType = Literal["user_chat", "document", "system_log", "api", "web"]
Precision = Literal["exact", "day", "week", "month", "year"]

# Until login exists (S1), everything belongs to this workspace.
DEFAULT_WORKSPACE_ID = UUID("00000000-0000-0000-0000-000000000001")


def utc_now() -> datetime:
    return datetime.now(UTC)


class SourceInfo(BaseModel):
    type: SourceType = "user_chat"
    name: Text = "unknown"


class IngestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelled field is an error, not ignored

    text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=8000),
        AfterValidator(no_nul),
    ]
    source: SourceInfo = Field(default_factory=SourceInfo)
    # When the text was written. A timezone is required, or "yesterday" would be ambiguous.
    timestamp: AwareDatetime = Field(default_factory=utc_now)
    # Such as "Asia/Kolkata". Without it, the timestamp's own offset is the local time.
    timezone: Text | None = None
    context: dict[Text, Text] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def timezone_exists(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                ZoneInfo(value)
            except (KeyError, ValueError, OSError) as error:
                raise ValueError("unknown timezone, use a name such as Asia/Kolkata") from error
        return value

    @property
    def local_timestamp(self) -> datetime:
        """The timestamp on the writer's clock, so "yesterday" means their yesterday."""
        if self.timezone is None:
            return self.timestamp
        return self.timestamp.astimezone(ZoneInfo(self.timezone))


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
    negated: bool  # the text says this is not, or no longer, true
    event_time: Text | None  # on the writer's clock; see extraction/times.py
    time_precision: Precision | None
    time_expression: Text | None  # the exact words in the text that event_time came from
    # When it stops being true, if the text says so: "until Friday", "only today".
    end_time: Text | None
    end_precision: Precision | None
    end_expression: Text | None
    confidence: float = Field(ge=0, le=1)

    @property
    def end(self) -> "EndFields":
        return EndFields(self.end_time, self.end_precision, self.end_expression)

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


class EndFields:
    """The end of a fact, in the shape that resolve_time reads."""

    def __init__(self, time: str | None, precision: Precision | None, words: str | None) -> None:
        self.event_time = time
        self.time_precision = precision
        self.time_expression = words


class ProposedFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    facts: list[ProposedFact] = Field(max_length=50)


class EventTime(BaseModel):
    """The event happened at or after start and before end. When exact, both are the same."""

    start: datetime
    end: datetime
    precision: Precision


class ExtractedFact(BaseModel):
    """A clean fact with its entity and predicate resolved."""

    workspace_id: UUID
    subject_entity_id: UUID
    subject_name: str
    entity_match: Literal["exact", "alias", "embedding", "new"]
    predicate: str
    cardinality: Cardinality
    predicate_is_new: bool
    object_value: str
    object_entity_id: UUID | None = None  # for relations between two entities
    context: dict[str, str]
    negated: bool
    event_time: EventTime | None  # None means the text did not say when
    end_time: EventTime | None = None  # it stops being true at the end of this period
    observed_at: datetime  # when the text was written
    confidence: float
    raw_text: str
    source: SourceInfo
    # Filled in once the fact is resolved and saved.
    memory_id: UUID | None = None
    action: str | None = None
    explanation: str | None = None


class BatchRowResult(BaseModel):
    row: int  # 1 is the first event
    facts: list[ExtractedFact] = Field(default_factory=list)
    error: str | None = None


class BatchResult(BaseModel):
    results: list[BatchRowResult]

    @property
    def failed(self) -> int:
        return sum(result.error is not None for result in self.results)
