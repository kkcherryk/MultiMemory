"""Turns text into numbers so that texts with similar meaning get similar numbers."""

import asyncio
from pathlib import Path
from threading import Lock
from typing import Protocol

from fastembed import TextEmbedding

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


class Embedder(Protocol):
    async def embed(self, text: str) -> list[float]: ...


class FastEmbedder:
    def __init__(self, cache_dir: Path | None = None) -> None:
        self._cache_dir = cache_dir
        self._model: TextEmbedding | None = None
        self._lock = Lock()

    async def embed(self, text: str) -> list[float]:
        # The model is CPU work; a thread keeps the API responsive meanwhile.
        return await asyncio.to_thread(self._embed, text)

    def _embed(self, text: str) -> list[float]:
        with self._lock:
            if self._model is None:  # loaded on first use; the first run downloads it
                cache = str(self._cache_dir) if self._cache_dir else None
                self._model = TextEmbedding(MODEL_NAME, cache_dir=cache)
            return [float(value) for value in next(iter(self._model.embed([text])))]
