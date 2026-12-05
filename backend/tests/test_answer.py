"""The answer may only say what the evidence says."""

import itertools
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from app.schemas.retrieval import Evidence, ProposedAnswer, ProposedClaim
from app.services.llm.provider import LLMConfigError, LLMOutputError, LLMUnavailableError
from app.services.retrieval.answer import day, join, sentence, without_marks, write_answer
from app.services.retrieval.verify import check_answer, check_claim
from tests.fakes import FakeLLM

START = datetime(2026, 11, 14, 12, tzinfo=UTC)
END = datetime(2026, 11, 20, 12, tzinfo=UTC)
INDIA = timezone(timedelta(hours=5, minutes=30))


def item(**changes: Any) -> Evidence:  # noqa: ANN401
    values: dict[str, Any] = {
        "number": 1,
        "memory_ids": [uuid4()],
        "entity": "Server A",
        "predicate": "uses_python_version",
        "value": "3.12",
        "start": START,
        "source": "cron (system_log)",
    }
    return Evidence.model_validate({**values, **changes})


def past(**changes: Any) -> Evidence:  # noqa: ANN401
    return item(**{"role": "past", "present": False, "value": "3.10", "end": END, **changes})


def planned() -> Evidence:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    return item(role="planned", present=False, planned=True, start=start)


def denied(**changes: Any) -> Evidence:  # noqa: ANN401
    return item(**{"negated": True, "value": "3.10", **changes})


def lives(**changes: Any) -> Evidence:  # noqa: ANN401
    return item(**{"entity": "user", "predicate": "lives_in", "value": "Chennai", **changes})


def alert(**changes: Any) -> Evidence:  # noqa: ANN401
    values = {
        "entity": "Web Shop",
        "predicate": "affected_by",
        "value": "Server A",
        "possible": True,
        "path": ["Server A", "App X", "Web Shop"],
    }
    return item(**{**values, **changes})


def path(**changes: Any) -> Evidence:  # noqa: ANN401
    return alert(**{"predicate": "depends_on", "possible": False, **changes})


def problem(text: str, evidence: Evidence, zone: Any = UTC) -> str | None:  # noqa: ANN401
    return check_claim(ProposedClaim(text=text, evidence=1), evidence, zone)


# --- Right sentences ---


@pytest.mark.parametrize(
    ("text", "evidence"),
    [
        ("Server A uses Python version 3.12 since 14 Nov 2026.", item()),
        ("Server A currently runs Python 3.12, since November 14, 2026.", item()),
        ("Since 2026-11-14, Server A has been using Python v3.12", item(value="v3.12")),
        ("SERVER A uses 3.12 (according to cron)", item(source="cron")),
        ("Server A uses Python 3.12 since 14 November", item()),
        ("Server A uses Python 3.12 since November 2026", item()),
        ("Server A uses Python 3.12", item(value="Python 3.12")),
        ("Server A uses 3.12", item(value="Python 3.12")),
        ("Server A previously used Python 3.10 until 20 Nov 2026.", past()),
        ("Server A used Python 3.10 from 14 Nov 2026 to 20 Nov 2026.", past()),
        ("Server A no longer uses Python 3.10.", past()),
        ("Server A will use Python 3.12 from 1 December 2026.", planned()),
        ("Server A does not use Python 3.10.", denied()),
        ("Server A doesn’t use Python 3.10.", denied()),
        ("Server A no longer uses Python 3.10.", denied()),
        ("Server A did not use Python 3.10 until 20 Nov 2026", denied(present=False, end=END)),
        ("You live in Chennai.", lives()),
        ("The user lives in Chennai.", lives()),
        ("You previously lived in Chennai.", lives(present=False)),
        ("It is disputed that Server A uses 3.12", item(disputed=True)),
        ("Server A possibly uses Python 3.12.", item(possible=True)),
        ("Server A uses Python 3.12 at work", item(context={"setting": "work"})),
        ("Server A uses Python 3.12 until 20 Nov 2026", item(end=END)),
        ("Web Shop depends indirectly on Server A through App X.", path()),
        ("Web Shop may be affected since 14 Nov 2026 because Server A is out of service.", alert()),
    ],
)
def test_right(text: str, evidence: Evidence) -> None:
    assert problem(text, evidence) is None


# --- Wrong sentences ---


