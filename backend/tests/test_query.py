"""Understanding a question, without a database."""

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from app.schemas.retrieval import Moment, ParsedQuery, QueryRequest
from app.services.llm.provider import LLMOutputError, LLMUnavailableError
from app.services.retrieval.query import check_parse, parse_question, simple_parse
from app.services.retrieval.when import (
    INSTANT,
    UnclearTimeError,
    change_moment,
    named_moment,
)
from tests.fakes import FakeLLM
from tests.test_temporal_logic import at, state

NOW = datetime(2026, 11, 30, 12, tzinfo=UTC)  # a Monday
INDIA = timezone(timedelta(hours=5, minutes=30))


def ask(text: str = "Which Python does Server A use?", **changes: Any) -> QueryRequest:  # noqa: ANN401
    return QueryRequest.model_validate({"text": text, "timestamp": NOW, **changes})


def parsed(**changes: object) -> dict[str, object]:
    base: dict[str, object] = {
        "entities": ["Server A"],
        "predicates": ["uses_python_version"],
        "kind": "value",
        "when": "now",
        "time_expression": None,
        "event_time": None,
        "time_precision": None,
        "change_predicate": None,
        "change_value": None,
        "context": [],
    }
    return {**base, **changes}


def query(**changes: object) -> ParsedQuery:
    return ParsedQuery.model_validate(parsed(**changes))


def dated(when: str, words: str, day: str, precision: str = "day") -> ParsedQuery:
    return query(when=when, time_expression=words, event_time=day, time_precision=precision)


# --- What the LLM claims must be in the question ---


@pytest.mark.parametrize(
    ("text", "changes"),
    [
        ("Which Python does server-a use?", {}),
        ("Where do I live?", {"entities": ["user"]}),
        ("What does my user profile say?", {"entities": ["user"]}),
        ("Which Python does Server A use at work?", {"context": [{"key": "s", "value": "work"}]}),
        ("How did Server A change after 2025?", {"kind": "history"}),
        ("What may Server A use?", {}),
        ("Server A today?", {"when": "during", "time_expression": "today"}),
        ("Server A before 3.12?", {"when": "before", "change_value": "3.12"}),
    ],
)
def test_good_parse(text: str, changes: dict[str, object]) -> None:
    check_parse(query(**changes), ask(text))


@pytest.mark.parametrize(
    ("text", "changes", "problem"),
    [
        ("Which Python does Server AB use?", {}, "entities"),
        ("Where does Ravi live?", {"entities": ["user"]}, "entities"),
        ("Server A?", {"entities": ["?"]}, "entities"),
        ("Server A?", {"context": [{"key": "s", "value": "work"}]}, "context"),
        ("Server A before it moved?", {"when": "before", "change_value": "3.12"}, "change_value"),
        ("Server A yesterday?", {}, "names a time"),
        ("Server A before the migration?", {}, "names a time"),
        ("Server A in October?", {}, "names a time"),
        ("Server A on 2026-11-10?", {}, "names a time"),
        ("Server A?", {"when": "during"}, "time_expression"),
        ("Server A?", {"event_time": "2026-11-10"}, "time_expression"),
        (
            "Server A?",
            {"when": "during", "time_expression": "last week", "event_time": "2026-11-23"},
            "copied exactly",
        ),
        ("Server A last week?", {"when": "during", "time_expression": "last week"}, "event_time"),
    ],
)
def test_bad_parse(text: str, changes: dict[str, object], problem: str) -> None:
    with pytest.raises(LLMOutputError, match=problem):
        check_parse(query(**changes), ask(text))


@pytest.mark.anyio
async def test_llm_gets_the_question_as_data() -> None:
    llm = FakeLLM(json.dumps(parsed()))
    result = await parse_question(llm, ask(timezone="Asia/Kolkata"), ["uses_python_version"])
    assert result == query()
    payload = json.loads(llm.calls[0][1].content)
    assert payload["asked_at"] == "2026-11-30T17:30:00+05:30"
    assert payload["known_predicates"] == ["uses_python_version"]


@pytest.mark.anyio
async def test_llm_is_told_what_was_wrong() -> None:
    llm = FakeLLM(json.dumps(parsed(entities=["Server B"])), json.dumps(parsed()))
    assert await parse_question(llm, ask(), [])
    assert "entities" in llm.calls[1][-1].content


