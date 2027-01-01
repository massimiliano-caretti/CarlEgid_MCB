"""
The HTTP contract (AR-13): engine/api/openapi_contract.py, the response models of engine/api/contracts, the one error
body of engine/api/errors.py and the response-contract guard of the suite (tests/support/response_contract_guard.py).

  - docs/openapi.json is the generated OpenAPI document of create_app() with x-clients (re-record after a deliberate
    change: `python tests/unit/api/test_openapi_contract.py --record`);
  - every path literal of a client matches a route; every JSON operation an external client calls has a response model
    (the untyped ones are files, streams and the caller's own schema, listed with the reason, a list that only shrinks);
  - the operations only the web interface calls that have no response model are listed in
    tests/support/untyped_web_operations.json with the reason, files and streams only (a list that only shrinks: a
    new web route is typed from the start);
  - every response model lets undeclared fields through; a model that would change an answer is caught by the guard;
  - errors: "detail" as before plus "error": {"code", "message"}, from routes, validation and the network gate;
  - serialisation cost of the conversation list and history, typed vs untyped.
"""

from __future__ import annotations

import importlib
import inspect
import json
import pkgutil
import sys
import time
from pathlib import Path

if __name__ == "__main__":                       # --record: the suite's isolated settings, then the engine
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    import tests.conftest  # noqa: F401

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

import engine.api.contracts as contracts_package
from engine.api import openapi_contract as oc
from engine.api.contracts import Contract, typed
from engine.api.contracts.conversations import ConversationDetail, ConversationListItem
from engine.api.errors import error_body, install_error_handlers
from engine.core.i18n import msg
from tests.support import response_contract_guard as guard

# JSON operations an external client calls that have no response model, with the reason (a list that only shrinks)
UNTYPED_EXTERNAL = {
    "POST /api/chat": "Server-Sent Events (engine/core/stream_event_types.py)",
    "GET /api/chat/{conversation_id}/stream": "Server-Sent Events (a running turn rejoined: the web page and the CLI)",
    "POST /api/browser/ask": "Server-Sent Events",
    "POST /api/recipes/run": "Server-Sent Events",
    "POST /api/mcp-serve/call": "Server-Sent Events",
    "POST /api/graphs/interrupt": "Server-Sent Events (a script graph's pause, engine/agents/recipes/graph_interrupt.py)",
    "GET /api/companion-feed/asks": "Server-Sent Events (the spoken requests of CarlEgid's companion window)",
    "GET /api/files/{file_id}": "a file",
    "GET /api/tls/authority.crt": "a file (the PUBLIC certificate of the local authority, PEM)",
    "GET /api/conversations/{conversation_id}/export": "a file (Markdown, JSON, HTML, JSONL or PDF download)",
    "GET /api/system/doctor/bundle": "a file (the support bundle download)",
    "GET /api/traces/{conversation_id}/{name}": "a file (the JSONL turn trace download; its JSON view is .../timeline)",
    "POST /api/chat/{conversation_id}/structured-output": "JSON following the schema the caller sends",
}


# Operations only the web interface calls that have no response model: {operation: reason}, files and streams only
UNTYPED_WEB_PATH = Path(__file__).resolve().parents[2] / "support" / "untyped_web_operations.json"
UNTYPED_WEB_KINDS = ("a file (", "Server-Sent Events", "a stream (")


@pytest.fixture(scope="module")
def app():
    from engine.core.settings import get_settings
    from engine.main import create_app

    get_settings.cache_clear()                   # the session's isolated settings (tests/conftest.py)
    return create_app()


def _operations(spec: dict) -> dict[str, dict]:
    return {f"{method.upper()} {path}": operation for path, item in spec["paths"].items()
            for method, operation in item.items() if not method.startswith("x-")}


def _typed(operation: dict) -> bool:
    for status, response in operation.get("responses", {}).items():
        if status.startswith("2"):
            schema = response.get("content", {}).get("application/json", {}).get("schema", {})
            return bool(schema)
    return False


# --------------------------------------------------------------------------- #
# The committed document and the clients
# --------------------------------------------------------------------------- #