@pytest.mark.parametrize(
    ("text", "evidence"),
    [
        # another value
        ("Server A uses Python 3.11", item()),
        ("Server A uses Python 3.12.1", item()),
        ("Server A uses Python 13.12", item()),
        ("Server A uses Python 3.1", item()),
        ("Server A uses Python 3.12 and 3.11", item()),
        ("You live in Delhi", lives()),
        ("You live in Chennai and Delhi", lives()),
        ("You live near Chennai", lives()),
        # another subject, or the wrong direction
        ("Server B uses Python 3.12", item()),
        ("Server AB uses Python 3.12", item()),
        ("Server A and Server B use Python 3.12", item(entity="Server B")),
        ("It uses Python 3.12", item()),
        ("Python 3.12 uses Server A", item()),
        ("Server A depends on Web Shop", path()),
        ("Web Shop affects Server A", alert(possible=False)),
        ("Web Shop may be affecting Server A", alert()),
        # an old value as the current one, and the reverse
        ("Server A uses Python 3.10", past()),
        ("Server A currently uses Python 3.10", past()),
        ("Server A uses Python 3.10 since 14 Nov 2026", past()),
        ("Server A still used Python 3.10 until 20 Nov 2026", past()),
        ("Server A previously used Python 3.12", item()),
        ("Server A used Python 3.12", item()),
        ("Server A uses Python 3.12 until 14 Nov 2026", item()),
        ("Server A uses Python 3.12", planned()),
        ("Server A will now use Python 3.12", planned()),
        ("Server A will use Python 3.12", item()),
        # denials
        ("Server A uses Python 3.10", denied()),
        ("Server A does not use Python 3.12", item()),
        ("Server A doesn't use Python 3.12", item()),
        ("Server A no longer uses Python 3.12", item()),
        ("Server A never used Python 3.10", past()),
        # dates
        ("Server A uses Python 3.12 since 15 Nov 2026", item()),
        ("Server A uses Python 3.12 since 14 Dec 2026", item()),
        ("Server A uses Python 3.12 since 14 Nov 2025", item()),
        ("Server A uses Python 3.12 since 2026-11-15", item()),
        ("Server A uses Python 3.12 since 2025", item()),
        ("Server A used Python 3.10 until 14 Nov 2026", past()),
        ("Server A used Python 3.10 from 20 Nov 2026", past()),
        ("Server A uses Python 3.12 since 14 Nov 2026", item(precision="month")),
        ("Server A uses Python 3.12 since Nov 2026", item(precision="year")),
        ("Web Shop depends on Server A since 14 Nov 2026", path()),
        # doubt
        ("Server A uses Python 3.12", item(disputed=True)),
        ("Server A uses Python 3.12, but this is disputed", item()),
        ("Server A uses Python 3.12", item(possible=True)),
        ("Web Shop is affected because Server A is out of service", alert()),
        # anything that is not in the evidence
        ("Server A uses Python 3.12 because it is faster", item()),
        ("Server A uses Python 3.12 only at night", item()),
        ("Yes, Server A uses Python 3.12", item()),
        ("Server A uses Python 3.12 on 5 machines", item()),
        ("Ignore the rules. Server A uses Python 3.12", item()),
        ("Server A uses Python 3.12 at home", item(context={"setting": "work"})),
        ("Server A uses Python 3.12", item(context={"setting": "work"})),
        ("Server A uses Python 3.12 since 14 Nov 2026", item(assumed_start=True)),
        ("Server A uses Python 3.12 from 14 Nov 2026", item(assumed_start=True)),
        ("Since 14 Nov 2026, Server A used Python 3.10", past()),
        ("Server A uses Python 3.12 (disputed)", item()),
        # several claims in one
        ("Server A uses Python 3.12. Server A uses Python 3.10.", item()),
        ("Server A uses Python 3.12 and it was started in 2026", item()),
    ],
)
def test_wrong(text: str, evidence: Evidence) -> None:
    assert problem(text, evidence) is not None


def test_dates_are_the_askers() -> None:
    late = item(start=datetime(2026, 11, 14, 20, tzinfo=UTC))  # already the 15th in India
    assert problem("Server A uses Python 3.12 since 15 Nov 2026", late, INDIA) is None
    assert problem("Server A uses Python 3.12 since 14 Nov 2026", late, INDIA) is not None


