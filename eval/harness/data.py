"""The shape of the scenarios, and checks that run before any LLM is asked."""

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter

from app.schemas.ingestion import IngestRequest, SourceInfo, SourceType
from app.schemas.retrieval import QueryRequest
from app.services.extraction.names import normalize_name

DATASETS = Path(__file__).resolve().parents[1] / "datasets"
Split = Literal["dev", "test", "long"]
Category = Literal[
    "supersession",
    "paraphrase",
    "context",
    "trust",
    "late",
    "cascade",
    "multi",
    "doubt",
    "unknown",
    "long",
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Input(Strict):
    text: str = Field(min_length=1)
    at: AwareDatetime
    source_type: SourceType
    source_name: str
    context: dict[str, str]
    contradicts: bool
    repeats: bool

    def request(self) -> IngestRequest:
        source = SourceInfo(type=self.source_type, name=self.source_name)
        return IngestRequest(text=self.text, timestamp=self.at, source=source, context=self.context)


class Question(Strict):
    kind: Literal["current", "as_of", "unknown"]
    text: str = Field(min_length=1)
    at: AwareDatetime
    expected: list[list[str]]  # each value with its accepted forms
    wrong: list[str]

    def request(self) -> QueryRequest:
        return QueryRequest(text=self.text, timestamp=self.at)


class Scenario(Strict):
    id: str
    category: Category
    split: Split
    inputs: list[Input] = Field(min_length=1)
    questions: list[Question] = Field(min_length=1)


def words(text: str) -> str:
    return f" {normalize_name(text)} "


def problems(scenarios: list[Scenario]) -> list[str]:
    """A mistake in the data would look like a mistake of a system."""
    found = []
    ids = [s.id for s in scenarios]
    found += [f"{i}: used twice" for i in set(ids) if ids.count(i) > 1]
    for s in scenarios:
        told = words(" ".join(i.text for i in s.inputs))
        last = max(i.at for i in s.inputs)
        if s.inputs[0].contradicts or s.inputs[0].repeats:
            found.append(f"{s.id}: the first input cannot contradict or repeat")
        if any(i.contradicts and i.repeats for i in s.inputs):
            found.append(f"{s.id}: an input both contradicts and repeats")
        moments: list[datetime] = [i.at for i in s.inputs]
        if len(set(moments)) != len(moments):
            found.append(f"{s.id}: two inputs at the same time, so their order is a guess")
        for q in s.questions:
            where = f"{s.id}: {q.text}"
            if q.at <= last:
                found.append(f"{where}: asked before the last input")
            if (q.kind == "unknown") != (not q.expected):
                found.append(f"{where}: only unknown questions have nothing expected")
            for forms in q.expected:
                if not any(words(form) in told for form in forms):
                    found.append(f"{where}: {forms} was never told")
                for form in forms:
                    if any(words(form) == words(w) for w in q.wrong):
                        found.append(f"{where}: {form} is expected and wrong")
            for value in q.wrong:
                if words(value) not in told:
                    found.append(f"{where}: the wrong value {value} was never told")
    return found


def parse(text: str) -> list[Scenario]:
    scenarios = TypeAdapter(list[Scenario]).validate_json(text)
    if found := problems(scenarios):
        raise ValueError("\n".join(found))
    return scenarios


def load(split: Split | None = None) -> list[Scenario]:
    everything: list[Scenario] = []
    for name in ("scenarios.json", "long.json"):
        everything += parse((DATASETS / name).read_text(encoding="utf-8"))
    return [s for s in everything if split in (None, s.split)]


def fingerprint(scenarios: list[Scenario], split: Split = "test") -> str:
    """These sets are frozen: a change of one letter changes this, and a test fails."""
    data = [s.model_dump(mode="json") for s in scenarios if s.split == split]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
