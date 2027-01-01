"""
The SDK's scenario of the live smoke round (scripts/release/smoke_sdk.py, scenario 9 of smoke_live.py) without an
engine; the whole scenario against the in-memory engine is in tests/unit/llm/catalogue/test_smoke_script.py.
  - no engine reachable (status 0, also mid-run): the scenario SKIPs cleanly, nothing raised, no chat made;
  - the transport adapter: errors become CarlEgidError, permission requests are answered while the turn runs (the
    custom tool allowed once, anything else denied) and not handed to the SDK a second time;
  - the ledger moved to smoke_ledger.py is still smoke_live's (re-exported).
"""

from __future__ import annotations

import importlib

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("release")
smoke_sdk = importlib.import_module("smoke_sdk")
smoke_live = importlib.import_module("smoke_live")
smoke_ledger = importlib.import_module("smoke_ledger")


class Unreachable:
    def __init__(self):
        self.calls = []

    def call(self, method, path, body=None):
        self.calls.append((method, path))
        return 0, {"detail": "connection refused"}

    def stream(self, method, path, body=None, on_event=None):
        return 0, [], "connection refused"


def test_no_engine_skips_cleanly():
    transport = Unreachable()
    runner = smoke_live.Smoke(transport, smoke_live.SmokeOptions(model="m"), smoke_live.LogWatch(None),
                              smoke_live.ChatLedger(None))
    result = runner.run([9])[0]
    assert result.status == "SKIP" and not result.failures, result.to_dict()
    assert any("not reachable" in note for note in result.notes)
    assert ("POST", "/api/conversations") not in transport.calls


class Recording:
    def __init__(self, events, status=200):
        self.events, self.status, self.calls = events, status, []

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        return (404, {"detail": "missing"}) if path == "/missing" else (200, {"ok": True})

    def stream(self, method, path, body=None, on_event=None):
        for event in self.events:
            on_event(event)
        return self.status, list(self.events), "" if self.status == 200 else "refused"


def test_transport_adapter():
    from carlegid_client import CarlEgidError

    events = [{"type": "permission_request", "request_id": "r1", "tool": "mcp__smoke__smoke_secret"},
              {"type": "permission_request", "request_id": "r2", "tool": "run_shell"},
              {"type": "token", "text": "ok"}, {"type": "done"}]
    inner = Recording(events)
    adapter = smoke_sdk.SdkTransport(inner, smoke_sdk.decide)
    assert [e["type"] for e in adapter.stream("/api/chat", {})] == ["token", "done"]
    assert inner.calls == [("POST", "/api/permissions/r1", {"decision": "allow_once"}),
                           ("POST", "/api/permissions/r2", {"decision": "deny"})]
    assert adapter.request("GET", "/api/version") == {"ok": True}
    with pytest.raises(CarlEgidError) as missing:
        adapter.request("GET", "/missing")
    assert missing.value.status == 404 and missing.value.detail == "missing"
    with pytest.raises(CarlEgidError):
        list(smoke_sdk.SdkTransport(Recording([], status=400), smoke_sdk.decide).stream("/api/chat", {}))


def test_ledger_is_still_smoke_lives():
    assert smoke_live.ChatLedger is smoke_ledger.ChatLedger and smoke_live.sweep_ledger is smoke_ledger.sweep_ledger
    assert smoke_live.SCENARIOS[9] == "Python SDK (carlegid_sdk)"
