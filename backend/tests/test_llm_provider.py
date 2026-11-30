import json
from collections.abc import Callable
from unittest.mock import AsyncMock

import httpx
import pytest

from app.core.config import Settings
from app.schemas.llm import ChatMessage
from app.services.llm import provider as llm

pytestmark = pytest.mark.anyio
MESSAGES = [ChatMessage(role="user", content="private text")]
GOOD = {"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]}


@pytest.fixture(autouse=True)
def sleep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", mock)
    return mock


async def call(handler: Callable[[httpx.Request], httpx.Response]) -> str:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = llm.OpenAICompatibleProvider(client, "https://llm.test", "key-123", "some-model")
        return await provider.complete_json(MESSAGES, {"type": "object"})


def replies(*responses: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    queue = list(responses)
    return lambda request: queue.pop(0)


async def test_sends_key_model_and_schema() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=GOOD)

    assert await call(handler) == '{"ok": true}'
    body = json.loads(seen[0].content)
    assert str(seen[0].url) == "https://llm.test/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer key-123"
    assert body["model"] == "some-model"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_busy_then_works(status: int) -> None:
    assert await call(replies(httpx.Response(status), httpx.Response(200, json=GOOD)))


async def test_respects_retry_after(sleep: AsyncMock) -> None:
    busy = httpx.Response(429, headers={"retry-after": "7"})
    await call(replies(busy, httpx.Response(200, json=GOOD)))
    sleep.assert_awaited_once_with(7.0)


async def test_long_quota_wait_fails_fast(sleep: AsyncMock) -> None:
    with pytest.raises(llm.LLMUnavailableError):
        await call(replies(httpx.Response(429, headers={"retry-after": "3600"})))
    sleep.assert_not_awaited()


async def test_gives_up_after_three_attempts() -> None:
    with pytest.raises(llm.LLMUnavailableError):
        await call(replies(*[httpx.Response(503)] * 3))


async def test_network_failure_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network")

    with pytest.raises(llm.LLMUnavailableError):
        await call(handler)


@pytest.mark.parametrize("status", [400, 401, 404])
async def test_setup_errors_are_not_retried_and_leak_nothing(status: int) -> None:
    body = {"error": {"message": "key-123 private text", "code": "invalid"}}
    with pytest.raises(llm.LLMConfigError) as caught:
        await call(replies(httpx.Response(status, json=body)))
    assert "key-123" not in str(caught.value)
    assert "private text" not in str(caught.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={}),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": [{"message": {"content": None}}]}),
        httpx.Response(
            200, json={"choices": [{"message": {"content": "{"}, "finish_reason": "length"}]}
        ),
        httpx.Response(400, json={"error": {"code": "json_validate_failed"}}),
    ],
)
async def test_unusable_replies(response: httpx.Response) -> None:
    with pytest.raises(llm.LLMOutputError):
        await call(replies(response))


def settings(**values: object) -> Settings:
    base = {"postgres_user": "u", "postgres_password": "p", "postgres_db": "d"}
    return Settings.model_validate({**base, **values})


async def test_factory() -> None:
    async with httpx.AsyncClient() as client:
        assert llm.create_provider(settings(groq_api_key="k"), client)
        with pytest.raises(llm.LLMConfigError, match="GROQ_API_KEY"):
            llm.create_provider(settings(groq_api_key=None), client)
        with pytest.raises(llm.LLMConfigError, match="LLM_MODEL"):
            gemini = settings(llm_provider="gemini", gemini_api_key="k", llm_model=None)
            llm.create_provider(gemini, client)


def test_api_key_is_hidden_when_printed() -> None:
    assert "top-secret" not in repr(settings(groq_api_key="top-secret"))
