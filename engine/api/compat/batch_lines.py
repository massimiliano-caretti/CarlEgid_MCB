"""
The requests of a /v1 batch (A63-07): the JSONL checked at creation, and one request run as its own route runs it.

  parse(text, endpoint, limit)   the lines of OpenAI's batch input format, each
                                 {"custom_id", "method": "POST", "url": "/v1/chat/completions" | "/v1/responses",
                                  "body": {...}}; every line's url is the batch's endpoint, custom_id is unique, the
                                 body names a local model. A wrong line refuses the whole batch at once, with its line
                                 number and why (never accepted and failed later). Refused in a batch: the "carlegid"
                                 agent (its turns need a chat and a person to answer its permission requests),
                                 stream, background, store and previous_response_id (a batch request stands alone)
  run(services, endpoint, body)  the request through the SAME functions as its route (responses.forward_to_model;
                                 openai.forward_to_ollama or the llama-server forward), never streamed:
                                 (HTTP status, response body). A model that fails answers its error body; nothing here
                                 raises except cancellation
"""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import HTTPException
from fastapi.responses import Response

from engine.api.compat.common import AGENT_MODEL_ID, MALFORMED_ERRORS
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

CHAT, RESPONSES = "/v1/chat/completions", "/v1/responses"
ENDPOINTS = (CHAT, RESPONSES)
MAX_CUSTOM_ID = 512
MAX_INPUT_BYTES = 50 * 1024 * 1024
REFUSED_FIELDS = {"stream": "a batch answer is never streamed", "background": "a batch request already runs later",
                  "store": "a batch request is not stored as a response",
                  "previous_response_id": "a batch request stands alone"}


class InputError(ValueError):
    def __init__(self, message: str, param: str = "input"):
        super().__init__(message)
        self.param = param


def _line(number: int, raw: Any, endpoint: str, seen: set[str]) -> dict:
    where = f"line {number}"
    if not isinstance(raw, dict):
        raise InputError(f"{where}: a JSON object is required")
    custom_id = raw.get("custom_id")
    if not isinstance(custom_id, str) or not custom_id.strip() or len(custom_id) > MAX_CUSTOM_ID:
        raise InputError(f"{where}: custom_id must be a non-empty string of at most {MAX_CUSTOM_ID} characters")
    if custom_id in seen:
        raise InputError(f"{where}: custom_id {custom_id!r} is used twice")
    if str(raw.get("method") or "POST").upper() != "POST":
        raise InputError(f"{where}: method must be POST")
    if raw.get("url", endpoint) != endpoint:
        raise InputError(f"{where}: url must be the batch's endpoint {endpoint}")
    body = raw.get("body")
    if not isinstance(body, dict) or not isinstance(body.get("model"), str) or not body["model"].strip():
        raise InputError(f"{where}: body must be an object naming its model")
    if body["model"] == AGENT_MODEL_ID:
        raise InputError(f"{where}: the {AGENT_MODEL_ID} agent does not run in a batch: name a local model")
    for name, reason in REFUSED_FIELDS.items():
        if body.get(name) not in (None, False):
            raise InputError(f"{where}: body.{name} is not supported ({reason})")
    seen.add(custom_id)
    return {"custom_id": custom_id, "method": "POST", "url": endpoint, "body": body}


def parse(text: str, endpoint: str, limit: int) -> list[dict]:
    if endpoint not in ENDPOINTS:
        raise InputError(f"endpoint must be one of {', '.join(ENDPOINTS)}", param="endpoint")
    requests, seen = [], set()
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            raise InputError(f"line {number}: not valid JSON") from None
        requests.append(_line(number, raw, endpoint, seen))
        if len(requests) > limit:
            raise InputError(f"at most {limit} requests in one batch")
    if not requests:
        raise InputError("the input has no request")
    return requests


def from_objects(items: Any, endpoint: str, limit: int) -> list[dict]:
    """The same checks for an inline JSON list of request objects (the JSONL lines as a list)."""
    if not isinstance(items, list):
        raise InputError("input must be JSONL text or a list of request objects")
    return parse("\n".join(json.dumps(item) for item in items), endpoint, limit)


def _error_body(status: int, message: str, code: str | None = None) -> dict:
    kind = "server_error" if status >= 500 else "invalid_request_error"
    return {"error": {"message": str(message)[:2000], "type": kind, "param": None, "code": code}}


def _decoded(response: Response) -> tuple[int, dict]:
    try:
        body = json.loads(bytes(response.body))
    except (ValueError, TypeError, AttributeError):
        body = None
    if not isinstance(body, dict):
        body = _error_body(response.status_code or 502, "the model's answer was not a JSON object")
    return response.status_code, body


async def run(services: ModelAccess, endpoint: str, body: dict) -> tuple[int, dict]:
    """(status, body) of one request, as its route would answer it without streaming."""
    body = {**body, "stream": False}
    try:
        if endpoint == RESPONSES:
            from engine.api.compat import responses

            answer = await responses.forward_to_model({**body, "store": False}, services)
        else:
            from engine.api.compat import openai
            from engine.api.compat.local_forward import served_by_llamacpp

            if served_by_llamacpp(services, body):
                answer = await openai._to_llamacpp(body, services)
            else:
                answer = await openai.forward_to_ollama(body, services)
    except HTTPException as exc:
        return exc.status_code, _error_body(exc.status_code, str(exc.detail),
                                            "model_not_found" if exc.status_code == 404 else None)
    except MALFORMED_ERRORS as exc:
        return 400, _error_body(400, f"malformed request: {exc}")
    except Exception as exc:                          # the model's own failure: this request fails, the batch goes on
        logger.warning("Batch request failed: %s", exc)
        return 500, _error_body(500, f"{type(exc).__name__}: {exc}", "server_error")
    if isinstance(answer, Response):
        return _decoded(answer)
    if isinstance(answer, dict) and answer.get("status") == "failed":    # a Responses stream that failed midway
        return 500, answer
    return 200, answer if isinstance(answer, dict) else _error_body(502, "no answer")
