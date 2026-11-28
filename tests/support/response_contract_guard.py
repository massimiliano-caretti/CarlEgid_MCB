"""
The response-contract guard of the test suite (AR-13): a typed route answers exactly what it answered untyped.

Installed for the whole session by tests/conftest.py, it wraps fastapi.routing.serialize_response: every answer of a
route with a response model (engine/api/contracts, `**typed(Model)`) is also serialised the way FastAPI does without
a model (jsonable_encoder), and the two JSON documents are compared key by key and type by type (1 is not 1.0, true is
not 1). A difference (a field dropped, a value coerced, a default added) or a response that fails its model is
recorded and fails the test at teardown naming the route's model; the answer itself is left as the route made it.
So every test of the suite that calls a typed route checks its contract, and a model can never silently change what
a client receives.
"""

from __future__ import annotations

import json
import math
import threading
from typing import Any

import fastapi.routing
import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import ResponseValidationError

_ORIGINAL: dict[str, Any] = {}
_LOCK = threading.Lock()
VIOLATIONS: list[str] = []


def _finite(value: Any) -> Any:
    """NaN / infinity as null: what pydantic writes for them (json.dumps would write invalid JSON)."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_finite(item) for item in value]
    return value


def canonical(value: Any) -> str:
    return json.dumps(_finite(value), sort_keys=True, ensure_ascii=False)


def first_difference(typed: Any, plain: Any, where: str = "$") -> str | None:
    """The first place where two JSON values differ (keys, types, values), or None."""
    if type(typed) is not type(plain):
        return f"{where}: {type(plain).__name__} {plain!r:.80} became {type(typed).__name__} {typed!r:.80}"
    if isinstance(plain, dict):
        for key in plain.keys() - typed.keys():
            return f"{where}.{key}: dropped by the model"
        for key in typed.keys() - plain.keys():
            return f"{where}.{key}: added by the model"
        for key in plain:
            found = first_difference(typed[key], plain[key], f"{where}.{key}")
            if found:
                return found
        return None
    if isinstance(plain, list):
        if len(plain) != len(typed):
            return f"{where}: {len(plain)} items became {len(typed)}"
        for index, (left, right) in enumerate(zip(typed, plain)):
            found = first_difference(left, right, f"{where}[{index}]")
            if found:
                return found
        return None
    return None if typed == plain else f"{where}: {plain!r:.80} became {typed!r:.80}"


def _record(text: str) -> None:
    with _LOCK:
        VIOLATIONS.append(text)


async def _checked(*, field=None, response_content: Any, **options: Any) -> Any:
    original = _ORIGINAL["serialize_response"]
    try:
        result = await original(field=field, response_content=response_content, **options)
    except ResponseValidationError as exc:
        _record(f"{getattr(field, 'name', '?')}: the answer does not fit its model: {exc.errors()[:2]}")
        raise
    if field is None or options.get("include") or options.get("exclude"):
        return result
    try:
        plain = json.loads(canonical(jsonable_encoder(response_content)))
    except Exception:                                  # unserialisable without the model: not a regression
        return result
    typed = json.loads(result) if isinstance(result, (bytes, bytearray, str)) else json.loads(canonical(result))
    difference = first_difference(typed, plain)
    if difference:
        _record(f"{getattr(field, 'name', '?')}: {difference}")
    return result


def install() -> None:
    if not _ORIGINAL:
        _ORIGINAL["serialize_response"] = fastapi.routing.serialize_response
        fastapi.routing.serialize_response = _checked


def uninstall() -> None:
    if _ORIGINAL:
        fastapi.routing.serialize_response = _ORIGINAL.pop("serialize_response")


# --------------------------------------------------------------------------- #
# pytest plugin (registered by tests/conftest.py)
# --------------------------------------------------------------------------- #

def pytest_configure(config):
    install()


def pytest_unconfigure(config):
    uninstall()


@pytest.fixture(autouse=True)
def _response_contract_guard():
    """Fails the test when a typed route it called answered differently from its untyped answer."""
    with _LOCK:
        start = len(VIOLATIONS)
    yield
    with _LOCK:
        found = VIOLATIONS[start:]
    if found:
        pytest.fail("response contract changed the answer:\n" + "\n".join(dict.fromkeys(found)), pytrace=False)