@pytest.mark.anyio
@pytest.mark.parametrize("bad", ["{}", "no json", LLMOutputError("cut off")])
async def test_gives_up_after_two_attempts(bad: str | Exception) -> None:
    llm = FakeLLM(bad, bad)
    assert await parse_question(llm, ask(), []) is None
    assert llm.replies == []


@pytest.mark.anyio
async def test_unavailable_llm_is_not_asked_again() -> None:
    llm = FakeLLM(LLMUnavailableError("busy"), "{}")
    assert await parse_question(llm, ask(), []) is None
    assert len(llm.calls) == 1


# --- Without an LLM ---


def test_simple_parse() -> None:
    result = simple_parse(ask(), ["Server A"])
    assert result and (result.entities, result.when) == (["Server A"], "now")
    result = simple_parse(ask("Where do I live?"), [])
    assert result and result.entities == ["user"]


def test_simple_parse_does_not_guess_times() -> None:
    assert simple_parse(ask("Which Python did Server A use last month?"), ["Server A"]) is None


# --- Moments ---


def moment(item: ParsedQuery, text: str, **changes: Any) -> Moment | None:  # noqa: ANN401
    return named_moment(item, ask(text, **changes))


def test_now() -> None:
    assert moment(query(), "x") == Moment(start=NOW, end=NOW, is_now=True)


def test_today_is_now() -> None:
    result = moment(query(when="during", time_expression="today"), "today?")
    assert result == Moment(start=NOW, end=NOW, is_now=True)


def test_during_a_month_by_our_own_calendar() -> None:
    result = moment(dated("during", "last month", "2026-01-01", "month"), "x last month?")
    assert result == Moment(
        start=datetime(2026, 10, 1, tzinfo=UTC), end=datetime(2026, 11, 1, tzinfo=UTC)
    )


def test_during_uses_the_users_day() -> None:
    result = moment(
        dated("during", "yesterday", "2026-11-29"), "x yesterday?", timezone="Asia/Kolkata"
    )
    assert result and result.start == datetime(2026, 11, 29, tzinfo=INDIA)


@pytest.mark.parametrize("words", ["10 November", "before 10 November"])
def test_before_a_date(words: str) -> None:
    result = moment(dated("before", words, "2026-11-10"), "x before 10 November?")
    start = datetime(2026, 11, 10, tzinfo=UTC) - INSTANT
    assert result == Moment(start=start, end=start)


def test_before_last_week() -> None:
    result = moment(dated("before", "last week", "2026-01-01", "week"), "x before last week?")
    assert result and result.start == datetime(2026, 11, 23, tzinfo=UTC) - INSTANT


def test_after_a_month() -> None:
    result = moment(dated("after", "October", "2026-10-01", "month"), "x after October?")
    assert result and result.start == result.end == datetime(2026, 11, 1, tzinfo=UTC)


def test_clock_time() -> None:
    item = dated("during", "10 November at 15:00", "2026-11-10T15:00:00", "exact")
    result = moment(item, "x on 10 November at 15:00?", timezone="Asia/Kolkata")
    assert result and result.instant
    assert result.start == datetime(2026, 11, 10, 15, tzinfo=INDIA)


def test_an_event_needs_the_facts() -> None:
    assert moment(query(when="before"), "x before the migration?") is None


# --- Before the migration ---

PYTHON = {"uses_python_version"}
new, newest, planned = uuid4(), uuid4(), uuid4()
CHAIN = [
    state("3.8", 0, end=at(10), replaced_by=[new]),
    state("3.10", 10, end=at(20), replaced_by=[newest], memory_id=new),
    state("3.12", 20, start_latest=at(25), end=at(60), replaced_by=[planned], memory_id=newest),
    state("3.14", 60, memory_id=planned),
]


def change(**changes: Any) -> tuple[Moment, str]:  # noqa: ANN401
    predicate = changes.pop("change_predicate", None)
    facts = changes.pop("facts", CHAIN)
    item = query(**{"when": "before", **changes})
    return change_moment(item, facts, changes.pop("asked", PYTHON), predicate, at(40))


def test_before_the_latest_change_that_has_happened() -> None:
    result, note = change()
    assert result == Moment(start=at(20) - INSTANT, end=at(20) - INSTANT)
    assert "became 3.12" in note and "other changes" in note


