"""What an answer may use, without a database."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.schemas.retrieval import Evidence, Moment, RetrievalLimits
from app.schemas.temporal import FactState
from app.services.dependencies.logic import end_facts, retirements
from app.services.retrieval.select import (
    Hit,
    Question,
    Selection,
    during,
    same_setting,
    score,
    select,
)
from tests.test_temporal_logic import at, state

LIMITS = RetrievalLimits()
PYTHON = "uses_python_version"
SINGLE = {PYTHON, "has_status"}


def instant(day: float, *, now: bool = False) -> Moment:
    return Moment(start=at(day), end=at(day), is_now=now)


def choose(facts: list[FactState], **changes: Any) -> Selection:  # noqa: ANN401
    hits: dict[UUID, Hit] = changes.pop("hits", {})
    limits = changes.pop("limits", LIMITS)
    values = {
        "moment": instant(40, now=True),
        "now": at(40),
        "kind": "value",
        "predicates": {PYTHON},
    }
    question = Question(**{**values, **changes})
    return select([("Server A", f) for f in facts], question, hits, SINGLE, limits)


def short(found: Selection) -> list[tuple[str, str]]:
    return [(e.value, e.role) for e in found.evidence]


def chain() -> list[FactState]:
    a, b, c = uuid4(), uuid4(), uuid4()
    return [
        state("3.8", 0, end=at(10), replaced_by=[b], memory_id=a),
        state("3.10", 10, end=at(20), replaced_by=[c], memory_id=b),
        state("3.12", 20, memory_id=c),
    ]


# --- During a period ---


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (0, 5, None),  # ends as the fact begins
        (0, 6, "definite"),
        (6, 7, "definite"),
        (9, 30, "definite"),
        (10, 30, None),  # an end is not part of the fact
    ],
)
def test_during(start: float, end: float, expected: str | None) -> None:
    assert during(state(start=5, end=at(10)), Moment(start=at(start), end=at(end))) == expected


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [(0, 5, None), (0, 8, "possible"), (0, 9, "definite"), (15, 17, "possible"), (18, 20, None)],
)
def test_during_with_uncertain_ends(start: float, end: float, expected: str | None) -> None:
    fact = state(start=5, start_latest=at(8), end=at(15), end_latest=at(18))
    assert during(fact, Moment(start=at(start), end=at(end))) == expected


def test_fact_that_was_never_true() -> None:
    fact = state(start=5, end=at(5))
    assert during(fact, Moment(start=at(0), end=at(9))) is None


def test_instant_is_the_same_as_as_of() -> None:
    assert during(state(start=5, end=at(10)), instant(5)) == "definite"
    assert during(state(start=5, end=at(10)), instant(10)) is None


# --- Values ---


def test_current_value_comes_with_the_one_before() -> None:
    assert short(choose(chain())) == [("3.12", "answer"), ("3.10", "past")]


def test_evidence_is_numbered_from_one() -> None:
    assert [e.number for e in choose(chain()).evidence] == [1, 2]


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (5, [("3.8", "answer")]),
        (15, [("3.10", "answer"), ("3.8", "past")]),
        (20, [("3.12", "answer"), ("3.10", "past")]),
    ],
)
def test_historical_value(day: float, expected: list[tuple[str, str]]) -> None:
    found = choose(chain(), moment=instant(day))
    assert short(found) == expected
    assert [e.present for e in found.evidence if e.value == "3.12"] in ([], [True])
    assert not any(e.present for e in found.evidence if e.value != "3.12")


def test_period_has_every_value_of_that_time() -> None:
    found = choose(chain(), moment=Moment(start=at(15), end=at(25)))
    assert sorted(short(found)) == [("3.10", "answer"), ("3.12", "answer"), ("3.8", "past")]


def test_planned_change_is_shown_only_for_now() -> None:
    later = uuid4()
    facts = [state("3.12", 20, end=at(50), replaced_by=[later])]
    facts.append(state("3.14", 50, memory_id=later))
    assert short(choose(facts)) == [("3.12", "answer"), ("3.14", "planned")]
    assert short(choose(facts, moment=instant(30))) == [("3.12", "answer")]


def test_possible_and_disputed_are_marked() -> None:
    facts = [state("3.12", 30, start_latest=at(50)), state("3.13", 35, status="disputed")]
    by_value = {e.value: e for e in choose(facts).evidence}
    assert (by_value["3.12"].possible, by_value["3.12"].disputed) == (True, False)
    assert (by_value["3.13"].possible, by_value["3.13"].disputed) == (False, True)


def test_disputed_comes_last() -> None:
    doubt = state("3.13", 35, status="disputed")
    found = choose([doubt, state()], hits={doubt.memory_id: Hit(0.9, 1, 1)})
    assert [e.value for e in found.evidence] == ["3.10", "3.13"]


def test_ended_value_is_the_last_known() -> None:
    facts = chain()
    facts[2] = facts[2].model_copy(update={"end": at(30)})
    assert short(choose(facts)) == [("3.12", "past")]


def test_retired_entity_says_why() -> None:
    facts = [*chain(), state("decommissioned", 30, predicate="has_status")]
    found = choose(end_facts(facts, retirements(facts, "server")))
    assert short(found) == [("3.12", "past"), ("decommissioned", "past")]
    assert found.evidence[0].ended_by == found.evidence[1].memory_ids[0]
    assert (found.evidence[0].present, found.evidence[1].present) == (False, True)


def test_disputed_fact_is_never_the_last_known() -> None:
    assert choose([state("3.9", 0, status="disputed", end=at(10))]).evidence == []


def test_future_fact_does_not_explain_the_past() -> None:
    assert choose(chain()[2:], moment=instant(5)).evidence == []


def test_absorbed_fact_is_not_history() -> None:
    now_value = state("3.12", 20)
    empty = state("3.11", 20, end=at(20), replaced_by=[now_value.memory_id])
    # It began and ended at the same moment, so it was only ever a step on the way.
    assert ("3.11", "answer") not in short(choose([empty, now_value]))


# --- Relations ---


def test_other_relations_are_left_out() -> None:
    other = state("10.0.0.1", predicate="has_ip_address")
    hits = {other.memory_id: Hit(0.99, 1, 1)}
    assert short(choose([*chain(), other], hits=hits))[0] == ("3.12", "answer")
    assert len(choose([*chain(), other], hits=hits).evidence) == 2


@pytest.mark.parametrize(
    ("hit", "found"),
    [
        (Hit(0.29, 1), False),
        (Hit(0.30, 1), True),
        (Hit(0.0, None, 1), True),
        (None, False),
    ],
)
def test_related_facts_need_to_match_the_question(hit: Hit | None, found: bool) -> None:
    other = state("Python 3.12", predicate="uses_technology")
    result = choose([other], hits={other.memory_id: hit} if hit else {}, predicates={"unknown"})
    assert bool(result.evidence) == found
    assert not any(e.exact for e in result.evidence)


def test_open_question_shows_everything() -> None:
    facts = [state(), state("running", predicate="has_status")]
    assert len(choose(facts, predicates=set(), open=True).evidence) == 2


# --- Context ---


def languages() -> list[FactState]:
    return [
        state("Go", context={}),
        state("Python", context={"setting": "college"}),
        state("JS", context={"setting": "freelance"}),
    ]


def test_specific_context_wins() -> None:
    found = choose(languages(), context={"place": "College"})
    assert (short(found), found.context_fallback) == ([("Python", "answer")], False)


def test_general_fact_is_the_fallback() -> None:
    found = choose(languages(), context={"setting": "home"})
    assert (short(found), found.context_fallback) == ([("Go", "answer")], True)


def test_other_contexts_never_answer() -> None:
    assert choose(languages()[1:], context={"setting": "home"}).evidence == []


def test_no_context_shows_all_of_them() -> None:
    found = choose(languages())
    assert len(found.evidence) == 3 and not found.context_fallback


def test_multi_valued_general_facts_stay() -> None:
    facts = [f.model_copy(update={"predicate": "likes"}) for f in languages()]
    found = choose(facts, predicates={"likes"}, context={"setting": "college"})
    assert {e.value for e in found.evidence} == {"Go", "Python"}
    assert not found.context_fallback


@pytest.mark.parametrize(
    ("known", "said", "same"),
    [
        ("freelance", "freelance work", True),
        ("office", "the office", True),
        ("The Office", "office", True),
        ("work", "freelance work", False),
        ("home", "home office", False),
        ("college", "university", False),
        ("production", "staging", False),
        ("?", "work", False),
    ],
)
def test_same_setting(known: str, said: str, same: bool) -> None:
    assert same_setting(known, said) == same


# --- History ---


def test_history_is_in_order() -> None:
    found = choose(chain()[::-1], kind="history")
    assert short(found) == [("3.8", "answer"), ("3.10", "answer"), ("3.12", "answer")]
    assert [e.present for e in found.evidence] == [False, False, True]


def test_long_history_keeps_the_latest() -> None:
    facts = [state(str(day), day, end=at(day + 1)) for day in range(30)]
    found = choose(facts, kind="history", limits=RetrievalLimits(max_facts=2))
    assert [e.value for e in found.evidence] == ["26", "27", "28", "29"]
    assert found.cut


# --- Ranking ---


def rate(**changes: Any) -> float:  # noqa: ANN401
    hit = changes.pop("hit", Hit(0.5, 5, 5))
    exact = changes.pop("exact", False)
    trust = changes.pop("trust", 0.5)
    fact = state(**changes)
    return score(fact, hit, exact=exact, trust=trust, now=at(40), limits=LIMITS)


@pytest.mark.parametrize(
    "better",
    [
        {"hit": Hit(0.5, 1, 5)},
        {"hit": Hit(0.5, 5, 1)},
        {"exact": True},
        {"trust": 0.9},
        {"confidence": 0.9},
        {"start": 30},
    ],
)
def test_what_makes_a_fact_rank_higher(better: dict[str, Any]) -> None:
    assert rate(**better) > rate()


def test_both_lists_beat_one() -> None:
    assert rate(hit=Hit(0.5, 3, 3)) > rate(hit=Hit(0.9, 1, None))


def test_fading_fact_ranks_lower() -> None:
    assert rate(half_life_days=10) < rate()


def test_long_list_is_cut_and_says_so() -> None:
    facts = [state(str(n), predicate="likes") for n in range(9)]
    best = facts[8]
    found = choose(facts, predicates={"likes"}, hits={best.memory_id: Hit(0.9, 1, 1)})
    assert len(found.evidence) == 8 and found.cut
    assert found.evidence[0].memory_ids == [best.memory_id]
    assert not choose(facts[:8], predicates={"likes"}).cut


def test_evidence_carries_its_origin() -> None:
    [item] = choose([state(trust=0.9, source="cron (system_log)")]).evidence
    assert isinstance(item, Evidence)
    assert (item.trust, item.source, item.entity) == (0.9, "cron (system_log)", "Server A")
    assert item.start == at(0) and item.start + timedelta(days=40) == at(40)


def test_future_answer_is_planned() -> None:
    [item] = choose([state("3.14", 60)], moment=instant(70)).evidence
    assert (item.role, item.planned, item.present) == ("answer", True, False)
    assert not any(e.planned for e in choose(chain()).evidence)


def test_overlap_of_two_uncertain_ends_is_only_possible() -> None:
    # It began on day 5 to 9 and ended on day 8 to 12, so it may have lasted no time at all.
    fact = state(start=5, start_latest=at(9), end=at(8), end_latest=at(12))
    assert during(fact, Moment(start=at(0), end=at(20))) == "possible"


def test_disputed_plan_is_not_shown_as_a_plan() -> None:
    facts = [state("3.12", 20), state("3.14", 50, status="disputed")]
    assert short(choose(facts)) == [("3.12", "answer")]


def test_disputed_fact_is_not_the_previous_one() -> None:
    new = state("3.12", 20)
    old = state("3.11", 10, end=at(20), status="disputed", replaced_by=[new.memory_id])
    assert short(choose([old, new])) == [("3.12", "answer")]


def test_no_answer_is_not_a_fallback() -> None:
    assert not choose([], context={"setting": "home"}).context_fallback
    ended = state("Go", 0, end=at(10))
    assert not choose([ended], context={"setting": "home"}).context_fallback


def test_history_says_why_it_ended() -> None:
    facts = [*chain(), state("decommissioned", 30, predicate="has_status")]
    found = choose(end_facts(facts, retirements(facts, "server")), kind="history")
    assert short(found)[-1] == ("decommissioned", "past")


def test_open_question_is_answered_by_everything() -> None:
    assert all(e.exact for e in choose([state()], predicates=set(), open=True).evidence)


def test_history_leaves_out_what_was_never_true() -> None:
    facts = [state("3.11", 5, end=at(5)), state("3.12", 5)]
    assert short(choose(facts, kind="history")) == [("3.12", "answer")]


def test_explanations_have_a_fixed_order() -> None:
    plan = uuid4()
    facts = [*chain()[:2], state("3.12", 20, memory_id=uuid4())]
    facts[1] = facts[1].model_copy(update={"replaced_by": [facts[2].memory_id]})
    facts[2] = facts[2].model_copy(update={"end": at(50), "replaced_by": [plan]})
    facts.append(state("3.14", 50, memory_id=plan))
    expected = [("3.12", "answer"), ("3.10", "past"), ("3.14", "planned")]
    assert short(choose(facts)) == short(choose(facts[::-1])) == expected
