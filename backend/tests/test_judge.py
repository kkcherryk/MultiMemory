import json

import pytest

from app.schemas.resolution import UNSURE, Verdict
from app.services.llm.provider import LLMConfigError, LLMOutputError, LLMUnavailableError
from app.services.llm.schema import strict_schema
from app.services.resolution.judge import LLMJudge
from tests.fakes import FakeLLM
from tests.test_planner import claim

pytestmark = pytest.mark.anyio
GOOD = {"relation": "same", "order": "unsure", "confidence": 0.9, "reason": "Same city."}


def answer(**changes: object) -> str:
    return json.dumps({**GOOD, **changes})


async def ask(llm: FakeLLM) -> Verdict:
    return await LLMJudge(llm).compare(claim("3.12", 5), claim("3.10"))


async def test_verdict() -> None:
    assert await ask(FakeLLM(answer())) == Verdict.model_validate(GOOD)


async def test_prompt_has_both_facts_but_no_trust_scores() -> None:
    llm = FakeLLM(answer())
    await ask(llm)
    payload = json.loads(llm.calls[0][1].content)
    assert payload["new_fact"]["value"] == "3.12"
    assert payload["existing_fact"]["value"] == "3.10"
    assert "trust" not in llm.calls[0][1].content  # trust is decided by rules, not by the LLM


async def test_long_text_is_cut() -> None:
    llm = FakeLLM(answer())
    await LLMJudge(llm).compare(claim(raw_text="x" * 8000), claim())
    assert len(json.loads(llm.calls[0][1].content)["new_fact"]["text"]) == 1000


BAD = [
    "no json",
    answer(relation="maybe"),
    answer(order="later"),
    answer(confidence=2),
    answer(reason=" "),
    answer(extra=1),
]


@pytest.mark.parametrize("bad", BAD)
async def test_bad_answer_is_retried_once(bad: str) -> None:
    assert (await ask(FakeLLM(bad, answer()))).relation == "same"
    assert await ask(FakeLLM(bad, bad)) == UNSURE


@pytest.mark.parametrize(
    "error", [LLMUnavailableError("busy"), LLMConfigError("key"), LLMOutputError("cut")]
)
async def test_llm_failure_means_unsure(error: Exception) -> None:
    assert await ask(FakeLLM(error, error)) == UNSURE


async def test_schema_is_strict() -> None:
    schema = strict_schema(Verdict)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"]) == set(GOOD)
    assert "maximum" not in json.dumps(schema)