def test_committed_openapi_is_current(app):
    committed = oc.OPENAPI_PATH.read_text(encoding="utf-8")
    assert committed == oc.render(oc.contract(app)), \
        "docs/openapi.json is out of date: python tests/unit/api/test_openapi_contract.py --record"


def test_every_client_path_matches_a_route(app):
    assert oc.unmatched_paths(app) == {}


def test_external_clients_json_operations_are_typed(app):
    spec = oc.contract(app)
    called = {path for path, item in spec["paths"].items()
              if set(item.get("x-clients", ())) & set(oc.EXTERNAL_CLIENTS)}
    assert {"/api/conversations", "/api/chat", "/api/health", "/api/editor/review-diff"} <= called
    untyped = {key for key, operation in _operations(spec).items()
               if key.split(" ", 1)[1] in called and not _typed(operation)}
    assert untyped == set(UNTYPED_EXTERNAL), "type the new operation (engine/api/contracts) or remove it from the list"


def test_web_only_untyped_operations_only_shrink(app):
    spec = oc.contract(app)
    web_only = {path for path, item in spec["paths"].items() if item.get("x-clients") == ["web"]}
    untyped = {key for key, operation in _operations(spec).items()
               if key.split(" ", 1)[1] in web_only and not _typed(operation)}
    listed = json.loads(UNTYPED_WEB_PATH.read_text(encoding="utf-8"))
    assert list(listed) == sorted(listed), "keep tests/support/untyped_web_operations.json sorted"
    assert not untyped - set(listed), "a new web route without a response model: type it (engine/api/contracts)"
    assert not set(listed) - untyped, "typed or gone: remove it from tests/support/untyped_web_operations.json"
    # only what cannot have a JSON response model stays listed: a plain JSON answer is typed, never listed
    plain = {key: reason for key, reason in listed.items() if not reason.startswith(UNTYPED_WEB_KINDS)}
    assert not plain, f"each entry is a file or a stream, with its reason: {plain}"


def test_x_clients_name_the_callers(app):
    spec = oc.contract(app)
    assert spec["paths"]["/api/conversations"]["x-clients"] == ["cli", "python-client", "vscode", "jetbrains", "web"]
    assert spec["paths"]["/api/browser/ping"]["x-clients"] == ["browser-extension"]
    assert "x-clients" not in spec["paths"]["/api/runs/import"] or "jetbrains" not in \
        spec["paths"]["/api/runs/import"]["x-clients"]        # "/api/runs/${id}" calls the parameter route only


def test_path_literals_of_each_language():
    js = 'fetch(`/api/conversations/${encodeURIComponent(id)}/export?format=${format}`); x("/api/permissions/" + id)'
    py = 'self._get(f"/api/conversations/{urllib.parse.quote(cid)}")  ; "/api/conversations{query}"'
    kotlin = 'post("/api/plans/$messageId/$attachmentId", body)'
    w = oc.WILDCARD
    assert oc.path_literals(js) == [f"/api/conversations/{w}/export", f"/api/permissions/{w}"]
    assert oc.path_literals(py) == [f"/api/conversations/{w}", f"/api/conversations{w}"]
    assert oc.path_literals(kotlin) == [f"/api/plans/{w}/{w}"]
    assert oc.path_literals('"/api/" + path') == []
    paths = ["/api/runs/{conversation_id}", "/api/runs/import", "/api/editor/changes/{id}/accept",
             "/api/editor/changes/{id}/undo", "/api/files/{path:path}", "/api/conversations"]
    assert oc._matching(paths, f"/api/runs/{w}") == ["/api/runs/{conversation_id}"]
    assert oc._matching(paths, f"/api/editor/changes/{w}/{w}") == ["/api/editor/changes/{id}/accept",
                                                                     "/api/editor/changes/{id}/undo"]
    assert oc._matching(paths, "/api/files/a/b.txt") == ["/api/files/{path:path}"]
    assert oc._matching(paths, f"/api/conversations{w}") == ["/api/conversations"]
    assert oc._matching(paths, "/api/nothing") == []


# --------------------------------------------------------------------------- #
# Response models
# --------------------------------------------------------------------------- #

