"""Saves every LLM reply, so a run can stop at the daily quota, continue tomorrow, and be repeated
by anyone without a key."""

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel

from app.schemas.llm import ChatMessage
from app.services.llm.provider import (
    BASE_URLS,
    LLMOutputError,
    LLMProvider,
    LLMUnavailableError,
    OpenAICompatibleProvider,
)

MINUTE_LIMIT_WAIT = 65.0  # long enough for a limit per minute to pass
MAX_WAITS = 4


class QuotaReachedError(Exception):
    """Not an LLMError on purpose: the systems catch those and would answer without the LLM,
    and then an empty quota would look like a bad system."""


class MissingReplyError(Exception):
    """Offline, and this question has never been asked."""


class Reply(BaseModel):
    key: str
    text: str | None = None
    error: str | None = None  # the model's output was unusable: that is a result too
    seconds: float
    tokens: int


@dataclass
class Meter:
    calls: int = 0
    tokens: int = 0
    seconds: float = 0.0
    waited: float = 0.0  # real time spent here, which is not the system's own work


class CountingProvider(OpenAICompatibleProvider):
    """Remembers how many tokens the last reply cost."""

    tokens = 0

    async def _post_with_retries(self, body: dict[str, Any]) -> httpx.Response:
        self.tokens = 0
        response = await super()._post_with_retries(body)
        try:
            usage = response.json().get("usage") or {}
            self.tokens = int(usage.get("total_tokens", 0))
        except (ValueError, AttributeError):
            pass  # an unusable reply is reported by the provider itself
        return response


class SavedReplies:
    def __init__(
        self,
        path: Path,
        model: str,
        provider: LLMProvider | None,  # None means offline
        *,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._path = path
        self._model = model
        self._provider = provider
        self._sleep = sleep
        self._known: dict[str, Reply] = {}
        self.meter = Meter()
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                reply = Reply.model_validate_json(line)
                self._known[reply.key] = reply

    async def complete_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        began = time.perf_counter()
        try:
            return await self._answer(messages, schema)
        finally:
            self.meter.waited += time.perf_counter() - began

    async def _answer(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        asked = [self._model, [m.model_dump() for m in messages], schema]
        key = hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()
        reply = self._known.get(key)
        if reply is None:
            reply = await self._ask(key, messages, schema)
            self._known[key] = reply
            self._path.parent.mkdir(parents=True, exist_ok=True)
            # Written at once, so nothing is lost if the run stops.
            with self._path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(reply.model_dump_json() + "\n")
        self.meter.calls += 1
        self.meter.tokens += reply.tokens
        self.meter.seconds += reply.seconds
        if reply.text is None:
            raise LLMOutputError(reply.error or "unusable reply")
        return reply.text

    async def _ask(self, key: str, messages: list[ChatMessage], schema: dict[str, Any]) -> Reply:
        if self._provider is None:
            raise MissingReplyError("this reply was never saved; run without --offline")
        for attempt in range(MAX_WAITS):
            started = time.perf_counter()
            try:
                text: str | None = await self._provider.complete_json(messages, schema)
                problem = None
            except LLMOutputError as error:
                text, problem = None, str(error)
            except LLMUnavailableError as error:
                # Only the successful try is timed, so waiting for a quota is not latency.
                if attempt == MAX_WAITS - 1:
                    raise QuotaReachedError(str(error)) from error
                await self._sleep(MINUTE_LIMIT_WAIT)
                continue
            return Reply(
                key=key,
                text=text,
                error=problem,
                seconds=time.perf_counter() - started,
                tokens=getattr(self._provider, "tokens", 0),
            )
        raise AssertionError("unreachable")


def counting_provider(
    client: httpx.AsyncClient, provider: str, key: str, model: str
) -> CountingProvider:
    return CountingProvider(client, BASE_URLS[provider], key, model)
