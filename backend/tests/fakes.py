import json
from typing import Any

from app.models import EMBEDDING_DIMENSIONS
from app.schemas.llm import ChatMessage


class FakeLLM:
    """Replays prepared replies and remembers what it was asked."""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[list[ChatMessage]] = []

    async def complete_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        self.calls.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class FakeEmbedder:
    def __init__(self, fail_on: str | None = None) -> None:
        self.fail_on = fail_on

    async def embed(self, text: str) -> list[float]:
        if text == self.fail_on:
            raise RuntimeError("embedding failed")
        return [1.0] + [0.0] * (EMBEDDING_DIMENSIONS - 1)


def fact(**changes: object) -> dict[str, object]:
    base: dict[str, object] = {
        "subject": "Server A",
        "subject_type": "server",
        "predicate": "uses_python_version",
        "object": "3.12",
        "cardinality": "single",
        "context": [],
        "negated": False,
        "event_time": None,
        "time_precision": None,
        "time_expression": None,
        "end_time": None,
        "end_precision": None,
        "end_expression": None,
        "confidence": 0.9,
    }
    return {**base, **changes}


def reply(*facts: dict[str, object]) -> str:
    return json.dumps({"facts": list(facts)})
