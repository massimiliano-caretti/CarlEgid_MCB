"""
carlegid-sdk 1.0: the compatibility suite that freezes the public API (scripts/dev/sdk_public_api.py,
integrations/python-client/public_api.json) and the SDK's assumptions about the engine:
  - no breaking change against the snapshot (a removal, a changed kind / position / default, a new required
    parameter); the snapshot records the API exactly (an addition is recorded with `--write` after a minor bump);
  - the snapshot's version follows semantic versioning (never above the SDK's; a CHANGELOG section for the SDK's);
  - the differ classifies each kind of change, and `--write` is refused without the version step it needs;
  - every route the SDK calls (ROUTES) is in docs/openapi.json with that method, and every path openapi.json says
    python-client calls is in ROUTES; every /api path literal of the SDK's sources is one of ROUTES; the requests
    the SDK really sends (exercised against a recording transport) match ROUTES with their method;
  - every engine event field the SDK reads is in docs/stream_events.schema.json (or is set by the client itself).
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from pathlib import Path

import pytest

import tests.support.in_memory_engine  # noqa: F401  (puts integrations/python-client on sys.path)
import carlegid_sdk
from carlegid_sdk import ask_structured, runs as sdk_runs, tonight, trace
from carlegid_sdk import turn_result as sdk_turn
from carlegid_sdk.register import register_url
from engine.api import openapi_contract as contract
from scripts.dev import sdk_public_api as api

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "integrations" / "python-client"

# Every engine route the SDK calls (carlegid_sdk and carlegid_client), with its method
ROUTES = (
    ("GET", "/api/version"), ("GET", "/api/health"), ("POST", "/api/auth/login"), ("POST", "/api/auth/logout"),
    ("GET", "/api/models"), ("GET", "/api/tasks"), ("POST", "/api/loops/command"), ("GET", "/api/tls/authority.crt"),
    ("GET", "/api/conversations"), ("POST", "/api/conversations"),
    ("GET", "/api/conversations/{conversation_id}"), ("PATCH", "/api/conversations/{conversation_id}"),
    ("GET", "/api/conversations/{conversation_id}/checkpoints"),
    ("POST", "/api/conversations/{conversation_id}/checkpoints/{checkpoint_id}/restore"),
    ("GET", "/api/conversations/{conversation_id}/worktree"),
    ("POST", "/api/chat"), ("POST", "/api/chat/{conversation_id}/stop"), ("GET", "/api/chat/{conversation_id}/stream"),
    ("POST", "/api/chat/{conversation_id}/structured-output"), ("POST", "/api/permissions/{request_id}"),
    ("GET", "/api/runs/{conversation_id}"), ("GET", "/api/runs/{conversation_id}/run/{run_id}"),
    ("GET", "/api/traces/{conversation_id}"), ("GET", "/api/traces/{conversation_id}/{name}"),
    ("GET", "/api/traces/{conversation_id}/{name}/timeline"),
    ("GET", "/api/batch-jobs"), ("POST", "/api/batch-jobs"), ("DELETE", "/api/batch-jobs/{job_id}"),
    ("GET", "/api/batch-jobs/{job_id}/files"), ("POST", "/api/batch-jobs/{job_id}/cancel"),
    ("POST", "/api/batch-jobs/{job_id}/retry"),
    ("GET", "/api/mcp/project"), ("POST", "/api/mcp/project/consent"), ("POST", "/api/mcp/servers"),
    ("POST", "/api/graphs/interrupt"), ("POST", "/api/recipes/run"), ("POST", "/api/mcp-serve/call"),
)
CLIENT_FIELDS = {"permission_request": {"decision"}}       # written into the event by the SDK itself


def matches(path: str, template: str) -> bool:
    """A concrete path (its query string dropped) against a route template ({param} = any one segment)."""
    return contract._path_matches(template, path.split("?")[0])


def route_of(method: str, path: str) -> tuple[str, str] | None:
    candidates = [route for route in ROUTES if route[0] == method and matches(path, route[1])]
    exact = [route for route in candidates if "{" not in route[1]]
    return (exact or candidates or [None])[0]


@pytest.fixture(scope="module")
def current() -> dict:
    return api.surface()


@pytest.fixture(scope="module")
def recorded() -> dict:
    return json.loads(api.SNAPSHOT.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- #
# The frozen API
# --------------------------------------------------------------------------- #

def test_the_public_api_has_no_breaking_change(recorded, current):
    breaking = api.diff(recorded, current)["breaking"]
    assert not breaking, ("carlegid-sdk's public API lost or changed something callers use:\n  "
                          + "\n  ".join(breaking) + "\n" + api.HOW.format(command=api.COMMAND))


def test_the_snapshot_records_the_public_api(recorded, current):
    differences = api.diff(recorded, current)
    assert not any(differences.values()), (
        "the public API differs from integrations/python-client/public_api.json:\n" + api.report(differences)
        + "\n" + api.HOW.format(command=api.COMMAND))


def test_the_snapshot_follows_semantic_versioning(recorded):
    version = carlegid_sdk.__version__
    assert api.parse_version(recorded["sdk_version"]) <= api.parse_version(version)
    assert api.parse_version(version) >= (1, 0, 0)
    changelog = (PACKAGE / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## {version} (" in changelog
    readme = (PACKAGE / "README.md").read_text(encoding="utf-8")
    assert "## Versioning" in readme and "public_api.json" in readme and "EXAMPLES.md" in readme


def test_every_public_module_declares_its_names():
    for name in api.PUBLIC_MODULES:
        module = __import__(name, fromlist=["__all__"])
        assert module.__all__ and all(hasattr(module, item) for item in module.__all__), name


# --------------------------------------------------------------------------- #
# The differ and the version rules
# --------------------------------------------------------------------------- #

def _changed(recorded: dict, edit) -> dict[str, list[str]]:
    new = copy.deepcopy(recorded)
    edit(new)
    return api.diff(recorded, new)


def _params(surface: dict, module: str, name: str) -> list[dict]:
    return surface["modules"][module][name]["params"]


def test_the_differ_classifies_each_change(recorded):
    sdk = recorded["modules"]["carlegid_sdk"]
    assert "query" in sdk and "CarlEgidOptions" in sdk and "CarlEgidClient" in sdk
    removed = _changed(recorded, lambda s: s["modules"]["carlegid_sdk"].pop("query"))
    assert removed["breaking"] == ["carlegid_sdk.query: removed"]
    added = _changed(recorded, lambda s: s["modules"]["carlegid_sdk"].__setitem__("brand_new", {"kind": "constant",
                                                                                               "type": "str"}))
    assert added["additions"] == ["carlegid_sdk.brand_new: new"] and not added["breaking"]

    def optional(s):
        _params(s, "carlegid_sdk", "query").append({"name": "extra", "kind": "KEYWORD_ONLY", "annotation": "int",
                                                    "default": "0"})
    assert _changed(recorded, optional)["additions"] == ["carlegid_sdk.query(extra): new optional parameter"]

    def required(s):
        _params(s, "carlegid_sdk", "query").append({"name": "extra", "kind": "KEYWORD_ONLY", "annotation": "int"})
    assert "REQUIRED" in _changed(recorded, required)["breaking"][0]

    def default(s):
        _params(s, "carlegid_sdk", "query")[1]["default"] = "'other'"
    assert "default None -> 'other'" in _changed(recorded, default)["breaking"][0]

    def swapped(s):
        params = _params(s, "carlegid_sdk", "query")
        params[1], params[2] = params[2], params[1]
    assert any("position" in item for item in _changed(recorded, swapped)["breaking"])

    def annotation(s):
        _params(s, "carlegid_sdk", "query")[0]["annotation"] = "str | bytes"
    assert _changed(recorded, annotation)["changes"] and not _changed(recorded, annotation)["breaking"]

    def method(s):
        s["modules"]["carlegid_sdk"]["CarlEgidClient"]["methods"].pop("interrupt")
    assert _changed(recorded, method)["breaking"] == ["carlegid_sdk.CarlEgidClient.interrupt: removed"]

    def field(s):
        s["modules"]["carlegid_sdk"]["ResultMessage"]["fields"].pop("usage")
    assert "carlegid_sdk.ResultMessage.usage: removed" in _changed(recorded, field)["breaking"]

    def event(s):
        s["events"]["tool_call"]["message"] = "RawEvent"
    assert _changed(recorded, event)["breaking"]

    def reads(s):
        s["events"]["tool_call"]["reads"].append("new_field")
    assert _changed(recorded, reads)["notes"] and not _changed(recorded, reads)["breaking"]

    def option(s):
        s["command"]["carlegid-sdk tool new"].pop("lang")
    assert _changed(recorded, option)["breaking"] == ["carlegid-sdk tool new --lang: removed"]


def test_the_version_step_each_change_needs():
    nothing = {category: [] for category in api.CATEGORIES}
    assert api.needed_bump(nothing) == "patch"
    assert api.needed_bump({**nothing, "notes": ["x"]}) == "patch"
    assert api.needed_bump({**nothing, "additions": ["x"]}) == "minor"
    assert api.needed_bump({**nothing, "changes": ["x"], "breaking": ["y"]}) == "major"
    assert api.version_allows("1.0.0", "1.0.1", "patch") and api.version_allows("1.0.0", "1.0.0", "patch")
    assert api.version_allows("1.0.0", "1.1.0", "minor") and not api.version_allows("1.0.0", "1.0.5", "minor")
    assert api.version_allows("1.4.2", "2.0.0", "major") and not api.version_allows("1.4.2", "1.9.0", "major")
    with pytest.raises(ValueError):
        api.parse_version("1.0")


def test_write_is_refused_without_the_version_step(recorded, monkeypatch, tmp_path, capsys):
    snapshot = tmp_path / "public_api.json"
    older = copy.deepcopy(recorded)
    older["modules"]["carlegid_sdk"]["query"]["params"].append(
        {"name": "gone", "kind": "KEYWORD_ONLY", "annotation": "int", "default": "0"})     # the SDK "lost" it
    snapshot.write_text(json.dumps(older), encoding="utf-8")
    monkeypatch.setattr(api, "SNAPSHOT", snapshot)
    monkeypatch.setattr(api, "ROOT", tmp_path)
    assert api.main([]) == 1 and "parameter removed" in capsys.readouterr().out
    assert api.main(["--write"]) == 1
    assert "refused: these differences need a major version" in capsys.readouterr().out
    assert json.loads(snapshot.read_text(encoding="utf-8")) == older                   # nothing written
    older["sdk_version"] = "0.9.0"                                                      # 1.0.0 is a major step
    snapshot.write_text(json.dumps(older), encoding="utf-8")
    assert api.main(["--write"]) == 0 and api.main([]) == 0


# --------------------------------------------------------------------------- #
# Routes: the SDK against docs/openapi.json
# --------------------------------------------------------------------------- #

def test_every_route_the_sdk_calls_is_in_openapi():
    paths = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))["paths"]
    for method, path in ROUTES:
        assert path in paths, f"{path}: not a route of the engine (docs/openapi.json)"
        assert method.lower() in paths[path], f"{method} {path}: the engine has {sorted(paths[path])}"
    called = {path for path, entry in paths.items() if "python-client" in entry.get("x-clients", [])}
    assert called <= {path for _, path in ROUTES}, called - {path for _, path in ROUTES}     # the engine's own view


def test_every_path_literal_of_the_sdk_is_a_declared_route():
    declared = sorted({path for _, path in ROUTES})
    for source in contract._source_files(contract.CLIENT_SOURCES["python-client"]):
        for literal in contract.path_literals(source.read_text(encoding="utf-8")):
            if literal.startswith("/api/"):
                assert contract._matching(declared, literal), \
                    f"{source.relative_to(ROOT)}: {literal.replace(contract.WILDCARD, '*')} is not in ROUTES"


class Recorder:
    """A transport that answers every route the SDK exercises below and records (method, path)."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def request(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/api/version":
            return {"version": "G:001.0001"}
        if path == "/api/conversations":
            return {"id": "c1"} if method == "POST" else [{"id": "c1"}]
        if path.endswith("/structured-output"):
            return {"ok": True, "data": {"verdict": "ok"}}
        if path == "/api/batch-jobs":
            return {"id": "j1", "status": "waiting"} if method == "POST" else {"jobs": [{"id": "j1", "status": "done"}]}
        if path.startswith("/api/batch-jobs/"):
            return {"id": "j1", "status": "cancelled"}
        if re.fullmatch(r"/api/runs/[^/]+", path):
            return {"runs": [{"id": "r1", "source": "store"}]}
        if path == "/api/traces/c1":
            return [{"name": "t1.jsonl"}]
        if path == "/api/mcp/servers":
            return [{"name": "mine", "status": "connected"}]
        return {"stopped": True}

    def download(self, path):
        self.calls.append(("GET", path))
        return b""

    def stream(self, path, body):
        self.calls.append(("POST", path))
        yield {"type": "conversation", "conversation": {"id": "c1"}}
        yield {"type": "permission_request", "request_id": "p1", "tool": "read_file", "arguments": {}}
        yield {"type": "message_end", "message": {"content": '{"verdict": "ok"}'}}
        yield {"type": "done"}