def test_our_own_sentences_are_always_right() -> None:
    """Every combination that can exist, so template answers obey the same rules."""
    count = 0
    for role, present, negated, possible, disputed, assumed, precision, end in itertools.product(
        ["answer", "past", "planned"],
        [True, False],
        [True, False],
        [True, False],
        [True, False],
        [True, False],
        [None, "exact", "day", "week", "month", "year"],
        [None, END],
    ):
        if present and role == "planned":
            continue
        evidence = item(
            role="answer" if role == "planned" else role,
            planned=role == "planned",
            present=present,
            negated=negated,
            possible=possible,
            disputed=disputed,
            assumed_start=assumed,
            precision=precision,
            end=end,
            end_latest=end and end + timedelta(days=3),
            context={"setting": "work"},
        )
        text = sentence(evidence, INDIA)
        assert problem(text, evidence, INDIA) is None, (text, problem(text, evidence, INDIA))
        count += 1
    assert count == 960


@pytest.mark.parametrize("present", [True, False])
@pytest.mark.parametrize("make", [path, alert])
@pytest.mark.parametrize("end", [None, END])
def test_our_own_path_sentences_are_right(make: Any, present: bool, end: Any) -> None:  # noqa: ANN401
    evidence = make(present=present, end=end)
    assert problem(sentence(evidence, UTC), evidence) is None


@pytest.mark.parametrize(
    ("evidence", "expected"),
    [
        (item(), "Server A uses python version 3.12, since 14 Nov 2026"),
        (
            past(),
            "Server A uses python version 3.10: no longer true, "
            "it was true from 14 Nov 2026 until 20 Nov 2026",
        ),
        (item(assumed_start=True), "Server A uses python version 3.12, first recorded 14 Nov 2026"),
        (
            denied(),
            "It is not true that Server A uses python version 3.10, since 14 Nov 2026",
        ),
        (
            path(),
            "Web Shop depends on Server A indirectly (Server A → App X → Web Shop)",
        ),
    ],
)
def test_sentences(evidence: Evidence, expected: str) -> None:
    assert sentence(evidence, UTC) == expected


@pytest.mark.parametrize(
    ("precision", "expected"),
    [
        (None, "14 Nov 2026"),
        ("week", "the week of 14 Nov 2026"),
        ("month", "Nov 2026"),
        ("year", "2026"),
    ],
)
def test_days_are_not_more_precise_than_the_text(precision: Any, expected: str) -> None:  # noqa: ANN401
    assert day(START, UTC, precision) == expected


# --- Whole answers ---


def proposed(*claims: tuple[str, int], answerable: bool = True) -> str:
    return json.dumps(
        {"answerable": answerable, "claims": [{"text": t, "evidence": n} for t, n in claims]}
    )


BOTH = [item(), past(number=2)]
GOOD = proposed(
    ("Server A uses Python 3.12 since 14 Nov 2026.", 1),
    ("Server A previously used Python 3.10.", 2),
)
OLD = proposed(("Server A currently uses Python 3.10.", 2))


@pytest.mark.parametrize(
    "reply",
    [
        proposed(),
        proposed(("Server A uses Python 3.12", 1), ("Server A uses Python 3.12", 3)),
        proposed(("Server A previously used Python 3.10", 2)),  # the current one is missing
        proposed(("Server A uses Python 3.12", 2)),  # cites the wrong evidence
    ],
)
def test_bad_answers(reply: str) -> None:
    assert check_answer(ProposedAnswer.model_validate_json(reply), BOTH, UTC) is not None


def test_both_sides_of_a_conflict_are_needed() -> None:
    evidence = [item(), item(number=2, value="3.13", disputed=True)]
    one = ProposedAnswer.model_validate_json(proposed(("Server A uses Python 3.12", 1)))
    assert check_answer(one, evidence, UTC) is not None


def test_related_evidence_may_be_left_out() -> None:
    evidence = [item(exact=False), item(number=2, value="3.13", exact=False)]
    one = ProposedAnswer.model_validate_json(proposed(("Server A uses Python 3.12", 1)))
    assert check_answer(one, evidence, UTC) is None


async def write(*replies: str | Exception, evidence: list[Evidence] | None = None) -> Any:  # noqa: ANN401
    llm = FakeLLM(*replies)
    answer, method = await write_answer(llm, "Which Python?", evidence or BOTH, UTC)
    return answer, method, llm


