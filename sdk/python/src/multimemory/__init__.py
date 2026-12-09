"""MultiMemory: a conflict-aware, time-aware memory API for AI agents and chatbots."""

from multimemory.client import AsyncClient, Client
from multimemory.errors import (
    AuthenticationError,
    ConflictError,
    InvalidRequestError,
    MultiMemoryError,
    NotFoundError,
    PermissionDeniedError,
    PlanLimitError,
    RateLimitError,
    ServiceUnavailableError,
)
from multimemory.webhooks import verify as verify_webhook

__version__ = "0.1.0"
__all__ = [
    "AsyncClient",
    "AuthenticationError",
    "Client",
    "ConflictError",
    "InvalidRequestError",
    "MultiMemoryError",
    "NotFoundError",
    "PermissionDeniedError",
    "PlanLimitError",
    "RateLimitError",
    "ServiceUnavailableError",
    "verify_webhook",
]
