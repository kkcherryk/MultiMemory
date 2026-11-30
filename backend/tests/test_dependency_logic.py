import itertools
import random
from uuid import UUID, uuid4

import pytest

import app.services.dependencies.logic as logic
from app.schemas.temporal import FactState
from app.services.dependencies.logic import (
    Dependency,
    Window,
    end_facts,
    is_retired,
    merge,
    retirements,
    spread,
    without,
)
from app.services.temporal.logic import facts_at
from tests.test_temporal_logic import at, state


def window(start: float, end: float | None = None) -> Window:
    return Window(at(start), None if end is None else at(end))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("decommissioned", True),
        ("Permanently Deleted", True),
        ("terminated", True),
        ("stopped", False),
        ("offline", False),
        ("not decommissioned", False),
        ("scheduled to be decommissioned", False),
        ("being retired", False),
        ("undeleted", False),
    ],
)
def test_is_retired(value: str, expected: bool) -> None:
    assert is_retired(value) == expected


def status(value: str = "decommissioned", day: float = 20, **changes: object) -> FactState:
    return state(value, day, **{"predicate": "has_status", **changes})


def test_accepted_status_retires() -> None:
    [found] = retirements([status(), state()], "server")
    assert found.window == window(20)


@pytest.mark.parametrize(
    "fact",
    [
        status("running"),
        status(negated=True),
        status(context={"env": "staging"}),
        status(status="disputed"),
        status(trusted=False),
        status(predicate="has_note"),
        status(status="historical", end=at(20)),
    ],
)
def test_what_does_not_retire(fact: FactState) -> None:
    assert retirements([fact], "server") == []


@pytest.mark.parametrize(
    ("text", "assumed", "counts"),
    [
        ("Server A is scheduled to be decommissioned", True, False),
        ("Server A will be retired. App X is fine.", True, False),
        ("Server A was decommissioned. App X is not ready.", True, True),
        ("Server A is scheduled to be decommissioned on 10 December", False, True),
    ],
)
def test_an_undated_plan_retires_nothing(text: str, assumed: bool, counts: bool) -> None:
    found = retirements([status(raw_text=text, assumed=assumed)], "server")
    assert bool(found) == counts


def test_people_are_never_retired() -> None:
    assert retirements([status("deleted")], "person") == []


def seen(facts: list[FactState], day: float) -> list[tuple[str, str]]:
    retired = retirements(facts, "server")
    found = facts_at(end_facts(facts, retired), at(day))
    return [(f.value, f.certainty) for f in found if f.predicate != "has_status"]


def test_facts_end_with_the_entity() -> None:
    facts = [state("3.12"), status()]
    assert seen(facts, 19.9) == [("3.12", "definite")]
    assert seen(facts, 20) == []
    assert facts[0].end is None  # the stored fact is untouched


def test_status_itself_stays() -> None:
    retired = retirements([status()], "server")
    [found] = facts_at(end_facts([status()], retired), at(30))
    assert (found.value, found.disputed) == ("decommissioned", False)


def test_fact_that_ended_at_the_same_moment_was_replaced_not_retired() -> None:
    old = state("3.8", 0, status="historical", end=at(20), replaced_by=[uuid4()])
    assert end_facts([old], retirements([status()], "server")) == [old]


def test_fact_that_starts_when_the_retirement_ends_is_untouched() -> None:
    new = state("3.13", 25)
    over = status(status="historical", end=at(25))
    assert end_facts([new], retirements([over], "server")) == [new]


def test_already_ended_facts_keep_their_end() -> None:
    old = state("3.8", 0, status="historical", end=at(10))
    assert end_facts([old], retirements([status()], "server")) == [old]


def test_undated_retirement_is_possible() -> None:
    facts = [state("3.12"), status(start_latest=at(50))]
    assert seen(facts, 30) == [("3.12", "possible")]
    assert seen(facts, 50) == []


def test_facts_return_when_the_retirement_ends() -> None:
    facts = [state("3.12"), status(status="historical", end=at(25))]
    assert seen(facts, 22) == []
    assert seen(facts, 25) == [("3.12", "definite")]


def test_news_about_a_retired_entity_is_disputed() -> None:
    facts = [state("3.13", 22), status(status="historical", end=at(25))]
    [found] = facts_at(end_facts(facts, retirements(facts, "server"))[:1], at(23))
    assert (found.value, found.disputed) == ("3.13", True)
    assert seen(facts, 25) == [("3.13", "definite")]


