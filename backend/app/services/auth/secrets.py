"""Passwords, tokens and keys: how each one is made, stored and checked.

Two kinds of hashing, on purpose:
- Passwords are chosen by people and can be guessed, so they get Argon2: slow and memory-hungry,
  which makes guessing millions of them expensive.
- Refresh tokens and API keys are 256 random bits that nobody can guess, so a fast SHA-256 is
  enough, and it lets us find the row by its hash in one index lookup.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

ISSUER = "multimemory"
ALGORITHM = "HS256"
KEY_PREFIX = "mmk_"  # so a leaked key can be recognised, for example by secret scanners

_hasher = PasswordHasher()  # RFC 9106 settings: 3 passes over 64 MiB
# Checked when the email is unknown, so a wrong email takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password(password: str, stored: str | None) -> bool:
    try:
        return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored: str) -> bool:
    """True after the settings above get stronger, so old hashes are upgraded at login."""
    return _hasher.check_needs_rehash(stored)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def make_access_token(user_id: UUID, secret: str, minutes: int, now: datetime) -> str:
    claims = {
        "sub": str(user_id),
        "iss": ISSUER,
        "typ": "access",
        "iat": now,
        "exp": now + timedelta(minutes=minutes),
    }
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def read_access_token(token: str, secret: str) -> UUID | None:
    """The user id, or None if the token is forged, expired or not an access token."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[ALGORITHM],  # never trust the algorithm written in the token itself
            issuer=ISSUER,
            options={"require": ["sub", "exp", "iat", "iss"]},
        )
        if claims.get("typ") != "access":
            return None
        return UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError):
        return None


def utc_now() -> datetime:
    return datetime.now(UTC)