def test_the_requests_the_sdk_sends_match_the_routes(tmp_path):
    transport = Recorder()

    async def exercise():
        await ask_structured("ok?", {"type": "object"}, carlegid_sdk.CarlEgidOptions(cwd=str(tmp_path),
                             can_use_tool=lambda *args: "allow"), transport)
        async with carlegid_sdk.CarlEgidClient(carlegid_sdk.CarlEgidOptions(continue_conversation=True),
                                               transport) as client:
            await client.measure("again")
            await client.interrupt()
        job = await tonight(tmp_path, "*.md", "Summarise", transport=transport)
        await job.files()
        await job.cancel()
        await job.retry()
        await job.refresh()
        await job.delete()
        for call in (sdk_runs.runs(transport, "c1"), sdk_runs.run(transport, "c1", "r1"),
                     sdk_runs.checkpoints(transport, "c1"), sdk_runs.restore_checkpoint(transport, "c1", "k1"),
                     sdk_runs.worktree(transport, "c1"), trace(transport, "c1")):
            await call
        sdk_turn.trace_file(transport, "c1", "t1.jsonl")
    asyncio.run(exercise())
    register_url(transport, None, "http://127.0.0.1:9000/mcp", name="mine")
    for method, path in transport.calls:
        assert route_of(method, path), f"{method} {path}: not in ROUTES"
    used = {route_of(method, path) for method, path in transport.calls}
    assert len(used) >= 20                                       # most routes really exercised


# --------------------------------------------------------------------------- #
# Events: the SDK against docs/stream_events.schema.json
# --------------------------------------------------------------------------- #

def test_every_event_field_the_sdk_reads_is_in_the_engine_schema(current):
    definitions = json.loads(api.EVENT_SCHEMA.read_text(encoding="utf-8"))["$defs"]
    for kind, entry in current["events"].items():
        if kind == "*":
            continue
        known = set(definitions[kind]["properties"]) | CLIENT_FIELDS.get(kind, set())
        assert set(entry["reads"]) <= known, f"{kind}: the SDK reads {set(entry['reads']) - known}, not in the schema"
    assert current["events"]["tool_call"]["message"] == "ToolUse"
    assert current["events"]["*"]["message"] == "RawEvent"
