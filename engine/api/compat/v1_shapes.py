"""
OpenAI request and response shapes shared by the /v1 endpoints beyond chat (UNS-21: completions, embeddings,
images, audio). The contracts follow the OpenAI API's OpenAPI specification, version 2.3.0
(github.com/openai/openai-openapi): field names, objects, enums and the error body
{"error": {"message", "type", "param", "code"}}.

  invalid(message, param)        400 invalid_request_error (a field the client got wrong)
  unavailable(message)           503 server_error (a backend that is not there or not running now)
  note_usage(request, p, c)      the token counts the API monitor shows (engine/api/compat/monitor.py), set by the
                                 route that knows them, so the monitor never reads a body to find them
"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

SPEC_VERSION = "2.3.0"


def error(message: str, status: int, kind: str = "invalid_request_error", param: str | None = None,
          code: str | None = None, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"message": str(message)[:2000], "type": kind, "param": param, "code": code}},
                        status_code=status, headers=headers)


def invalid(message: str, param: str | None = None, code: str | None = None) -> JSONResponse:
    return error(message, 400, param=param, code=code)


def unavailable(message: str, status: int = 503) -> JSONResponse:
    return error(message, status, kind="server_error")


def note_usage(request: Request, prompt_tokens: int = 0, completion_tokens: int = 0) -> None:
    request.state.v1_tokens = (int(prompt_tokens or 0), int(completion_tokens or 0))
