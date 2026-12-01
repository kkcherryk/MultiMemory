"""The harness itself. A wrong ruler would be worse than no ruler."""

import json
import math
from collections import Counter
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.schemas.llm import ChatMessage
from app.schemas.retrieval import QueryAnswer
from app.services.llm.provider import LLMError, LLMOutputError, LLMUnavailableError
from harness import replies as replies_module
from harness.data import Input, Question, Scenario, fingerprint, load, parse, problems
from harness.replies import Meter, MissingReplyError, QuotaReachedError, SavedReplies
from harness.report import accuracy, detection, duplicates, write_report
from harness.run import PROVIDERS, Results, run_all
from harness.score import Rate, compare, is_correct
from harness.systems import Answer, MultiMemory, Rag, Told, values_of
from tests.fakes import FakeEmbedder, FakeLLM, fact, reply

# The test set was frozen before any system was run on it. Do not update this after a run.
FROZEN = "06b02641d7def44e9a12b123b8f67be9af08527971df84aab6e3b2e36e7607b7"
FROZEN_LONG = "b7794c48f04240319138be4982021186bc4b53ed08d2f12331a52862a17d4f0e"


# --- The data ---


def test_the_data_is_sound() -> None:
    scenarios = load()
    splits = Counter(s.split for s in scenarios)
    assert splits == {"dev": 20, "test": 40, "long": 6}
    for split in ("dev", "test"):
        assert len({s.category for s in load(split)}) == 9


def test_the_test_set_is_frozen() -> None:
    assert fingerprint(load()) == FROZEN
    assert fingerprint(load(), "long") == FROZEN_LONG


def test_long_histories_are_long() -> None:
    for scenario in load("long"):
        assert len(scenario.inputs) >= 23 and len(scenario.questions) == 10


@pytest.mark.parametrize(
    ("script", "data"), [("write_scenarios", "scenarios"), ("write_long", "long")]
)
def test_the_json_is_what_the_script_writes(script: str, data: str) -> None:
    import importlib.util

    folder = Path(__file__).parents[1] / "datasets"
    spec = importlib.util.spec_from_file_location(script, folder / f"{script}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stored = json.loads((folder / f"{data}.json").read_text(encoding="utf-8"))
    assert stored == json.loads(json.dumps(module.SCENARIOS))


def make(**changes: Any) -> Scenario:  # noqa: ANN401
    item = {
        "text": "Server A uses Python 3.10",
        "at": "2026-02-01T12:00:00Z",
        "source_type": "system_log",
        "source_name": "monitor",
        "context": {},
        "contradicts": False,
        "repeats": False,
    }
    newer = {
        **item,
        "text": "Server A was migrated to Python 3.12",
        "at": "2026-05-01T12:00:00Z",
        "contradicts": True,
    }
    ask = {
        "kind": "current",
        "text": "Which Python does Server A use?",
        "at": "2026-11-30T12:00:00Z",
        "expected": [["3.12"]],
        "wrong": ["3.10"],
    }
    values: dict[str, Any] = {
        "id": "x",
        "category": "supersession",
        "split": "dev",
        "inputs": [item, newer],
        "questions": [ask],
    }
    for key, change in changes.items():
        if key in ("first", "second"):
            values["inputs"][key == "second"].update(change)
        elif key == "question":
            ask.update(change)
        else:
            values[key] = change
    return Scenario.model_validate(values)


def test_good_scenario() -> None:
    assert problems([make()]) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"first": {"contradicts": True}}, "first input"),
        ({"first": {"repeats": True}}, "first input"),
        ({"second": {"repeats": True}}, "both contradicts and repeats"),
        ({"second": {"at": "2026-02-01T12:00:00Z"}}, "same time"),
        ({"question": {"at": "2026-04-01T12:00:00Z"}}, "asked before"),
        ({"question": {"expected": []}}, "only unknown"),
        ({"question": {"kind": "unknown"}}, "only unknown"),
        ({"question": {"expected": [["3.11"]]}}, "never told"),
        ({"question": {"wrong": ["2.7"]}}, "never told"),
        ({"question": {"wrong": ["3.12"]}}, "expected and wrong"),
    ],
)
def test_mistakes_in_the_data_are_found(change: dict[str, Any], problem: str) -> None:
    assert problem in " ".join(problems([make(**change)]))


def test_an_id_is_used_once() -> None:
    assert problems([make(), make()]) == ["x: used twice"]


@pytest.mark.parametrize("bad", ['{"a": 1}', '[{"id": "x"}]', "no json"])
def test_broken_files(bad: str) -> None:
    with pytest.raises(ValidationError):
        parse(bad)


def test_misspelled_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        make(expcted=1)


