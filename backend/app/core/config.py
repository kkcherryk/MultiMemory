"""All settings come from environment variables (or .env). Nothing secret lives in code."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

from app.schemas.resolution import ResolutionLimits
from app.schemas.retrieval import RetrievalLimits
from app.schemas.store import TrustDefaults

ProviderName = Literal["groq", "gemini", "openai"]
REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_ignore_empty=True,
        extra="ignore",
        env_nested_delimiter="__",
    )

    app_name: str = "MultiMemory"
    environment: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # Host names under which the API and the dashboard may be called. "backend" is the name
    # inside Docker.
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "backend"]

    postgres_user: str
    postgres_password: SecretStr = Field(min_length=1)
    postgres_db: str
    # Not "localhost": Windows tries IPv6 first, and Docker listens on IPv4 only. That cost two
    # seconds for every connection.
    postgres_host: str = "127.0.0.1"
    postgres_port: int = Field(default=5432, ge=1, le=65535)

    # Signs the short-lived login tokens. Anyone who knows it can log in as anyone, so it must be
    # long and random: python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret: SecretStr = Field(min_length=32)
    access_token_minutes: int = Field(default=15, ge=1, le=60)
    refresh_token_days: int = Field(default=30, ge=1, le=365)
    # Off on a private server, so only people added by an admin get in.
    signup_open: bool = True

    # Webhooks may only call public https addresses (see services/webhooks/addresses.py). True only
    # for development, to receive them on this laptop.
    webhook_allow_private: bool = False
    webhook_worker: bool = True  # sends webhook events in the background

    # Shared rate-limit counts. Empty: counted in this process only (fine for one server).
    redis_url: str | None = None
    # Razorpay (S3). Empty: billing is off and everyone has the free plan. Use test-mode keys
    # (they start with rzp_test_) until you are ready to take real payments.
    razorpay_key_id: str | None = None
    razorpay_key_secret: SecretStr | None = None
    razorpay_webhook_secret: SecretStr | None = None
    razorpay_plan_pro: str | None = None  # plan ids from the Razorpay dashboard
    razorpay_plan_team: str | None = None

    llm_provider: ProviderName = "groq"
    llm_model: str | None = None  # None uses the default in services/llm/factory.py
    # Off unless set, because it sends the text to a second company.
    llm_fallback_provider: ProviderName | None = None
    llm_fallback_model: str | None = None
    # Off unless set, because it stores text on disk. Relative to the repository.
    llm_cache_dir: Path | None = None
    groq_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    # Starting trust of a new source, by type. Existing sources keep their own score.
    trust_system_log: float = Field(default=0.9, ge=0, le=1)
    trust_api: float = Field(default=0.8, ge=0, le=1)
    trust_document: float = Field(default=0.7, ge=0, le=1)
    trust_user_chat: float = Field(default=0.6, ge=0, le=1)
    trust_web: float = Field(default=0.4, ge=0, le=1)

    # Change one with, for example, RESOLUTION__REJECT_MAX_TRUST=0.4
    resolution: ResolutionLimits = Field(default_factory=ResolutionLimits)
    retrieval: RetrievalLimits = Field(default_factory=RetrievalLimits)

    @property
    def trust_defaults(self) -> TrustDefaults:
        return TrustDefaults(
            system_log=self.trust_system_log,
            api=self.trust_api,
            document=self.trust_document,
            user_chat=self.trust_user_chat,
            web=self.trust_web,
        )

    @property
    def database_url(self) -> URL:
        # URL.create escapes special characters in the password for us.
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
