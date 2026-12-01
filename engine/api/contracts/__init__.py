"""
Response contracts of the HTTP API (AR-13): one pydantic model per public JSON answer, given to the route with
`**typed(Model)`. They document the answer in the OpenAPI document (docs/openapi.json) and check it on the way out.

The rules that keep every client working:
  - extra="allow" on every model: a field the model does not declare still reaches the client unchanged, so a model
    lists the fields the clients rely on, never all of them;
  - response_model_exclude_unset: an optional field the route did not send is not added (no new "null" keys);
  - declared types are the ones the route sends (Number = int or float kept as it is: 1 stays 1, 1.0 stays 1.0);
    tests/support/response_contract_guard.py compares, in every test that calls a typed route, the answer with what
    the route would have sent without its model, and fails the test on any difference;
  - files and Server-Sent Events are out of scope (the stream contract is engine/core/stream_event_types.py).

Wave 1 types the JSON routes the external clients call (CLI, python-client, VS Code, JetBrains, browser extension:
engine/api/openapi_contract.py EXTERNAL_CLIENTS); wave 2 the first routes only the web interface calls (documents,
memory, to-do items, activity, folder rules); wave 3 the engine's settings, accounts, the per-chat tools, the
library, run records, canvas, automations, channels, record mode and the model menu; wave 4 the chat state, media
jobs, project knowledge, the integrations, the owner's maintenance pages, packages and devices. The web-only
operations left untyped are files and streams only, each listed with its reason in
tests/support/untyped_web_operations.json, a list that only shrinks.
"""

from __future__ import annotations

from typing import Any, Union

from pydantic import BaseModel, ConfigDict

Number = Union[int, float]             # smart union: an int stays an int, a float a float


class Contract(BaseModel):
    """Base of every response model: undeclared fields pass through unchanged."""

    model_config = ConfigDict(extra="allow")


class ErrorDetail(Contract):
    code: str                          # derived from the HTTP status (engine/api/errors.py ERROR_CODES)
    message: str


class ErrorBody(Contract):
    """The one error body (engine/api/errors.py); "detail" is what every client read before "error" existed."""

    detail: Any
    error: ErrorDetail


ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    "4XX": {"model": ErrorBody, "description": "Refused: detail (+ detail_key / detail_params) and error {code, message}"},
}


def typed(model: Any) -> dict[str, Any]:
    """Route keyword arguments of a typed answer: `@router.get("/x", **typed(Model))`."""
    return {"response_model": model, "response_model_exclude_unset": True, "responses": ERROR_RESPONSES}