def test_the_fingerprint_notices_every_change_of_the_test_set() -> None:
    one = fingerprint([make(split="test")])
    assert one != fingerprint([make(split="test", question={"text": "Which Python is it?"})])
    assert fingerprint([make()]) == fingerprint([make(id="y")])  # development may change
    assert fingerprint([make(split="long")], "long") != fingerprint([], "long")


# --- Scoring ---


def ask(*expected: list[str], wrong: list[str] | None = None, kind: str = "current") -> Question:
    values = {
        "kind": kind,
        "text": "?",
        "at": "2026-11-30T12:00:00Z",
        "expected": list(expected),
        "wrong": wrong or [],
    }
    return Question.model_validate(values)


VERSION = ask(["3.12"], wrong=["3.10"])


@pytest.mark.parametrize(
    ("values", "correct"),
    [
        (["3.12"], True),
        (["Python 3.12"], True),
        (["3.12", "Python 3.12"], True),
        (["3.12", ""], True),
        ([], False),
        ([""], False),
        (["3.10"], False),
        (["3.12", "3.10"], False),
        (["3.12 and 3.10"], False),
        (["3.12.1"], False),
        (["13.12"], False),
        (["10.3.12"], False),
        (["3.1"], False),
        (["3.12", "something else"], False),
        (["Server A was migrated from something to 3.12"], False),
    ],
)
def test_one_value(values: list[str], correct: bool) -> None:
    assert is_correct(VERSION, values) == correct


@pytest.mark.parametrize(
    ("values", "correct"),
    [
        (["tea", "coffee"], True),
        (["coffee", "Tea"], True),
        (["tea"], False),
        (["tea and coffee"], True),
        (["tea", "coffee", "milk"], False),
    ],
)
def test_two_values(values: list[str], correct: bool) -> None:
    assert is_correct(ask(["tea"], ["coffee"]), values) == correct


def test_accepted_forms() -> None:
    question = ask(["Tata Consultancy Services", "TCS"])
    assert is_correct(question, ["tcs"]) and is_correct(question, ["Tata Consultancy Services"])
    assert not is_correct(question, ["Tata"])


@pytest.mark.parametrize(("values", "correct"), [([], True), ([" "], True), (["3.12"], False)])
def test_nothing_to_say(values: list[str], correct: bool) -> None:
    assert is_correct(ask(kind="unknown"), values) == correct


def test_numbers_must_be_the_same_number() -> None:
    assert not is_correct(ask(["10.0.0.5"]), ["10.0.0.50"])
    assert not is_correct(ask(["Debian 12"]), ["Debian 11"])


@pytest.mark.parametrize(
    ("good", "total", "low", "high"),
    [(0, 10, 0.0, 0.278), (5, 10, 0.237, 0.763), (10, 10, 0.722, 1.0)],
)
def test_wilson_interval(good: int, total: int, low: float, high: float) -> None:
    found = Rate(good, total).interval()
    assert found and math.isclose(found[0], low, abs_tol=0.001)
    assert math.isclose(found[1], high, abs_tol=0.001)


def test_no_cases() -> None:
    assert (Rate(0, 0).value, Rate(0, 0).interval(), str(Rate(0, 0))) == (None, None, "–")
    assert not compare([]).proven


def test_a_clear_difference_is_proven_and_luck_is_not() -> None:
    better = compare([[(True, False)]] * 20)
    assert (better.difference, better.only_first, better.proven) == (1.0, 20, True)
    worse = compare([[(False, True)]] * 20)
    assert (worse.difference, worse.only_second, worse.proven) == (-1.0, 20, True)
    luck = compare([[(True, False)]] * 6 + [[(False, True)]] * 5)
    assert luck.difference > 0 and not luck.proven
    assert compare([[(True, True)]] * 20).difference == 0


def test_questions_of_one_scenario_are_not_independent() -> None:
    # One lucky scenario with many questions must not look like many lucky scenarios.
    assert not compare([[(True, False)] * 20, [(True, True)] * 20, [(False, True)]]).proven


# --- Saved replies ---

MESSAGES = [ChatMessage(role="user", content="hello")]


async def no_sleep(seconds: float) -> None:
    pass


def saved(path: Path, *answers: str | Exception, model: str = "m") -> SavedReplies:
    return SavedReplies(path, model, FakeLLM(*answers), sleep=no_sleep)


@pytest.mark.anyio
async def test_a_reply_is_asked_once_and_survives_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "new" / "replies.jsonl"
    first = saved(path, "{}")
    assert await first.complete_json(MESSAGES, {}) == "{}"
    assert await first.complete_json(MESSAGES, {}) == "{}"
    assert await SavedReplies(path, "m", None).complete_json(MESSAGES, {}) == "{}"
    assert first.meter.calls == 2  # both count, because without saving both would be asked
    for model, schema in (("other", {}), ("m", {"type": "object"})):
        with pytest.raises(MissingReplyError):
            await SavedReplies(path, model, None).complete_json(MESSAGES, schema)


