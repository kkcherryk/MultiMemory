"""Data shapes for questions and answers."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.ingestion import ContextItem, IngestRequest, Precision, Text, no_nul
from app.schemas.store import Score

Kind = Literal["value", "history", "dependents", "affected"]
When = Literal["now", "during", "before", "after"]
# answer: true at the asked time. Past and planned facts only explain it.
Role = Literal["answer", "past", "planned"]


class QueryRequest(IngestRequest):
    """A question has the same clock, timezone and context as a text. The source is not used."""

    text: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=1000),
        AfterValidator(no_nul),
    ]


class ParsedQuery(BaseModel):
    """What the LLM thinks the question asks. Checked in code before it is used."""

    model_config = ConfigDict(extra="forbid")

    entities: list[Text] = Field(max_length=5)
    predicates: list[Text] = Field(max_length=5)
    kind: Kind
    when: When
    time_expression: Text | None
    event_time: Text | None
    time_precision: Precision | None
    change_predicate: Text | None
    change_value: Text | None
    context: list[ContextItem] = Field(max_length=5)


class Moment(BaseModel):
    """The asked time. A period, or one instant when both are equal."""

    start: datetime
    end: datetime
    is_now: bool = False

    @property
    def instant(self) -> bool:
        return self.start == self.end


class RetrievalLimits(BaseModel):
    """Guesses until the evaluation of Module 9 can measure them."""

    rrf_k: int = Field(default=60, ge=1)
    weight_confidence: Score = 0.2
    weight_trust: Score = 0.2
    weight_recency: Score = 0.1
    max_facts: int = Field(default=8, ge=1, le=30)
    max_candidates: int = Field(default=50, ge=1, le=500)
    # Below this, two texts are about different things. Keyword matches do not need it.
    min_similarity: Score = 0.3


class Evidence(BaseModel):
    """One numbered thing that an answer may use: a fact, or a path of dependencies."""

    number: int = 0
    memory_ids: list[UUID]
    entity: str
    predicate: str
    value: str
    negated: bool = False
    context: dict[str, str] = Field(default_factory=dict)
    role: Role = "answer"
    present: bool = True  # true at the moment of asking
    planned: bool = False  # it begins after the moment of asking
    possible: bool = False  # true at the asked time, but not for sure
    disputed: bool = False
    start: datetime
    precision: Precision | None = None
    assumed_start: bool = False
    end: datetime | None = None
    end_latest: datetime | None = None
    confidence: float = 1.0
    trust: float = 1.0
    source: str = ""
    ended_by: UUID | None = None
    path: list[str] = Field(default_factory=list)  # only for dependencies
    exact: bool = True  # about a relation that the question named
    score: float = 0.0


class ProposedClaim(BaseModel):
    """One sentence about one piece of evidence, so that it can be checked."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
    evidence: int


class ProposedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answerable: bool
    claims: list[ProposedClaim] = Field(max_length=30)


class QueryAnswer(BaseModel):
    text: str
    status: Literal["answered", "unknown", "unclear_time"]
    # llm: the model's words, checked. template: our own words. none: nothing to say.
    method: Literal["llm", "template", "none"]
    citations: list[Evidence] = Field(default_factory=list)
    asked_about: Moment | None = None
    notes: list[str] = Field(default_factory=list)
    unknown_entities: list[str] = Field(default_factory=list)