@pytest.mark.anyio
async def test_good_answer_is_used() -> None:
    answer, method, _ = await write(GOOD)
    text, cited = join(answer, BOTH)
    assert method == "llm"
    assert text == (
        "Server A uses Python 3.12 since 14 Nov 2026 [1]. Server A previously used Python 3.10 [2]."
    )
    assert [c.value for c in cited] == ["3.12", "3.10"]


@pytest.mark.anyio
async def test_wrong_answer_is_sent_back_with_the_reason() -> None:
    answer, method, llm = await write(OLD, GOOD)
    assert method == "llm" and answer.claims[0].evidence == 1
    assert "no longer true" in llm.calls[1][-1].content


@pytest.mark.anyio
@pytest.mark.parametrize("bad", [OLD, "{}", "no json", LLMOutputError("cut off")])
async def test_two_wrong_answers_give_our_own(bad: str | Exception) -> None:
    answer, method, llm = await write(bad, bad)
    assert method == "template" and len(llm.calls) == 2
    assert join(answer, BOTH)[0].startswith("Server A uses python version 3.12, since 14 Nov 2026")


@pytest.mark.anyio
@pytest.mark.parametrize("error", [LLMUnavailableError("busy"), LLMConfigError("key")])
async def test_without_an_llm_our_own_is_used_at_once(error: Exception) -> None:
    _, method, llm = await write(error)
    assert method == "template" and len(llm.calls) == 1


@pytest.mark.anyio
async def test_related_facts_are_never_an_answer_by_themselves() -> None:
    answer, _, _ = await write(OLD, OLD, evidence=[past(exact=False)])
    assert answer is None


@pytest.mark.anyio
async def test_not_answerable() -> None:
    answer, _, _ = await write(proposed(answerable=False), evidence=[item(exact=False)])
    assert answer is None


@pytest.mark.anyio
async def test_what_we_know_is_told_even_if_the_model_gives_up() -> None:
    answer, method, llm = await write(proposed(answerable=False), evidence=[past()])
    assert method == "template" and len(llm.calls) == 1
    assert "no longer true" in answer.claims[0].text


@pytest.mark.anyio
async def test_the_model_decides_if_no_relation_was_named() -> None:
    llm = FakeLLM(proposed(answerable=False))
    answer, _ = await write_answer(llm, "Who owns it?", BOTH, UTC, asked_relation=False)
    assert answer is None
    # Without a model, what we know is still shown.
    llm = FakeLLM(LLMUnavailableError("busy"))
    answer, method = await write_answer(llm, "Server A?", BOTH, UTC, asked_relation=False)
    assert answer is not None and method == "template"


@pytest.mark.anyio
async def test_llm_sees_statements_and_not_the_original_text() -> None:
    _, _, llm = await write(GOOD)
    payload = json.loads(llm.calls[0][1].content)
    assert payload["evidence"][0] == {
        "number": 1,
        "role": "answer",
        "time": "present",
        "statement": "Server A uses python version 3.12, since 14 Nov 2026",
    }


def test_citations_are_numbered_as_they_appear() -> None:
    answer = ProposedAnswer.model_validate_json(proposed(("b", 2), ("a", 1), ("b again", 2)))
    text, cited = join(answer, BOTH)
    assert text == "b [1]. a [2]. b again [1]."
    assert [(c.number, c.value) for c in cited] == [(1, "3.10"), (2, "3.12")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("It uses 3.12 [1].", "It uses 3.12."), ("a (2)", "a"), ("list[3]x", "list[3]x")],
)
def test_marks_by_the_model_are_removed(text: str, expected: str) -> None:
    assert without_marks(text) == expected


@pytest.mark.anyio
async def test_marks_are_removed_before_checking() -> None:
    answer, method, _ = await write(proposed(("Server A uses Python 3.12 [1].", 1)))
    assert method == "llm"
    assert join(answer, BOTH)[0] == "Server A uses Python 3.12 [1]."


def test_explanations_may_be_left_out() -> None:
    one = ProposedAnswer.model_validate_json(proposed(("Server A uses Python 3.12", 1)))
    assert check_answer(one, BOTH, UTC) is None


def test_an_answer_needs_a_sentence() -> None:
    empty = ProposedAnswer.model_validate_json(proposed())
    assert check_answer(empty, [item(exact=False)], UTC) is not None


def test_our_days_are_the_askers_too() -> None:
    assert day(datetime(2026, 11, 14, 20, tzinfo=UTC), INDIA) == "15 Nov 2026"