@pytest.mark.anyio
async def test_unusable_replies_are_repeated_too(tmp_path: Path) -> None:
    path = tmp_path / "replies.jsonl"
    with pytest.raises(LLMOutputError, match="cut off"):
        await saved(path, LLMOutputError("cut off")).complete_json(MESSAGES, {})
    with pytest.raises(LLMOutputError, match="cut off"):
        await SavedReplies(path, "m", None).complete_json(MESSAGES, {})


@pytest.mark.anyio
async def test_a_limit_per_minute_is_waited_for(tmp_path: Path) -> None:
    replies = saved(tmp_path / "r", LLMUnavailableError("busy"), "{}")
    assert await replies.complete_json(MESSAGES, {}) == "{}"
    assert replies.meter.waited > 0


@pytest.mark.anyio
async def test_an_empty_quota_stops_the_run_and_saves_nothing(tmp_path: Path) -> None:
    path = tmp_path / "r"
    busy = [LLMUnavailableError("busy")] * replies_module.MAX_WAITS
    with pytest.raises(QuotaReachedError):
        await saved(path, *busy).complete_json(MESSAGES, {})
    assert not path.exists()
    # The systems catch LLM errors and answer without the LLM. This one must get through.
    assert not issubclass(QuotaReachedError, LLMError)
    assert not issubclass(MissingReplyError, LLMError)


# --- Systems and runs ---


def test_both_reported_tables_use_one_model() -> None:
    assert set(PROVIDERS) == {s.split for s in load()}
    assert PROVIDERS["test"] == PROVIDERS["long"]


class Perfect:
    """Knows the answers, so the harness must give it full marks."""

    name = "multimemory"
    title = "Perfect"

    async def start(self) -> None:
        pass

    async def tell(self, item: Input) -> Told:
        return Told(stored=not item.repeats, conflict=item.contradicts)

    async def ask(self, question: Question) -> Answer:
        return Answer("text", [forms[0] for forms in question.expected])


class Silent(Perfect):
    """Never says anything and stores everything."""

    name = "naive"
    title = "Silent"

    async def tell(self, item: Input) -> Told:
        return Told()

    async def ask(self, question: Question) -> Answer:
        return Answer("", [])


class Blurting(Perfect):
    """Says everything that it was ever told, and calls everything a contradiction."""

    name = "careful"
    title = "Blurting"

    async def tell(self, item: Input) -> Told:
        return Told(conflict=True)

    async def ask(self, question: Question) -> Answer:
        return Answer("", [forms[0] for forms in question.expected] + ["something", "3.10"])


async def results(tmp: Path) -> Results:
    systems = [Silent(), Blurting(), Perfect()]
    found = await run_all(systems, load(), Meter())
    titles = {s.name: s.title for s in systems}
    return Results(split="dev", model="fake", rehearsal=True, titles=titles, results=found)


@pytest.mark.anyio
async def test_the_ruler_tells_good_from_bad(tmp_path: Path) -> None:
    everything = (await results(tmp_path)).results
    perfect, silent, blurting = (
        [r for r in everything if r.system == name] for name in ("multimemory", "naive", "careful")
    )
    assert accuracy(perfect).value == 1.0
    assert accuracy(blurting).value == 0.0
    silent_rate = accuracy(silent)
    assert silent_rate.good == accuracy(silent, lambda q: q.question.kind == "unknown").total
    assert silent_rate.value is not None and silent_rate.value < 0.2
    assert [rate.value for rate in detection(perfect)] == [1.0, 1.0]
    assert duplicates(perfect).value == 0.0 and duplicates(silent).value == 1.0
    precision, recall = detection(blurting)
    assert recall.value == 1.0 and precision.value is not None and precision.value < 0.6
    assert detection(silent)[0].value is None


