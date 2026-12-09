"""One interface for every LLM. Groq, Gemini and OpenAI all accept the same request format."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol

import httpx

from app.schemas.llm import ChatMessage

BASE_URLS = {
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "openai": "https://api.openai.com/v1",
}
MAX_ATTEMPTS = 3
MAX_WAIT_SECONDS = 20.0

# Tokens that the LLM reports for each reply, collected for the request that is running, so the
# workspace's usage can be counted (S3). A list, so tasks started inside the request add to it too.
_tokens: ContextVar[list[int] | None] = ContextVar("llm_tokens", default=None)


@contextmanager
def counting_tokens() -> Iterator[list[int]]:
    found: list[int] = []
    reset = _tokens.set(found)
    try:
        yield found
    finally:
        _tokens.reset(reset)


def _count_tokens(body: object) -> None:
    found = _tokens.get()
    if found is None or not isinstance(body, dict):
        return
    usage = body.get("usage")
    total = usage.get("total_tokens") if isinstance(usage, dict) else None
    if isinstance(total, int) and total > 0:
        found.append(total)


class LLMError(Exception):
    """Base class, so callers can catch any LLM problem."""


class LLMConfigError(LLMError):
    """Wrong key, model or request. Trying again will not help."""


class LLMUnavailableError(LLMError):
    """Busy, rate limited or unreachable, even after retrying."""


class LLMOutputError(LLMError):
    """The model answered, but not in a usable format."""


class LLMProvider(Protocol):
    async def complete_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        """Return the model's reply: JSON text that should follow `schema`."""
        ...


class OpenAICompatibleProvider:
    def __init__(self, client: httpx.AsyncClient, base_url: str, api_key: str, model: str) -> None:
        self._client = client
        self._url = f"{base_url}/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._model = model

    async def complete_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        body = {
            "model": self._model,
            "temperature": 0,
            "messages": [message.model_dump() for message in messages],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "result", "strict": True, "schema": schema},
            },
        }
        return read_content(await self._post_with_retries(body))

    async def _post_with_retries(self, body: dict[str, Any]) -> httpx.Response:
        problem = ""
        for attempt in range(MAX_ATTEMPTS):
            wait = float(2**attempt)
            try:
                response = await self._client.post(self._url, headers=self._headers, json=body)
            except httpx.TransportError as error:
                problem = type(error).__name__
            else:
                if response.status_code != 429 and response.status_code < 500:
                    return response
                problem = f"HTTP {response.status_code}"
                wait = retry_after(response, default=wait)
                if wait > MAX_WAIT_SECONDS:
                    break  # for example a daily quota: waiting here would hang the request
            if attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(wait)
        if problem == "HTTP 429":
            raise LLMUnavailableError(
                "The AI model's usage limit is reached (HTTP 429). Please try again later."
            )
        raise LLMUnavailableError(f"LLM provider is unavailable ({problem})")


def retry_after(response: httpx.Response, default: float) -> float:
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        return default


def read_content(response: httpx.Response) -> str:
    # Provider error bodies can repeat our prompt, so they never go into error messages.
    try:
        body = response.json()
    except ValueError as error:
        raise LLMOutputError("LLM provider did not return JSON") from error
    _count_tokens(body)  # paid for even if the content turns out to be unusable

    if response.status_code != 200:
        if error_code(body) == "json_validate_failed":  # Groq: the model broke the schema
            raise LLMOutputError("model output did not match the schema")
        raise LLMConfigError(
            f"LLM provider rejected the request (HTTP {response.status_code}). "
            "Check the API key and LLM_MODEL in .env."
        )
    try:
        choice = body["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise LLMOutputError("LLM reply is missing its content") from error
    if choice.get("finish_reason") == "length":
        raise LLMOutputError("LLM reply was cut off")
    if not isinstance(content, str) or not content.strip():
        raise LLMOutputError("LLM reply was empty")
    return content


def error_code(body: object) -> str | None:
    error = body.get("error") if isinstance(body, dict) else None
    return error.get("code") if isinstance(error, dict) else None
