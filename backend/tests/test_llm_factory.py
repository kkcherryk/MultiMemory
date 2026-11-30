from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.schemas.llm import ChatMessage
from app.services.llm.extras import CachedProvider, FallbackProvider
from app.services.llm.factory import create_provider
from app.services.llm.provider import (
    LLMConfigError,
    LLMOutputError,
    LLMUnavailableError,
    OpenAICompatibleProvider,
)
from tests.fakes import FakeLLM

pytestmark = pytest.mark.anyio
ASK = [ChatMessage(role="user", content="hello")]


def settings(**values: object) -> Settings:
    base: dict[str, object] = {
        "postgres_user": "u",
        "postgres_password": "p",
        "postgres_db": "d",
        "llm_provider": "groq",
        "llm_model": None,
        "llm_fallback_provider": None,
        "llm_fallback_model": None,
        "llm_cache_dir": None,
        "groq_api_key": None,
        "gemini_api_key": None,
        "openai_api_key": None,
        "environment": "development",
    }
    return Settings.model_validate({**base, **values})


def make(**values: object) -> object:
    return create_provider(settings(**values), httpx.AsyncClient())


async def test_plain_by_default() -> None:
    assert isinstance(make(groq_api_key="k"), OpenAICompatibleProvider)
    assert isinstance(make(llm_provider="gemini", gemini_api_key="k"), OpenAICompatibleProvider)


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({}, "GROQ_API_KEY"),
        ({"llm_provider": "openai", "openai_api_key": "k"}, "LLM_MODEL"),
        ({"groq_api_key": "k", "llm_fallback_provider": "groq"}, "differ"),
        ({"groq_api_key": "k", "llm_fallback_provider": "gemini"}, "GEMINI_API_KEY"),
        (
            {"groq_api_key": "k", "llm_cache_dir": "x", "environment": "production"},
            "not allowed in production",
        ),
    ],
)
async def test_bad_setup(values: dict[str, object], message: str) -> None:
    with pytest.raises(LLMConfigError, match=message):
        make(**values)


async def test_optional_wrappers() -> None:
    both = make(groq_api_key="k", gemini_api_key="k", llm_fallback_provider="gemini")
    assert isinstance(both, FallbackProvider)
    assert isinstance(make(groq_api_key="k", llm_cache_dir="x"), CachedProvider)


def test_api_key_is_hidden_when_printed() -> None:
    assert "top-secret" not in repr(settings(groq_api_key="top-secret"))


async def test_backup_is_asked_only_when_unavailable() -> None:
    backup = FakeLLM("backup")
    provider = FallbackProvider(FakeLLM("first", LLMUnavailableError("busy")), backup)
    assert await provider.complete_json(ASK, {}) == "first"
    assert backup.calls == []
    assert await provider.complete_json(ASK, {}) == "backup"


@pytest.mark.parametrize("error", [LLMConfigError("bad key"), LLMOutputError("bad reply")])
async def test_other_errors_are_not_hidden_by_the_backup(error: Exception) -> None:
    backup = FakeLLM("backup")
    with pytest.raises(type(error)):
        await FallbackProvider(FakeLLM(error), backup).complete_json(ASK, {})
    assert backup.calls == []


async def test_cache_answers_the_second_time(tmp_path: Path) -> None:
    llm = FakeLLM("1", "2", "3", "4")
    cached = CachedProvider(llm, tmp_path / "new", "groq:a")
    assert await cached.complete_json(ASK, {}) == "1"
    assert await cached.complete_json(ASK, {}) == "1"
    # Anything that could change the answer is a new question.
    assert await cached.complete_json(ASK, {"type": "object"}) == "2"
    other = [ChatMessage(role="user", content="bye")]
    assert await cached.complete_json(other, {}) == "3"
    assert await CachedProvider(llm, tmp_path / "new", "groq:b").complete_json(ASK, {}) == "4"
    assert not list((tmp_path / "new").glob("*.tmp"))


async def test_cache_forgets_broken_replies_and_errors(tmp_path: Path) -> None:
    llm = FakeLLM("{broken", LLMUnavailableError("busy"), "{}")
    cached = CachedProvider(llm, tmp_path, "groq:a")
    assert await cached.complete_json(ASK, {}) == "{broken"
    with pytest.raises(LLMUnavailableError):
        await cached.complete_json(ASK, {})
    assert await cached.complete_json(ASK, {}) == "{}"