def _contract_models() -> list[type[BaseModel]]:
    found = [contracts_package.Contract]
    for info in pkgutil.iter_modules(contracts_package.__path__):
        module = importlib.import_module(f"engine.api.contracts.{info.name}")
        found += [item for _, item in inspect.getmembers(module, inspect.isclass)
                  if issubclass(item, BaseModel) and item.__module__ == module.__name__]
    return found


def test_every_response_model_lets_undeclared_fields_through():
    models = _contract_models()
    assert len(models) > 50
    for model in models:
        assert issubclass(model, Contract) and model.model_config.get("extra") == "allow", model


def test_typed_answer_keeps_every_field_and_adds_none():
    class Item(Contract):
        id: str
        note: str | None = None

    demo = FastAPI()

    @demo.get("/item", **typed(Item))
    async def item():
        return {"id": "a", "extra": {"nested": [1, 2.5, True, None]}, "count": 3}

    body = TestClient(demo).get("/item").json()
    assert body == {"id": "a", "extra": {"nested": [1, 2.5, True, None]}, "count": 3}   # no "note": null added


def test_the_guard_catches_a_model_that_changes_the_answer():
    class Coercing(Contract):
        flag: int

    demo = FastAPI()

    @demo.get("/bad", **typed(Coercing))
    async def bad():
        return {"flag": True}

    start = len(guard.VIOLATIONS)
    assert TestClient(demo).get("/bad").json() == {"flag": 1}
    found = guard.VIOLATIONS[start:]
    del guard.VIOLATIONS[start:]                   # recorded on purpose: this test must not fail at teardown
    assert len(found) == 1 and "$.flag: bool True became int 1" in found[0]
    assert guard.first_difference({"a": 1}, {"a": 1, "b": 2}) == "$.b: dropped by the model"
    assert guard.first_difference({"a": 1, "c": None}, {"a": 1}) == "$.c: added by the model"
    assert guard.first_difference([1, True], [1, 1]) == "$[1]: int 1 became bool True"
    assert guard.first_difference({"x": [{"y": "z"}]}, {"x": [{"y": "z"}]}) is None


def _conversation(index: int) -> dict:
    return {"id": f"c{index:05d}", "title": f"Chat {index}", "model": "qwen3:8b", "archived": False, "pinned": False,
            "profile": None, "user_id": None, "project_id": None, "temporary": False, "code_folder": None,
            "plan_mode": False, "extra_folders": [], "speech_override": {}, "created_at": "2026-10-19T10:00:00+00:00",
            "updated_at": "2026-10-19T10:00:00+00:00", "working": False, "interrupted": False}


def _message(index: int) -> dict:
    return {"id": f"m{index:06d}", "seq": index, "conversation_id": "c00001", "role": "user" if index % 2 else "assistant",
            "content": "word " * 100, "thinking": None, "tool_ok": None, "attachments": [], "model": "qwen3:8b",
            "tool_calls": [{"name": "read_file", "arguments": {"path": "a.py"}}] if index % 4 == 1 else [],
            "created_at": "2026-10-19T10:00:00+00:00", "stats": {"seconds": 1.5, "tokens": 300}}


def test_serialisation_cost_of_conversation_list_and_history():
    """Measured: the typed answer is serialised by pydantic in one pass (faster than jsonable_encoder + json.dumps)."""
    listing = [_conversation(index) for index in range(500)]
    history = {**_conversation(1), "messages": [_message(index) for index in range(2000)], "working_memory": None}
    demo = FastAPI()
    demo.get("/plain/list")(lambda: listing)
    demo.get("/typed/list", **typed(list[ConversationListItem]))(lambda: listing)
    demo.get("/plain/history")(lambda: history)
    demo.get("/typed/history", **typed(ConversationDetail))(lambda: history)
    client = TestClient(demo)

    def median(path: str) -> tuple[float, bytes]:
        times, body = [], b""
        for _ in range(7):
            started = time.perf_counter()
            body = client.get(path).content
            times.append(time.perf_counter() - started)
        return sorted(times)[3], body

    guard.uninstall()                              # the guard serialises a typed answer twice: not what is measured
    try:
        for kind in ("list", "history"):
            plain_s, plain = median(f"/plain/{kind}")
            typed_s, typed_body = median(f"/typed/{kind}")
            assert json.loads(typed_body) == json.loads(plain)
            assert typed_s <= plain_s * 1.5 + 0.05, (kind, typed_s, plain_s)
    finally:
        guard.install()