@pytest.mark.anyio
async def test_report(tmp_path: Path) -> None:
    made = await results(tmp_path)
    path = write_report(made, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert "REHEARSAL" in text
    assert "### Silent: " in text and "### Perfect: 0" in text
    assert "Which Python version does Server A use?" in text
    assert (tmp_path / "accuracy-dev.svg").read_text(encoding="utf-8").startswith("<?xml")
    again = write_report(made, tmp_path / "again")
    assert again.read_text(encoding="utf-8") == text
    for name in ("accuracy-dev.svg",):
        assert (tmp_path / name).read_bytes() == (tmp_path / "again" / name).read_bytes()
    real = made.model_copy(update={"rehearsal": False})
    assert "REHEARSAL" not in write_report(real, tmp_path).read_text(encoding="utf-8")


class WordEmbedder:
    """Texts that share words are near each other."""

    async def embed(self, text: str) -> list[float]:
        vector = [0.01] * 384
        for word in text.lower().split():
            vector[sum(map(ord, word)) % 384] += 1
        return vector


def rag(llm: FakeLLM, careful: bool) -> Rag:
    return Rag("x", "X", llm, WordEmbedder(), careful=careful)


ANSWER = json.dumps({"answer": "3.12", "values": ["3.12"]})


@pytest.mark.anyio
@pytest.mark.parametrize("careful", [False, True])
async def test_what_the_baselines_see(careful: bool) -> None:
    llm = FakeLLM(ANSWER)
    system = rag(llm, careful)
    scenario = make(second={"context": {"setting": "work"}})
    for item in scenario.inputs:
        await system.tell(item)
    answer = await system.ask(scenario.questions[0])
    assert answer.values == ["3.12"]
    payload = json.loads(llm.calls[0][1].content)
    assert len(payload["memories"]) == 2
    assert any(m.get("setting") == "work" for m in payload["memories"])
    assert ("asked_at" in payload) == careful
    assert all(("written_at" in m and "source" in m) == careful for m in payload["memories"])
    await system.start()
    llm.replies.append(ANSWER)
    await system.ask(scenario.questions[0])
    assert json.loads(llm.calls[1][1].content)["memories"] == []


@pytest.mark.anyio
async def test_the_nearest_texts_are_found() -> None:
    llm = FakeLLM(ANSWER)
    system = rag(llm, careful=False)
    base = make().inputs[0]
    for n in range(8):
        await system.tell(base.model_copy(update={"text": f"nothing at all {n}"}))
    await system.tell(base)
    await system.ask(make().questions[0])
    memories = json.loads(llm.calls[0][1].content)["memories"]
    assert len(memories) == 5 and memories[0]["text"] == base.text
    wide = Rag("x", "X", FakeLLM(ANSWER), WordEmbedder(), careful=True, top_k=7)
    wide._store = system._store
    await wide.ask(make().questions[0])
    assert isinstance(wide._provider, FakeLLM)
    assert len(json.loads(wide._provider.calls[0][1].content)["memories"]) == 7


@pytest.mark.anyio
async def test_a_bad_baseline_reply_is_tried_again() -> None:
    llm = FakeLLM("{}", ANSWER)
    assert (await rag(llm, careful=False).ask(make().questions[0])).values == ["3.12"]
    assert llm.calls[0] != llm.calls[1]  # the same question would get the same saved reply
    llm = FakeLLM("{}", LLMOutputError("cut off"))
    assert (await rag(llm, careful=False).ask(make().questions[0])).error


def cite(**changes: Any) -> dict[str, Any]:  # noqa: ANN401
    base = {
        "memory_ids": [],
        "entity": "Server A",
        "predicate": "p",
        "value": "3.12",
        "start": "2026-01-01T00:00:00Z",
    }
    return {**base, **changes}


@pytest.mark.parametrize(
    ("citation", "values"),
    [
        ({}, ["3.12"]),
        ({"role": "past"}, []),
        ({"role": "planned"}, []),
        ({"planned": True}, []),
        ({"negated": True}, []),
        ({"disputed": True}, []),
        ({"possible": True}, ["3.12"]),
        ({"entity": "Web Shop", "path": ["Server A", "Web Shop"]}, ["Web Shop"]),
    ],
)
def test_what_counts_as_our_answer(citation: dict[str, Any], values: list[str]) -> None:
    answer = QueryAnswer.model_validate(
        {"text": "x", "status": "answered", "method": "llm", "citations": [cite(**citation)]}
    )
    assert values_of(answer) == values


# --- On a real database ---


@pytest.fixture
async def ours(
    sessions: async_sessionmaker[AsyncSession], tmp_path: Path
) -> AsyncIterator[MultiMemory]:
    parse_reply = json.dumps(
        {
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
    )
    written = json.dumps(
        {
            "answerable": True,
            "claims": [{"text": "Server A uses Python 3.12 (no longer 3.10).", "evidence": 1}],
        }
    )
    llm = FakeLLM(
        reply(fact(object="3.10")), reply(fact(object="3.12")), parse_reply, written, written
    )
    yield MultiMemory(sessions, llm, FakeEmbedder(), Settings())


@pytest.mark.db
@pytest.mark.anyio
async def test_our_system(ours: MultiMemory) -> None:
    [result] = await run_all([ours], [make()], Meter())
    assert [i.actions for i in result.inputs] == [["COEXIST"], ["REPLACE"]]
    assert [i.conflict for i in result.inputs] == [False, True]
    [question] = result.questions
    assert (question.values, question.correct) == (["3.12"], True)
    await ours.start()
    assert ours._workspace  # a new one, so the next scenario starts empty
