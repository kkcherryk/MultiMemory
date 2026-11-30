from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from app.schemas.temporal import FactState
from app.services.temporal.logic import certainty, decayed, facts_at, timelines

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def at(days: float) -> datetime:
    return T0 + timedelta(days=days)


def state(value: str = "3.10", start: float = 0, **changes: Any) -> FactState:  # noqa: ANN401
    values = {
        "memory_id": uuid4(),
        "predicate": "uses_python_version",
        "value": value,
        "negated": False,
        "context": {},
        "status": "active",
        "start": at(start),
        "start_latest": at(start),
        "precision": "exact",
        "assumed": False,
        "end": None,
        "end_latest": None,
        "replaced_by": [],
        "confidence": 0.8,
        "last_confirmed": [at(start)],
        "half_life_days": None,
        "source": "cron (system_log)",
        "raw_text": "x",
    }
    return FactState.model_validate({**values, **changes})


CHAIN = [
    state("3.8", 0, status="historical", end=at(10)),
    state("3.10", 10, status="historical", end=at(20)),
    state("3.12", 20),
]


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (-0.001, []),
        (0, ["3.8"]),
        (9.999, ["3.8"]),
        (10, ["3.10"]),  # at the exact moment of change only the new value is true
        (19.999, ["3.10"]),
        (20, ["3.12"]),
        (9999, ["3.12"]),
    ],
)
def test_as_of_a_chain(day: float, expected: list[str]) -> None:
    assert [f.value for f in facts_at(CHAIN, at(day))] == expected


def test_timezone_does_not_change_the_answer() -> None:
    india = at(10).astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert [f.value for f in facts_at(CHAIN, india)] == ["3.10"]


def test_todays_fact_stays_true_until_a_planned_change() -> None:
    now = state("3.12", 0, status="historical", end=at(30))
    plan = state("3.13", 30)
    assert [f.value for f in facts_at([now, plan], at(5))] == ["3.12"]
    [line] = timelines([now, plan], at(5))
    assert [p.state for p in line.periods] == ["present", "future"]


def test_change_sometime_in_a_month_leaves_both_possible() -> None:
    old = state("3.10", 0, status="historical", end=at(30), end_latest=at(60))
    new = state("3.12", 30, start_latest=at(60), precision="month")

    def seen(day: float) -> list[tuple[str, str]]:
        return sorted((f.value, f.certainty) for f in facts_at([old, new], at(day)))

    assert seen(29) == [("3.10", "definite")]
    assert seen(30) == seen(59.9) == [("3.10", "possible"), ("3.12", "possible")]
    assert seen(60) == [("3.12", "definite")]


def test_old_fact_may_itself_have_an_unclear_start() -> None:
    fact = state(start_latest=at(31), status="historical", end=at(10), end_latest=at(10))
    assert certainty(fact, at(5)) == "possible"
    assert certainty(fact, at(10)) is None


def test_disputed_is_marked_and_never_definite() -> None:
    [first, second] = facts_at([state("3.11", status="disputed"), state("3.10")], at(1))
    assert (first.value, first.disputed, first.certainty) == ("3.10", False, "definite")
    assert (second.value, second.disputed, second.certainty) == ("3.11", True, "possible")
    [line] = timelines([state(status="disputed")], at(1))
    assert line.periods[0].state == "disputed"


def test_denial_is_shown_as_a_denial() -> None:
    assert facts_at([state(negated=True)], at(1))[0].negated


def test_timeline_is_split_by_context_and_predicate() -> None:
    lines = timelines(
        [
            state(context={"Env": "prod "}),
            state(context={"env": "Prod"}, start=5),
            state(context={"env": "staging"}),
            state(predicate="runs_os"),
            state(),
        ],
        at(10),
    )
    assert [(line.predicate, len(line.periods)) for line in lines] == [
        ("runs_os", 1),
        ("uses_python_version", 1),
        ("uses_python_version", 2),
        ("uses_python_version", 1),
    ]


def test_timeline_is_in_order() -> None:
    [line] = timelines(CHAIN[::-1], at(15))
    assert [p.value for p in line.periods] == ["3.8", "3.10", "3.12"]
    assert [p.state for p in line.periods] == ["past", "present", "future"]


# --- Decay ---


@pytest.mark.parametrize(("day", "expected"), [(0, 0.8), (30, 0.4), (60, 0.2)])
def test_confidence_halves(day: float, expected: float) -> None:
    assert decayed(state(half_life_days=30), at(day)) == pytest.approx(expected)


def test_no_half_life_means_no_decay() -> None:
    assert decayed(state(), at(9999)) == 0.8


def test_confirmation_restarts_the_clock_but_not_before_it_happened() -> None:
    fact = state(half_life_days=30, last_confirmed=[at(0), at(30)])
    assert decayed(fact, at(60)) == pytest.approx(0.4)
    assert decayed(fact, at(29.999)) == pytest.approx(0.4, abs=0.001)
    assert decayed(fact, at(30)) == pytest.approx(0.8)


def test_asking_about_a_time_before_it_was_written_does_not_raise_confidence() -> None:
    assert decayed(state(half_life_days=30, last_confirmed=[at(50)]), at(5)) == 0.8


def test_decay_survives_extreme_ages() -> None:
    assert decayed(state(half_life_days=0.001), at(300000)) == 0


def test_finished_period_stops_ageing() -> None:
    fact = state(half_life_days=30, status="historical", end=at(30))
    assert timelines([fact], at(300))[0].periods[0].current_confidence == pytest.approx(0.4)


def test_stored_confidence_is_untouched() -> None:
    [found] = facts_at([state(half_life_days=30)], at(30))
    assert found.confidence == 0.8
    assert found.current_confidence == pytest.approx(0.4)