def test_typed_routes_the_other_tests_do_not_reach_answer_unchanged(isolated_settings, tmp_path):
    """Through the real engine, under the response-contract guard (a changed answer fails this test at teardown)."""
    from engine.main import create_app

    folder = tmp_path / "extra"
    folder.mkdir()
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        chat = client.post("/api/conversations", json={}).json()["id"]
        client.app.state.services.conversations.add_message(chat, "user", "hello")
        assert client.get(f"/api/conversations/{chat}/folders").json()["folders"] == []
        assert client.post(f"/api/conversations/{chat}/folders", json={"path": str(folder)}).json()["folders"]
        assert client.delete(f"/api/conversations/{chat}/folders", params={"path": str(folder)}).json()["folders"] == []
        assert client.get(f"/api/conversations/{chat}/worktree").json()["active"] is False
        assert client.post(f"/api/chat/{chat}/interject", json={"message": "and also"}).json() == {"queued": False}
        assert client.post("/api/mcp-serve/cancel", json={"conversation_id": chat, "call_id": "c1"}).json() == \
            {"cancelled": False}
        run_id = client.get(f"/api/runs/{chat}").json()["runs"][0]["id"]
        assert client.get(f"/api/runs/{chat}/run/{run_id}").json()["run"]["source"] == "transcript"
        project = client.post("/api/projects", json={"name": "P"}).json()["id"]
        assert client.patch(f"/api/projects/{project}", json={"instructions": "Be brief"}).json()["instructions"] == \
            "Be brief"


# --------------------------------------------------------------------------- #
# The error body
# --------------------------------------------------------------------------- #

def test_error_body_keeps_detail_and_adds_code_and_message():
    detail = msg("Conversation not found")
    assert error_body(404, detail) == {"detail": "Conversation not found", "detail_key": "Conversation not found",
                                       "detail_params": {},
                                       "error": {"code": "not_found", "message": "Conversation not found"}}
    assert error_body(418, None)["error"] == {"code": "http_418", "message": "I'm a Teapot"}
    assert error_body(409, {"x": 1})["error"] == {"code": "conflict", "message": "Conflict"}


def test_http_and_validation_errors_carry_the_one_body():
    demo = FastAPI()
    install_error_handlers(demo)

    @demo.get("/missing")
    async def missing():
        raise HTTPException(status_code=404, detail=msg("Plan not found"))

    @demo.get("/number")
    async def number(n: int):
        return {"n": n}

    client = TestClient(demo)
    body = client.get("/missing").json()
    assert body["detail"] == "Plan not found" and body["detail_key"] == "Plan not found"
    assert body["error"] == {"code": "not_found", "message": "Plan not found"}
    invalid = client.get("/number", params={"n": "x"})
    assert invalid.status_code == 422
    body = invalid.json()
    assert isinstance(body["detail"], list) and body["detail"][0]["loc"] == ["query", "n"]   # FastAPI's own detail
    assert body["error"]["code"] == "invalid_request" and body["error"]["message"].startswith("query.n: ")
    assert client.get("/nowhere").json()["error"] == {"code": "not_found", "message": "Not Found"}


def test_engine_routes_and_the_network_gate_answer_with_the_one_body(isolated_settings):
    from engine.main import create_app

    engine_app = create_app()
    with TestClient(engine_app, client=("127.0.0.1", 50000)) as local:     # starts and then closes the engine
        body = local.get("/api/conversations/not-a-chat").json()
        refused = TestClient(engine_app, client=("192.168.1.50", 50001)).get("/api/system/resources")
    assert body["error"]["code"] == "not_found" and body["detail"] == body["error"]["message"]
    assert refused.status_code in (401, 403)
    body = refused.json()
    assert body["detail"] and body["error"]["code"] in ("unauthorized", "forbidden")


if __name__ == "__main__":
    if "--record" in sys.argv:
        from engine.main import create_app

        oc.OPENAPI_PATH.write_text(oc.render(oc.contract(create_app())), encoding="utf-8")
        print(f"recorded {oc.OPENAPI_PATH}")