def test_after_an_uncertain_change_waits_until_it_is_certain() -> None:
    assert change(when="after")[0].start == at(25)


def test_named_change() -> None:
    result, _ = change(change_value="Python 3.10")
    assert result.start == at(10) - INSTANT


def test_first_value_counts_if_it_is_named() -> None:
    facts = [state("decommissioned", 30, predicate="has_status"), *CHAIN]
    result, note = change(facts=facts, change_predicate="has_status", change_value="decommissioned")
    assert result.start == at(30) - INSTANT
    assert "other changes" not in note


def test_only_a_planned_change() -> None:
    later = uuid4()
    facts = [
        state("3.8", 0, end=at(50), replaced_by=[later]),
        state("3.9", 50, memory_id=later),
    ]
    assert change(facts=facts)[0].start == at(50) - INSTANT


@pytest.mark.parametrize(
    "facts",
    [
        [],
        [state("3.8", 0)],
        [state("3.8", 0, end=at(9), replaced_by=[new]), state("1", 9, status="disputed")],
        [state("x", 0, end=at(9), predicate="y", replaced_by=[new]), state("z", 9, predicate="y")],
    ],
)
def test_no_such_change(facts: list[Any]) -> None:
    with pytest.raises(UnclearTimeError):
        change(facts=facts)


@pytest.mark.parametrize("bad", [{"status": "disputed"}, {"negated": True}, {"end": at(9)}])
def test_facts_that_are_not_a_change(bad: dict[str, object]) -> None:
    with pytest.raises(UnclearTimeError):
        change(facts=[state("3.10", 9, **bad)], change_value="3.10")


HISTORY_BEFORE = {"kind": "history", "when": "before"}
MADE_UP_DATE = {
    "when": "before",
    "time_expression": "before the migration",
    "event_time": "2026-10-01",
    "time_precision": "day",
}
IN_2024 = {
    "when": "during",
    "time_expression": "2024",
    "event_time": "2024-01-01",
    "time_precision": "year",
}
NAMED_CHANGE = {"when": "before", "change_value": "3.12"}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("text", "changes", "field", "expected"),
    [
        ("Before it moved?", {"entities": [], **HISTORY_BEFORE}, "kind", "value"),
        ("Server A before the migration?", MADE_UP_DATE, "event_time", None),
        ("Server A before the migration?", MADE_UP_DATE, "when", "before"),
        ("Server A previously?", {"when": "before"}, "kind", "history"),
        ("What was Server A previously, before 3.12?", NAMED_CHANGE, "when", "before"),
        ("How did Server A change?", {"kind": "history"}, "kind", "history"),
        ("Where was Server A in 2024?", {**IN_2024, "kind": "history"}, "kind", "value"),
        ("Where was Server A in 2024?", {**IN_2024, "kind": "history"}, "event_time", "2024-01-01"),
        ("What do I use at college?", {"entities": []}, "entities", ["user"]),
        ("Tell me which servers use it", {"entities": []}, "entities", []),
        ("Is Server A mine?", {}, "entities", ["Server A"]),
    ],
)
async def test_corrections(
    text: str, changes: dict[str, object], field: str, expected: object
) -> None:
    result = await parse_question(FakeLLM(json.dumps(parsed(**changes))), ask(text), [])
    assert getattr(result, field) == expected


def test_next_month_by_our_own_calendar() -> None:
    result = moment(dated("during", "next month", "2026-01-01", "month"), "x next month?")
    assert result == Moment(
        start=datetime(2026, 12, 1, tzinfo=UTC), end=datetime(2027, 1, 1, tzinfo=UTC)
    )


def test_tomorrow() -> None:
    result = moment(dated("during", "tomorrow", "2026-01-01"), "x tomorrow?")
    assert result and result.start == datetime(2026, 12, 1, tzinfo=UTC)


def test_the_nearest_planned_change_is_meant() -> None:
    first, second = uuid4(), uuid4()
    facts = [
        state("3.8", 0, end=at(50), replaced_by=[first]),
        state("3.9", 50, end=at(60), replaced_by=[second], memory_id=first),
        state("3.10", 60, memory_id=second),
    ]
    assert change(facts=facts)[0].start == at(50) - INSTANT
