"""Checks our matching rule against the real model. CI runs it; it downloads about 90 MB."""

import os
from pathlib import Path

import pytest

from app.models import EMBEDDING_DIMENSIONS
from app.services.extraction.embeddings import FastEmbedder
from app.services.extraction.entities import MIN_SIMILARITY
from app.services.extraction.names import could_be_same_name, normalize_name

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(os.getenv("RUN_MODEL_TESTS") != "1", reason="set RUN_MODEL_TESTS=1 to run"),
]

# Shared, so the model is loaded once. The folder may be pre-filled to avoid a download.
cache = os.getenv("EMBEDDING_CACHE_DIR")
embedder = FastEmbedder(Path(cache) if cache else None)


async def would_match(left: str, right: str) -> bool:
    left, right = normalize_name(left), normalize_name(right)
    a, b = await embedder.embed(left), await embedder.embed(right)
    assert len(a) == EMBEDDING_DIMENSIONS
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    size = (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5
    return dot / size >= MIN_SIMILARITY and could_be_same_name(left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("payment service", "payments service"),
        ("auth server", "authentication server"),
        ("billing api", "billing apis"),
    ],
)
async def test_same_things_match(left: str, right: str) -> None:
    assert await would_match(left, right)


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("Server A", "Server B"),
        ("Server 1", "Server 2"),
        ("inbound gateway", "outbound gateway"),
        ("east cluster", "west cluster"),
        ("internal api", "external api"),
        ("java", "javascript"),
        ("staging database", "production database"),
        ("frontend service", "backend service"),
    ],
)
async def test_different_things_do_not_match(left: str, right: str) -> None:
    assert not await would_match(left, right)
