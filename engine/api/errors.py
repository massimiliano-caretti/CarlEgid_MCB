"""
The one error body of the engine's HTTP API (AR-13):

    {"detail": <as before>, "detail_key"/"detail_params": <when translatable>,
     "error": {"code": "not_found", "message": "Conversation not found"}}

"detail" (and its translation fields) stays exactly what every client reads today; "error" is added beside it, so a
new client reads one shape whatever the route. The code is derived from the HTTP status (ERROR_CODES), the message is
the detail's text (for a validation error, the first problem with its location). The OpenAI / Anthropic compatible
routes (/v1) keep the error body of the API they imitate.
"""

from __future__ import annotations

import logging
from http import HTTPStatus
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from engine.core.i18n import localization_fields, msg

logger = logging.getLogger(__name__)

ERROR_CODES = {
    400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "method_not_allowed",
    409: "conflict", 410: "gone", 413: "too_large", 415: "unsupported_media_type", 422: "invalid_request",
    423: "locked", 429: "rate_limited", 500: "internal_error", 501: "not_implemented", 502: "bad_gateway",
    503: "unavailable", 504: "timeout", 507: "insufficient_storage",
}


def error_code(status: int) -> str:
    return ERROR_CODES.get(status) or f"http_{status}"


def _message(status: int, detail: Any) -> str:
    if isinstance(detail, str) and detail:
        return str(detail)
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return f"HTTP {status}"


def error_body(status: int, detail: Any, message: str | None = None) -> dict[str, Any]:
    """The error body of an HTTP status and its detail (a str, a msg() text, or any JSON value)."""
    return {"detail": detail, **localization_fields(detail, "detail_"),
            "error": {"code": error_code(status), "message": message or _message(status, detail)}}


SECRET_FIELDS = frozenset({"secret", "client_secret", "token", "password", "api_key", "refresh_token"})


def _without_secrets(errors: Any) -> list[dict[str, Any]]:
    """
    Validation errors without the value of a secret field: FastAPI echoes the refused input ("input"), which for a
    secret field, or a body holding one, would send the secret back (and into any log of the answer).
    """
    cleaned = []
    for error in errors or []:
        error = dict(error)
        loc = error.get("loc") or ()
        value = error.get("input")
        if loc and str(loc[-1]) in SECRET_FIELDS:
            error["input"] = "(hidden)"
        elif isinstance(value, dict) and SECRET_FIELDS & set(value):
            error["input"] = {key: "(hidden)" if key in SECRET_FIELDS else item for key, item in value.items()}
        cleaned.append(error)
    return cleaned


def _validation_message(errors: list[dict[str, Any]]) -> str:
    if not errors:
        return "Invalid request"
    first = errors[0]
    where = ".".join(str(part) for part in first.get("loc") or ())
    text = str(first.get("msg") or "Invalid request")
    return f"{where}: {text}" if where else text


def _ollama_address(app: FastAPI, exc: httpx.TransportError) -> str | None:
    """Ollama's address when the call that failed was for Ollama; None for any other program or site."""
    services = getattr(app.state, "services", None)
    try:
        base = httpx.URL(services.settings.ollama.base_url)
        asked = exc.request.url
    except (AttributeError, RuntimeError, TypeError, httpx.InvalidURL):    # RuntimeError: an error without its request
        return None
    return str(base).rstrip("/") if (asked.host, asked.port) == (base.host, base.port) else None


def install_error_handlers(app: FastAPI) -> None:
    """HTTP errors (HTTPException, msg() details translatable) and request validation errors with the one body."""

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, exc: StarletteHTTPException):
        return JSONResponse(error_body(exc.status_code, exc.detail), status_code=exc.status_code,
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc: RequestValidationError):
        errors = jsonable_encoder(_without_secrets(exc.errors()))   # FastAPI's own "detail", secrets left out
        return JSONResponse(error_body(422, errors, _validation_message(errors)), status_code=422)

    @app.exception_handler(httpx.TransportError)
    async def ollama_unreachable(request, exc: httpx.TransportError):
        """Ollama off, whatever the route: the same clear 503 as the model list, not an internal error. A failed call to
        anything else stays an unhandled error: its route must say what did not answer."""
        address = _ollama_address(app, exc)
        if address is None:
            raise exc
        logger.warning("%s %s: Ollama does not answer at %s (%s)", request.method, request.url.path, address,
                       type(exc).__name__)
        return JSONResponse(error_body(503, msg("Ollama does not answer at {url}", url=address)), status_code=503)
