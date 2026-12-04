import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.ingestion import IngestRequest, ProposedFacts
from app.services.extraction.extractor import extract_facts, llm_schema
from app.services.llm.provider import LLMConfigError, LLMOutputError, LLMUnavailableError
from tests.fakes import FakeLLM, fact, reply

pytestmark = pytest.mark.anyio
REQUEST = IngestRequest(
    text="Server A migrated to Python 3.12 on  14 Nov",
    timestamp=datetime(2026, 11, 20, tzinfo=UTC),
)


async def run(llm: FakeLLM) -> ProposedFacts:
    return await extract_facts(llm, REQUEST, {"uses_python_version": "single"})


async def test_valid_reply() -> None:
    item = fact(
        event_time="2026-11-14", time_precision="day", time_expression="On 14 nov", object=" 3.12 "
    )
    result = (await run(FakeLLM(reply(item)))).facts[0]
    assert result.object == "3.12"
    assert result.event_time == "2026-11-14"


async def test_negated_fact_keeps_the_positive_predicate() -> None:
    result = (await run(FakeLLM(reply(fact(object="3.10", negated=True))))).facts[0]
    assert (result.predicate, result.object, result.negated) == (
        "uses_python_version",
        "3.10",
        True,
    )


@pytest.mark.parametrize("name", ["has_notes", "uses_notion", "has_note_count", "stopped_at"])
async def test_names_that_only_look_negative_are_allowed(name: str) -> None:
    assert len((await run(FakeLLM(reply(fact(predicate=name))))).facts) == 1


async def test_no_longer_disliking_is_allowed() -> None:
    llm = FakeLLM(reply(fact(predicate="dislikes", object="tea", negated=True)))
    result = await extract_facts(llm, IngestRequest(text="I no longer dislike tea"), {})
    assert result.facts[0].negated


async def test_prompt_uses_the_writers_local_time() -> None:
    llm = FakeLLM(reply())
    await extract_facts(llm, REQUEST.model_copy(update={"timezone": "Asia/Kolkata"}), {})
    payload = json.loads(llm.calls[0][1].content)
    assert payload["written_at"] == "2026-11-20T05:30:00+05:30"


async def test_prompt_contains_text_time_and_known_predicates() -> None:
    llm = FakeLLM(reply())
    await run(llm)
    payload = json.loads(llm.calls[0][1].content)
    assert payload["text"] == REQUEST.text
    assert payload["written_at"] == "2026-11-20T00:00:00+00:00"
    assert payload["known_predicates"] == {"uses_python_version": "single"}


async def test_text_without_facts_is_fine() -> None:
    assert (await run(FakeLLM(reply()))).facts == []


BAD_REPLIES = [
    "not json",
    "[]",
    "{}",
    reply(fact(confidence=1.5)),
    reply(fact(subject="   ")),
    reply(fact(subject="---")),
    reply(fact(predicate="!!!")),
    reply(fact(object="")),
    reply(fact(cardinality="many")),
    reply(fact(extra="field")),
    reply(fact(negated="maybe")),
    reply(fact(predicate="does_not_use_python_version", negated=True)),
    reply(fact(predicate="no longer uses", negated=True)),
    reply(fact(predicate="stopped_using", negated=True)),
    reply(fact(predicate="dislikes", negated=True)),  # would reverse the meaning
    # A clock time that the text never gave, as a real model did.
    reply(fact(event_time="2026-11-14T10:22:40", time_precision="exact", time_expression="14 Nov")),
    reply(fact(event_time="2026-11-14", time_precision="day")),  # no quote
    reply(
        fact(event_time="2026-11-14", time_precision="day", time_expression="last week")
    ),  # invented
]


@pytest.mark.parametrize("bad", BAD_REPLIES)
async def test_bad_reply_is_retried_with_the_reason(bad: str) -> None:
    llm = FakeLLM(bad, reply(fact()))
    assert len((await run(llm)).facts) == 1
    assert llm.calls[1][2].content == bad
    assert "invalid" in llm.calls[1][3].content


@pytest.mark.parametrize("bad", BAD_REPLIES)
async def test_gives_up_after_three_bad_replies(bad: str) -> None:
    llm = FakeLLM(bad, bad, bad)
    with pytest.raises(LLMOutputError, match="3 attempts"):
        await run(llm)
    assert [len(call) for call in llm.calls] == [2, 4, 4]


async def test_provider_output_error_is_retried() -> None:
    llm = FakeLLM(LLMOutputError("cut off"), reply(fact()))
    assert len((await run(llm)).facts) == 1


@pytest.mark.parametrize("error", [LLMConfigError("key"), LLMUnavailableError("busy")])
async def test_other_llm_errors_are_not_retried_here(error: Exception) -> None:
    llm = FakeLLM(error)
    with pytest.raises(type(error)):
        await run(llm)
    assert len(llm.calls) == 1


def objects(node: Any) -> Iterator[dict[str, Any]]:  # noqa: ANN401
    if isinstance(node, dict):
        if "properties" in node:
            yield node
        for child in node.values():
            yield from objects(child)
    elif isinstance(node, list):
        for child in node:
            yield from objects(child)


def test_schema_follows_strict_mode_rules() -> None:
    schema = llm_schema()
    found = list(objects(schema))
    assert len(found) == 3
    for node in found:
        assert node["additionalProperties"] is False
        assert set(node["required"]) == set(node["properties"])
    for keyword in ('"format"', '"default"', '"maximum"', '"minLength"', '"maxItems"'):
        assert keyword not in json.dumps(schema)


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "   "},
        {"text": "x" * 8001},
        {"text": "x", "timestamp": "2026-11-20T00:00:00"},
        {"text": "x", "source": {"type": "gossip"}},
        {"text": "x", "contxt": {}},
    ],
)
def test_bad_requests_are_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        IngestRequest.model_validate(bad)


# --- Facts that end by themselves ---


def ends(**changes: object) -> str:
    base = {
        "end_time": "2026-12-04",
        "end_precision": "day",
        "end_expression": "until Friday",
    }
    return reply(fact(**{**base, **changes}))


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"end_expression": "until Monday"}, "time_expression"),
        ({"negated": True}, "denied fact has no end_time"),
        (
            {
                "event_time": "2026-12-05",
                "time_precision": "day",
                "time_expression": "on Saturday",
            },
            "end_time must be after event_time",
        ),
    ],
)
async def test_bad_ends_are_sent_back(changes: dict[str, object], problem: str) -> None:
    text = "Server A is in maintenance until Friday, on Saturday it is back"
    llm = FakeLLM(ends(**changes), ends())
    request = IngestRequest(text=text, timestamp=datetime(2026, 11, 30, 12, tzinfo=UTC))
    await extract_facts(llm, request, {})
    assert problem in llm.calls[1][-1].content