def test_news_after_the_retirement_is_normal() -> None:
    assert seen([state("3.13", 30), status(status="historical", end=at(25))], 31) == [
        ("3.13", "definite")
    ]


def test_future_retirement() -> None:
    facts = [state("3.12"), status(day=60)]
    assert seen(facts, 59) == [("3.12", "definite")]


# --- Windows ---


def test_merge_windows() -> None:
    assert merge([window(5, 9), window(0, 3), window(3, 4), window(8)]) == [
        window(0, 4),
        window(5),
    ]


def test_without() -> None:
    assert without(window(0), [window(5, 8)]) == [window(0, 5), window(8)]
    assert without(window(0, 10), [window(0)]) == []
    assert without(window(0, 3), [window(5)]) == [window(0, 3)]


# --- Spreading ---

A, B, C, D, E = (UUID(int=number) for number in range(1, 6))


def edge(dependent: UUID, target: UUID, *windows: Window) -> Dependency:
    return Dependency(uuid4(), dependent, target, windows or (window(0),))


def reach(edges: list[Dependency], root: UUID = A) -> dict[UUID, list[UUID]]:
    return {item.entity_id: item.path for item in spread(root, window(20), edges)[0]}


def test_chain() -> None:
    edges = [edge(B, A), edge(C, B)]
    assert reach(edges) == {B: [A, B], C: [A, B, C]}
    found, _ = spread(A, window(20), edges)
    assert found[1].memory_ids == [edges[0].memory_id, edges[1].memory_id]


def test_diamond_reports_each_entity_once_by_the_shortest_path() -> None:
    edges = [edge(B, A), edge(C, A), edge(D, B), edge(D, C), edge(E, D), edge(E, A)]
    assert reach(edges) == {B: [A, B], C: [A, C], D: [A, B, D], E: [A, E]}


@pytest.mark.parametrize(
    "edges",
    [
        [edge(A, A)],
        [edge(A, B), edge(B, A)],
        [edge(B, A), edge(C, B), edge(A, C)],
        [edge(B, A), edge(C, B), edge(B, C)],
    ],
)
def test_loops_end(edges: list[Dependency]) -> None:
    assert A not in reach(edges)


def test_wrong_direction_is_not_affected() -> None:
    assert reach([edge(A, B)]) == {}


def test_dependency_that_ended_before_is_not_affected() -> None:
    assert reach([edge(B, A, window(0, 20))]) == {}
    assert reach([edge(B, A, window(0, 21))]) == {B: [A, B]}


def test_chain_must_exist_at_one_time() -> None:
    # B depended on A until day 25, and C depends on B only from day 26.
    assert reach([edge(B, A, window(0, 25)), edge(C, B, window(26))]) == {B: [A, B]}


def test_second_path_adds_time() -> None:
    edges = [
        edge(B, A, window(0, 22)),
        edge(C, A),
        edge(B, C, window(24)),
        edge(D, B, window(26)),
    ]
    found = {item.entity_id: item for item in spread(A, window(20), edges)[0]}
    assert found[B].windows == [window(20, 22), window(24)]
    assert found[D].windows == [window(26)]


def test_long_list_is_cut_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logic, "MAX_AFFECTED", 3)
    found, cut = spread(A, window(20), [edge(uuid4(), A) for _ in range(5)])
    assert (len(found), cut) == (3, True)
    assert spread(A, window(20), [edge(uuid4(), A) for _ in range(3)])[1] is False


def by_hand(edges: list[Dependency], day: float) -> set[UUID]:
    """The same answer calculated in the dullest possible way, for one moment."""
    reached = {A}
    for _ in range(10):
        for e in edges:
            alive = any(w.start <= at(day) and (not w.end or at(day) < w.end) for w in e.windows)
            if alive and e.target in reached:
                reached.add(e.dependent)
    return reached - {A}


def test_random_graphs_with_loops_match_a_simple_calculation() -> None:
    rng = random.Random(3)
    pairs = list(itertools.permutations([A, B, C, D, E], 2))
    for _ in range(300):
        edges = []
        for dependent, target in rng.sample(pairs, rng.randint(1, 12)):
            start = rng.randint(0, 40)
            end = rng.choice([None, start + rng.randint(1, 20)])
            edges.append(edge(dependent, target, window(start, end)))
        found, _ = spread(A, window(20), edges)
        for day in range(20, 65):
            during = {
                item.entity_id
                for item in found
                if any(w.start <= at(day) and (not w.end or at(day) < w.end) for w in item.windows)
            }
            assert during == by_hand(edges, day)
