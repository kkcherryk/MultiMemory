"""One format for every error. Messages never repeat what the caller sent."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException

from app.schemas.api import ErrorBody, ErrorResponse
from app.services.auth.accounts import AccountError, AuthError, ForbiddenError
from app.services.billing.provider import (
    BillingError,
    BillingSignatureError,
    BillingStateError,
)
from app.services.billing.ratelimit import RateLimitedError
from app.services.billing.usage import PlanLimitError
from app.services.extraction.batch import BatchFormatError
from app.services.llm.provider import LLMConfigError, LLMOutputError, LLMUnavailableError
from app.services.resolution.human import ChangedError, ResolveError
from app.services.store.errors import RecordNotFoundError
from app.services.webhooks.addresses import WebhookError

CODES = {404: "not_found", 405: "method_not_allowed", 415: "unsupported_media_type"}


def error_json(
    status: int, code: str, message: str, request_id: str, details: list[str] | None = None
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, details=details or [], request_id=request_id)
    )
    return JSONResponse(body.model_dump(), status_code=status)


def add_error_handlers(app: FastAPI) -> None:
    # Errors whose message is written by us and safe to show.
    shown: list[tuple[type[Exception], int, str]] = [
        (RecordNotFoundError, 404, "not_found"),
        (ForbiddenError, 403, "forbidden"),
        (AccountError, 409, "account_problem"),
        (WebhookError, 422, "bad_webhook"),
        (PlanLimitError, 402, "plan_limit"),
        (BillingError, 503, "billing_unavailable"),
        (BillingSignatureError, 400, "bad_signature"),
        (BillingStateError, 409, "billing_conflict"),
        (BatchFormatError, 400, "bad_file"),
        (ChangedError, 409, "changed"),
        (ResolveError, 422, "cannot_resolve"),
        (LLMOutputError, 502, "llm_bad_output"),
        (LLMUnavailableError, 503, "llm_unavailable"),
        (LLMConfigError, 503, "llm_not_configured"),
    ]
    for kind, status, code in shown:
        app.add_exception_handler(kind, _shown(status, code))
    app.add_exception_handler(AuthError, _unauthorized)
    app.add_exception_handler(RateLimitedError, _too_many)
    for lost in (OperationalError, InterfaceError, OSError):
        app.add_exception_handler(lost, _database)
    app.add_exception_handler(RequestValidationError, _invalid)
    app.add_exception_handler(HTTPException, _http)


def _shown(status: int, code: str):  # type: ignore[no-untyped-def]  # noqa: ANN202
    def handle(request: Request, error: Exception) -> JSONResponse:
        return error_json(status, code, str(error), request.state.request_id)

    return handle


def _unauthorized(request: Request, error: Exception) -> JSONResponse:
    response = error_json(401, "unauthorized", str(error), request.state.request_id)
    response.headers["www-authenticate"] = "Bearer"
    return response


def _too_many(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RateLimitedError)
    response = error_json(429, "rate_limited", str(error), request.state.request_id)
    response.headers["retry-after"] = str(error.retry_after)
    return response


def _database(request: Request, error: Exception) -> JSONResponse:
    message = "The database cannot be reached."
    return error_json(503, "database_unavailable", message, request.state.request_id)


def _invalid(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError | ValidationError)
    # Where and why, but not the value: it can be private text.
    details = [
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors()[:10]
    ]
    message = "The request is not valid."
    return error_json(422, "invalid_request", message, request.state.request_id, details)


def _http(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)
    code = CODES.get(error.status_code, "error")
    response = error_json(error.status_code, code, str(error.detail), request.state.request_id)
    response.headers.update(error.headers or {})
    return response
