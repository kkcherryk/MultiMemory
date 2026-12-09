import pytest
from pydantic import ValidationError

from app.core.config import Settings

REQUIRED = {
    "postgres_user": "u",
    "postgres_password": "p@ss/word",
    "postgres_db": "d",
    "jwt_secret": "x" * 32,
}


def build(**overrides: object) -> Settings:
    return Settings.model_validate({**REQUIRED, **overrides})


@pytest.mark.parametrize(
    "name", ["POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "JWT_SECRET"]
)
def test_missing_required_setting_fails(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(name)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize(
    "bad", [{"environment": "prod"}, {"postgres_port": 0}, {"jwt_secret": "short"}]
)
def test_invalid_value_fails(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        build(**bad)


def test_password_special_characters_survive() -> None:
    url = build().database_url
    assert url.password == "p@ss/word"
    assert "p%40ss%2Fword" in url.render_as_string(hide_password=False)


def test_password_is_hidden_when_printed() -> None:
    settings = build()
    assert "p@ss/word" not in repr(settings)
    assert "p%40ss%2Fword" not in str(settings.database_url)


def test_one_database_url_is_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://neon:p%40ss@ep-1.neon.tech/main?sslmode=require&channel_binding=require",
    )
    settings = Settings(_env_file=None, jwt_secret="x" * 32)
    url = settings.database_url
    assert (url.drivername, url.username, url.password, url.host, url.database) == (
        "postgresql+asyncpg",
        "neon",
        "p@ss",
        "ep-1.neon.tech",
        "main",
    )
    assert dict(url.query) == {}
    assert settings.database_ssl == "require"
    assert "p@ss" not in repr(settings)
