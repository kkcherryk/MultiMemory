"""Passwords, tokens and keys, without a database."""

from datetime import timedelta
from uuid import uuid4

import jwt
import pytest
from pydantic import ValidationError

from app.schemas.auth import LogIn, SignUp
from app.services.auth.secrets import (
    KEY_PREFIX,
    check_password,
    digest,
    hash_password,
    make_access_token,
    new_api_key,
    new_token,
    read_access_token,
    utc_now,
)

SECRET = "a-test-secret-that-is-long-enough-for-hs256"


def test_password_hash_is_salted_and_checks() -> None:
    first, second = hash_password("correct horse"), hash_password("correct horse")
    assert first != second  # a new salt each time, so equal passwords look different
    assert first.startswith("$argon2id$")
    assert "correct horse" not in first
    assert check_password("correct horse", first)
    assert not check_password("wrong horse", first)


def test_unknown_user_and_broken_hash_fail_safely() -> None:
    assert not check_password("anything", None)
    assert not check_password("anything", "not a hash")


def test_access_token_round_trip() -> None:
    user = uuid4()
    token = make_access_token(user, SECRET, 15, utc_now())
    assert read_access_token(token, SECRET) == user


@pytest.mark.parametrize(
    "change",
    ["expired", "other_secret", "none_algorithm", "refresh_type", "garbage", "other_issuer"],
)
def test_bad_access_tokens_are_refused(change: str) -> None:
    user, now = uuid4(), utc_now()
    claims = {"sub": str(user), "iss": "multimemory", "typ": "access", "iat": now}
    claims["exp"] = now + timedelta(minutes=15)
    secret = SECRET
    algorithm = "HS256"
    if change == "expired":
        token = make_access_token(user, SECRET, 15, now - timedelta(hours=1))
    else:
        if change == "other_secret":
            secret = "someone-else-s-secret-that-is-long-enough"
        if change == "refresh_type":
            claims["typ"] = "refresh"
        if change == "other_issuer":
            claims["iss"] = "evil"
        if change == "none_algorithm":
            algorithm = "none"
        key = secret if algorithm != "none" else ""
        token = jwt.encode(claims, key, algorithm=algorithm)
        if change == "garbage":
            token = "not.a.token"
    assert read_access_token(token, SECRET) is None


def test_random_tokens_and_keys() -> None:
    assert len({new_token() for _ in range(50)}) == 50
    key = new_api_key()
    assert key.startswith(KEY_PREFIX) and len(key) > 40
    assert digest(key) == digest(key) and len(digest(key)) == 32
    assert digest(key) != digest(new_api_key())


def test_sign_up_rules() -> None:
    good = {"email": "Ann@Example.com", "password": "long enough!", "name": "Ann"}
    assert SignUp.model_validate(good).workspace_name == "My workspace"
    for bad in (
        {"email": "no-at-sign"},
        {"email": "a@nodot"},
        {"email": "a b@x.com"},
        {"password": "short"},
        {"password": "x" * 129},
        {"name": "   "},
    ):
        with pytest.raises(ValidationError):
            SignUp.model_validate({**good, **bad})
    with pytest.raises(ValidationError):
        LogIn.model_validate({"email": "a@x.com", "password": ""})
