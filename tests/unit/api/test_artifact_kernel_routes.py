"""
The `kernel` capability of a CodiCEBook through the real engine (engine/api/routes/files/artifact_kernel.py): off by
the switch, refused for a notebook whose own Run cells switch is off (the default; turned off again too: the reason
said; test_artifact_kernel_switch_routes.py), never for a
viewer who is not the owner (who learns only why, never the kernel or its folder), never for another kind; allowed, a
REAL kernel of the agent's environment runs a cell on the CPU, its events come by the long poll, a cell that deletes
a file waits for the owner's confirmation, and the dependency graph names what each cell binds and reads.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from tests.unit.api.test_artifact_notebook_routes import _notebook, _user_id
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

AGENT_PYTHON = Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))
needs_kernel = pytest.mark.skipif(not AGENT_PYTHON.exists() or not shutil.which("bwrap"),
                                  reason="the agent's environment (ipykernel) or bubblewrap is not on this computer")


def _base(aid: str) -> str:
    return f"/api/artifacts/{aid}/runtime"


def test_who_may_run_and_why_not(isolated_settings):
    with _client() as client:
        owner, colleague = _register(client, "lab"), _register(client, "bench")
        aid = _notebook(client, owner)["id"]
        assert _ok(client.get(f"/api/artifacts/{aid}", headers=owner))["capabilities"]["kernel"] is True
        off = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert off["enabled"] is False and off["can_run"] is False and "interface.notebook_kernel" in off["reason"]
        refused = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={})
        assert refused.status_code == 403 and "interface.notebook_kernel" in refused.json()["detail"]

        isolated_settings.interface.notebook_kernel = True
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["can_run"] is False and state["switch"] == {"on": False} and state["reason"] == ""
        assert state["kernel"] is None and "limits" not in state            # off by default: nothing to describe
        unallowed = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={})
        assert unallowed.status_code == 403 and "Run cells switch" in unallowed.json()["detail"]
        assert _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))["state"] == "allowed"
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["can_run"] is True and state["switch"] == {"on": True} and state["permission"] == "allowed"
        assert state["folder"].endswith(f"codicebook/{aid}") and state["kernel"] is None
        assert _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": False}))["state"] == "denied"
        denied = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={})
        assert denied.status_code == 403 and "switched off for this CodiCEBook" in denied.json()["detail"]
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["can_run"] is False      # off is kept

        # a colleague the notebook is shared with, even as an editor: no control, no kernel, no folder; only why
        _ok(client.put(f"/api/artifacts/{aid}/members/{_user_id(client, colleague)}", json={"role": "editor"},
                       headers=owner))
        seen = _ok(client.get(f"{_base(aid)}/kernel", headers=colleague))
        assert seen["is_owner"] is False and seen["can_run"] is False and "Only the owner runs" in seen["reason"]
        assert seen.get("kernel") is None and "folder" not in seen and "limits" not in seen
        assert client.put(f"{_base(aid)}/permissions/kernel", headers=colleague, json={"allowed": True}).status_code == 403
        assert client.post(f"{_base(aid)}/kernel/exec", headers=colleague,
                           json={"cell_id": "c1", "code": "1"}).status_code == 403

        page = _ok(client.post("/api/artifacts", headers=owner, json={
            "title": "A page", "kind": "page", "capabilities": ["kernel"],
            "files": [{"path": "index.html", "content": "<p>x</p>"}]}))
        other = _ok(client.get(f"{_base(page['id'])}/kernel", headers=owner))
        assert other["can_run"] is False and "Only a CodiCEBook" in other["reason"]           # never another kind


def _events(client, headers, aid, run_id, after=0):
    seen, deadline = [], time.monotonic() + 60
    while time.monotonic() < deadline:
        answer = _ok(client.get(f"{_base(aid)}/kernel/events?after={after}&wait=5", headers=headers))
        seen += answer["events"]
        after = answer["seq"]
        if any(event["kind"] == "done" and event["run"] == run_id for event in answer["events"]):
            return seen, after
    raise AssertionError(seen[-4:])


@needs_kernel
def test_an_allowed_notebook_runs_a_cell_and_a_delete_waits_for_the_owner(isolated_settings):
    isolated_settings.interface.notebook_kernel = True
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner)["id"]
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        try:
            kernel = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={"code": "import numpy"}))
            assert kernel["alive"] is True and kernel["where"] == "machine" and kernel["name"] == "python3"
            assert kernel["network"] == "off" and kernel["folder"].endswith(f"codicebook/{aid}")
            run = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c0000002", "code": "21 * 2"}))
            events, after = _events(client, owner, aid, run["run"])
            result = [event for event in events if event["kind"] == "output"][0]["output"]
            assert result["data"]["text/plain"] == "42" and events[-1]["status"] == "ok" and events[-1]["count"] == 1
            state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
            assert state["kernel"]["session"] == run["session"] and state["kernel"]["busy"] is False

            asked = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={
                "cell_id": "c9", "code": "import shutil\nshutil.rmtree('/home')"}))
            assert asked["needs_confirmation"] is True and asked["confirm"]["items"] and not asked.get("run")

            behind = _ok(client.get(f"{_base(aid)}/kernel/events?after=-1", headers=owner))     # the page came back
            assert behind["resync"] is True and [r["cell"] for r in behind["runs"]] == ["c0000002"]
            assert _ok(client.post(f"{_base(aid)}/kernel/ack", headers=owner, json={"runs": [run["run"]]}))["acknowledged"] == 1
            assert _ok(client.post(f"{_base(aid)}/kernel/close", headers=owner, json={}))["closed"] is True
        finally:
            client.post(f"{_base(aid)}/kernel/close", headers=owner, json={})
        closed = client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c1", "code": "1"})
        assert closed.status_code == 409 and "not running" in closed.json()["detail"]


def test_the_graph_names_what_each_cell_binds_and_reads(isolated_settings):
    isolated_settings.interface.notebook_kernel = True
    with _client() as client:
        aid = _ok(client.post("/api/artifacts", json={"title": "G", "kind": "notebook"}))["id"]
        cells = [{"id": "a", "code": "import numpy as np\nrate = 0.5\n%matplotlib inline"},
                 {"id": "b", "code": "x = np.arange(3) * rate\nrate = rate + 1\ndef f(y):\n    return y + x\n"
                                         "z = [i for i in x]\ng = lambda k: k"},
                 {"id": "c", "code": "%%bash\nls"}, {"id": "d", "code": "print(f(1), undefined_name"}]
        graph = _ok(client.post(f"{_base(aid)}/kernel/graph", json={"cells": cells}))["cells"]
        assert graph["a"] == {"defines": ["np", "rate"], "uses": [], "parsed": True}
        assert graph["b"] == {"defines": ["f", "g", "rate", "x", "z"], "uses": ["np", "rate"], "parsed": True}
        assert graph["c"]["parsed"] is False and graph["d"]["parsed"] is False
