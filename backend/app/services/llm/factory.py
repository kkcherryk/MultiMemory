"""Builds the provider that the settings ask for."""

import httpx

from app.core.config import REPO_ROOT, ProviderName, Settings
from app.services.llm.extras import CachedProvider, FallbackProvider
from app.services.llm.provider import (
    BASE_URLS,
    LLMConfigError,
    LLMProvider,
    OpenAICompatibleProvider,
)

DEFAULT_MODELS = {"groq": "openai/gpt-oss-20b", "gemini": "gemini-3.5-flash-lite"}


def create_provider(settings: Settings, client: httpx.AsyncClient) -> LLMProvider:
    first = _single(settings, client, settings.llm_provider, settings.llm_model, "LLM_MODEL")
    backup = settings.llm_fallback_provider
    if backup is None:
        return first
    if backup == settings.llm_provider:
        raise LLMConfigError("LLM_FALLBACK_PROVIDER must differ from LLM_PROVIDER")
    model = settings.llm_fallback_model
    return FallbackProvider(first, _single(settings, client, backup, model, "LLM_FALLBACK_MODEL"))


def _single(
    settings: Settings,
    client: httpx.AsyncClient,
    name: ProviderName,
    model: str | None,
    setting: str,
) -> LLMProvider:
    key = {
        "groq": settings.groq_api_key,
        "gemini": settings.gemini_api_key,
        "openai": settings.openai_api_key,
    }[name]
    if key is None:
        raise LLMConfigError(f"Set {name.upper()}_API_KEY in .env")
    model = model or DEFAULT_MODELS.get(name)
    if model is None:
        raise LLMConfigError(f"Set {setting} in .env for this provider")
    provider: LLMProvider = OpenAICompatibleProvider(
        client, BASE_URLS[name], key.get_secret_value(), model
    )
    if settings.llm_cache_dir is None:
        return provider
    if settings.environment == "production":
        raise LLMConfigError("LLM_CACHE_DIR stores user text, so it is not allowed in production")
    return CachedProvider(provider, REPO_ROOT / settings.llm_cache_dir, f"{name}:{model}")
