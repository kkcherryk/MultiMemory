"""Signing events, so a receiver can prove that an event came from MultiMemory, unchanged.

The header looks like:  MultiMemory-Signature: t=1765280000,v1=<hex>
v1 is HMAC-SHA256 with the webhook's secret over "<t>.<body>". The time is signed too, so an old
event that someone recorded cannot be sent again later: receivers refuse old timestamps.
"""

import hashlib
import hmac
import secrets

SECRET_PREFIX = "whsec_"
HEADER = "MultiMemory-Signature"
TOLERANCE = 300  # seconds a receiver should accept


def new_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def sign(secret: str, body: bytes, timestamp: int) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def verify(secret: str, body: bytes, header: str, now: int, tolerance: int = TOLERANCE) -> bool:
    """What a receiver does. The SDK has the same function for apps that use it."""
    parts = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    try:
        timestamp = int(parts["t"])
    except (KeyError, ValueError):
        return False
    if abs(now - timestamp) > tolerance:
        return False
    expected = sign(secret, body, timestamp).split("v1=", 1)[1]
    # compare_digest takes the same time whatever matches, so the signature cannot be guessed
    # byte by byte from response times.
    return hmac.compare_digest(expected, parts.get("v1", ""))
