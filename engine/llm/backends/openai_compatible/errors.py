"""
The failures of a remote OpenAI-compatible endpoint, as the errors the chat shows (a localizable `text`).

They are OllamaError subclasses, so every caller that handles a failed model call handles them, and never
ModelTimeoutError / BackendInterrupted: the agent loop's retry (engine/agents/loop/model_stall.py) reloads LOCAL models
and has nothing to do for a remote one. A remote model is never silently replaced by a local one.
"""

from __future__ import annotations

import json

from engine.core.i18n import msg
from engine.llm.backends.interruptions import OllamaError

AUTH, NOT_FOUND, RATE_LIMITED, SERVER, UNREACHABLE, TIMEOUT, STOPPED, NOT_CONFIGURED, REFUSED_URL = (
    "auth", "not_found", "rate_limited", "server", "unreachable", "timeout", "stopped", "not_configured", "refused_url")
CONTEXT_WORDS = ("context_length_exceeded", "maximum context length", "context length", "context window",
                 "too many tokens", "prompt is too long")


class RemoteModelError(OllamaError):
    """A request to a remote model failed: kind (above), the HTTP status when there was one, `text` for the chat."""

    def __init__(self, kind: str, text, status: int = 0, retry_after_s: float | None = None):
        super().__init__(str(text))
        self.kind, self.text, self.status, self.retry_after_s = kind, text, int(status or 0), retry_after_s


# --------------------------------------------------------------------------- #
# From an answer
# --------------------------------------------------------------------------- #

def error_detail(body: str) -> str:
    """The provider's message: {"error": {"message": ...}} / {"error": "..."} / {"detail": ...}, else the text (cut)."""
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return (body or "").strip()[:300]
    if isinstance(data, dict):
        error = data.get("error", data.get("detail"))
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or error)[:300]
        if error:
            return str(error)[:300]
    return str(data)[:300]


def is_context_overflow(status: int, detail: str) -> bool:
    text = (detail or "").lower()
    return status in (400, 413, 422) and any(word in text for word in CONTEXT_WORDS)


def from_status(endpoint: str, model: str, status: int, body: str, retry_after_s: float | None = None) -> RemoteModelError:
    detail = error_detail(body)
    if status in (401, 403):
        return RemoteModelError(AUTH, msg("The remote endpoint {endpoint} refused the request ({status}): check its "
                                          "API key", endpoint=endpoint, status=status), status)
    if status == 404:
        return RemoteModelError(NOT_FOUND, msg("The remote model {model} was not found at {endpoint}", model=model,
                                               endpoint=endpoint), status)
    if status == 429:
        wait = int(retry_after_s) if retry_after_s is not None else 0
        return RemoteModelError(RATE_LIMITED, msg("The remote endpoint {endpoint} is limiting the requests (rate "
                                                  "limit): try again in {seconds} s", endpoint=endpoint,
                                                  seconds=max(1, wait) if wait else 60), status, retry_after_s)
    return RemoteModelError(SERVER, msg("The remote endpoint {endpoint} answered {status}: {detail}", endpoint=endpoint,
                                        status=status, detail=detail or "-"), status)


def unreachable(endpoint: str, error: Exception) -> RemoteModelError:
    return RemoteModelError(UNREACHABLE, msg("The remote endpoint {endpoint} cannot be reached: {error}",
                                             endpoint=endpoint, error=type(error).__name__))


def timed_out(endpoint: str) -> RemoteModelError:
    return RemoteModelError(TIMEOUT, msg("The remote endpoint {endpoint} did not answer in time", endpoint=endpoint))


def stopped(endpoint: str, detail: str) -> RemoteModelError:
    return RemoteModelError(STOPPED, msg("The remote endpoint {endpoint} stopped in the middle of the answer: {detail}",
                                         endpoint=endpoint, detail=str(detail)[:300] or "-"))


def not_configured(endpoint: str) -> RemoteModelError:
    return RemoteModelError(NOT_CONFIGURED, msg("The remote endpoint {endpoint} has no address: store it with PUT "
                                                "/api/models/remote/{endpoint}/secret or set "
                                                "remote_models.endpoints.{endpoint}.base_url", endpoint=endpoint))


def no_key(endpoint: str) -> RemoteModelError:
    return RemoteModelError(NOT_CONFIGURED, msg("No API key is stored for {endpoint}: add it in Settings > Models > "
                                                "Remote providers", endpoint=endpoint))


def refused_url(endpoint: str, reason: str) -> RemoteModelError:
    return RemoteModelError(REFUSED_URL, msg("The address of the remote endpoint {endpoint} is refused: {reason}",
                                             endpoint=endpoint, reason=reason))


__all__ = ["AUTH", "NOT_CONFIGURED", "NOT_FOUND", "RATE_LIMITED", "REFUSED_URL", "RemoteModelError", "SERVER", "STOPPED",
           "TIMEOUT", "UNREACHABLE", "error_detail", "from_status", "is_context_overflow", "no_key",
           "not_configured", "refused_url", "stopped", "timed_out", "unreachable"]
