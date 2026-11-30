"""Two optional wrappers around a provider: a reply cache and a backup provider."""

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.schemas.llm import ChatMessage
from app.services.llm.provider import LLMProvider, LLMUnavailableError

logger = logging.getLogger(__name__)


class CachedProvider:
    """Saves replies on disk, so repeated tests cost nothing. For development only: the files
    contain what the model answered about the user's text."""

    def __init__(self, inner: LLMProvider, directory: Path, name: str) -> None:
        self._inner = inner
        self._directory = directory
        self._name = name  # provider and model: another model may answer differently

    async def complete_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        asked = [self._name, [message.model_dump() for message in messages], schema]
        key = hashlib.sha256(json.dumps(asked, sort_keys=True).encode()).hexdigest()
        path = self._directory / f"{key}.json"
        if path.exists():
            return path.read_text(encoding="utf-8")
        reply = await self._inner.complete_json(messages, schema)
        try:
            json.loads(reply)
        except ValueError:
            return reply  # the caller will retry, so a broken reply must not be remembered
        self._directory.mkdir(parents=True, exist_ok=True)
        # Written under another name first, so nobody can read half a file.
        temporary = path.with_name(f"{uuid4()}.tmp")
        temporary.write_text(reply, encoding="utf-8")
        os.replace(temporary, path)
        return reply


class FallbackProvider:
    """Asks the backup only when the first provider is busy, out of quota or unreachable."""

    def __init__(self, first: LLMProvider, backup: LLMProvider) -> None:
        self._first = first
        self._backup = backup

    async def complete_json(self, messages: list[ChatMessage], schema: dict[str, Any]) -> str:
        try:
            return await self._first.complete_json(messages, schema)
        except LLMUnavailableError:
            logger.warning("The LLM provider is unavailable, so the backup is asked")
            return await self._backup.complete_json(messages, schema)
