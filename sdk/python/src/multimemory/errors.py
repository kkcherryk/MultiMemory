"""Errors of the MultiMemory API, as Python exceptions you can catch by kind."""


class MultiMemoryError(Exception):
    """Anything the API refused, or a server that cannot be reached (status 0)."""

    def __init__(self, message: str, status: int = 0, code: str = "", request_id: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.request_id = request_id  # quote it when you report a problem


class AuthenticationError(MultiMemoryError):
    """401: the API key is missing, wrong or revoked."""


class PermissionDeniedError(MultiMemoryError):
    """403: for example a read-only key that tried to teach."""


class NotFoundError(MultiMemoryError):
    """404: no such thing in this workspace."""


class ConflictError(MultiMemoryError):
    """409: for example a conflict that someone else already resolved."""


class InvalidRequestError(MultiMemoryError):
    """422: the request breaks a rule; `str(error)` and the API's details say which."""


class PlanLimitError(MultiMemoryError):
    """402: the workspace's plan is used up for this month. The message says which limit."""


class RateLimitError(MultiMemoryError):
    """429: too many requests a minute. Wait `retry_after` seconds."""

    retry_after: int = 60


class ServiceUnavailableError(MultiMemoryError):
    """502 or 503: the LLM or the database is busy or down. Try again later."""


KINDS: dict[int, type[MultiMemoryError]] = {
    401: AuthenticationError,
    402: PlanLimitError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    422: InvalidRequestError,
    429: RateLimitError,
    502: ServiceUnavailableError,
    503: ServiceUnavailableError,
}
