"""All settings come from environment variables (or .env). Nothing secret lives in code."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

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

    # Either one DATABASE_URL (what Neon, Supabase and Render give you) or the parts below.
    postgres_url: SecretStr | None = Field(default=None, validation_alias="DATABASE_URL")
    postgres_user: str | None = None
    postgres_password: SecretStr | None = Field(default=None, min_length=1)
    postgres_db: str | None = None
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
    # Runs the background work (jobs, webhook events) inside the API process. Free hosts charge for
    # a second process; with money for one, set false and run `python -m app.worker` beside it.
    worker_in_api: bool = True

    # Origins of websites whose pages may call the API directly from a browser (CORS), for example
    # https://app.example.com. Empty: none; the dashboard calls the API from its server instead.
    cors_origins: list[str] = []
    # Errors to Sentry (sentry.io). Empty: off. Nothing a person sent is included.
    sentry_dsn: SecretStr | None = None
    sentry_traces_rate: float = Field(default=0.0, ge=0, le=1)
    # /metrics answers only with "Authorization: Bearer <this>". Empty: /metrics is off.
    metrics_token: SecretStr | None = None
    # Answers to the same question are reused while nothing in the workspace changed.
    query_cache_seconds: int = Field(default=600, ge=0, le=86_400)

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

    @model_validator(mode="after")
    def _database_is_set(self) -> "Settings":
        if self.postgres_url is None and not (
            self.postgres_user and self.postgres_password and self.postgres_db
        ):
            raise ValueError(
                "Set DATABASE_URL, or POSTGRES_USER, POSTGRES_PASSWORD and POSTGRES_DB"
            )
        return self

    @property
    def database_ssl(self) -> str | None:
        """The sslmode of DATABASE_URL (hosted databases need "require"), for asyncpg."""
        if self.postgres_url is None:
            return None
        mode = make_url(self.postgres_url.get_secret_value()).query.get("sslmode")
        return str(mode) if isinstance(mode, str) else None

    @property
    def database_url(self) -> URL:
        if self.postgres_url is not None:
            url = make_url(self.postgres_url.get_secret_value())
            # asyncpg takes SSL as a separate argument and knows no channel_binding.
            query = {k: v for k, v in url.query.items() if k not in ("sslmode", "channel_binding")}
            return url.set(drivername="postgresql+asyncpg", query=query)
        assert self.postgres_password is not None  # checked above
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
