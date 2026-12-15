"""
The owner's openings and the engine's own writes of a CodiCEBook's kernel, through the real engine
(engine/api/routes/files/artifact_kernel.py, runtime/kernel_access.py, runtime/kernel_results.py), with a REAL kernel
of the agent's environment on the CPU: completion only for the owner and only from a running kernel; the network
closed by default, open only after the owner's decision, closed again (the kernel shut down) after he revokes it; a
read-only folder refused when hidden, secret, too broad or CarlEgid's own data, read by the cells once chosen; the
results of runs that finished with no page following written into the .ipynb as a new version (the previous one
restorable), never while a page follows and never twice.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from engine.formats import ipynb
from engine.tools.code import notebook_kernel as nk
from tests.unit.api.test_artifact_kernel_routes import AGENT_PYTHON, _base, _events, needs_kernel
from tests.unit.api.test_artifact_notebook_routes import GROWTH, _notebook, _user_id
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


@pytest.fixture
def kernel_settings(isolated_settings):
    isolated_settings.interface.notebook_kernel = True
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"
    return isolated_settings


def _source(client, headers, aid) -> str:
    return _ok(client.get(f"/api/artifacts/{aid}/source", headers=headers))["content"]


def _run_cell(client, headers, aid, cell_id: str, code: str) -> str:
    return _ok(client.post(f"{_base(aid)}/kernel/exec", headers=headers, json={"cell_id": cell_id, "code": code}))["run"]


def test_completion_is_the_owners_and_never_starts_a_kernel(kernel_settings):
    with _client() as client:
        owner, colleague = _register(client, "lab"), _register(client, "bench")
        aid = _notebook(client, owner)["id"]
        _ok(client.put(f"/api/artifacts/{aid}/members/{_user_id(client, colleague)}", json={"role": "editor"},
                       headers=owner))
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        idle = _ok(client.post(f"{_base(aid)}/kernel/complete", headers=owner, json={"code": "impo", "pos": 4}))
        assert idle == {**idle, "matches": [], "running": False}
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["kernel"] is None      # none was started
        refused = client.post(f"{_base(aid)}/kernel/complete", headers=colleague, json={"code": "impo", "pos": 4})
        assert refused.status_code == 403
        assert client.put(f"{_base(aid)}/permissions/kernel-network", headers=colleague,
                          json={"allowed": True}).status_code == 403
        assert client.put(f"{_base(aid)}/kernel/folder", headers=colleague, json={"path": "/srv"}).status_code == 403


def test_a_folder_is_refused_when_hidden_secret_too_broad_or_carlegids_own(kernel_settings, tmp_path):
    hidden, secret, fine = tmp_path / ".private", tmp_path / "my_tokens", tmp_path / "samples"
    for folder in (hidden, secret, fine, Path(kernel_settings.paths.data_dir) / "codicebook"):
        folder.mkdir(parents=True, exist_ok=True)
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner)["id"]
        cases = {"relative/path": "whole path", str(tmp_path / "missing"): "Not a folder", str(hidden): "hidden folder",
                 str(secret): "looks like a secret", str(Path.home()): "Too broad", "/": "Too broad",
                 str(kernel_settings.paths.data_dir): "data folder",
                 str(Path(kernel_settings.paths.data_dir) / "codicebook"): "data folder"}
        for path, said in cases.items():
            answer = client.put(f"{_base(aid)}/kernel/folder", headers=owner, json={"path": path})
            assert answer.status_code == 400 and said in answer.json()["detail"], (path, answer.json())
        chosen = _ok(client.put(f"{_base(aid)}/kernel/folder", headers=owner, json={"path": str(fine)}))
        assert chosen == {"folder": str(fine.resolve()), "closed": False}
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["ro_folder"] == str(fine.resolve()) and state["network"] == "unset"
        settings = Path(kernel_settings.paths.data_dir) / "codicebook" / f"{aid}.kernel.json"
        assert json.loads(settings.read_text())["read_only_folder"] == str(fine.resolve())   # beside, not inside
        assert _ok(client.put(f"{_base(aid)}/kernel/folder", headers=owner, json={"path": ""}))["folder"] == ""


@needs_kernel
def test_the_network_opens_only_after_the_owner_and_closes_with_the_kernel_on_revoke(kernel_settings, tmp_path):
    data = tmp_path / "samples"
    data.mkdir()
    (data / "counts.csv").write_text("day,count\n0,100\n")
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner)["id"]
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        try:
            first = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={}))
            assert first["network"] == "off" and first["ro_folder"] == ""               # closed by default
            run = _run_cell(client, owner, aid, "c1", "experiment_rate = 0.5")
            _events(client, owner, aid, run)
            names = _ok(client.post(f"{_base(aid)}/kernel/complete", headers=owner, json={"code": "experiment_ra", "pos": 13}))
            assert names["matches"] == ["experiment_rate"] and names["running"] is True

            decided = _ok(client.put(f"{_base(aid)}/permissions/kernel-network", headers=owner, json={"allowed": True}))
            assert decided == {"capability": "kernel:network", "state": "allowed", "closed": False}
            _ok(client.put(f"{_base(aid)}/kernel/folder", headers=owner, json={"path": str(data)}))
            still = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
            assert still["kernel"]["network"] == "off" and still["network"] == "allowed"     # at the next start
            _ok(client.post(f"{_base(aid)}/kernel/close", headers=owner, json={}))
            opened = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={}))
            assert opened["network"] == "on" and opened["ro_folder"] == str(data.resolve())
            run = _run_cell(client, owner, aid, "c2", f"print(open({str(data / 'counts.csv')!r}).read())")
            events, _ = _events(client, owner, aid, run)
            assert "day,count" in "".join(event.get("text", "") for event in events if event["kind"] == "stream")

            revoked = _ok(client.put(f"{_base(aid)}/permissions/kernel-network", headers=owner, json={"allowed": False}))
            assert revoked["closed"] is True and revoked["state"] == "denied"
            assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["kernel"] is None
            again = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={}))
            assert again["network"] == "off" and again["ro_folder"] == str(data.resolve())
            removed = _ok(client.put(f"{_base(aid)}/kernel/folder", headers=owner, json={"path": ""}))
            assert removed == {"folder": "", "closed": True}                         # it read the old one
        finally:
            client.post(f"{_base(aid)}/kernel/close", headers=owner, json={})


def _wait_for_version(client, headers, aid, above: int, seconds: float = 40.0) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = _ok(client.get(f"/api/artifacts/{aid}", headers=headers))
        if int(found["current_version"]) > above:
            return found
        time.sleep(0.2)
    raise AssertionError("no version written")


@needs_kernel
def test_results_of_a_run_nobody_followed_are_written_into_the_notebook_once(kernel_settings, monkeypatch):
    monkeypatch.setattr(nk, "FOLLOW_GRACE_S", 0.4)
    monkeypatch.setattr(nk, "WRITE_DELAY_S", 0.1)
    cells = ipynb.parse(GROWTH.read_text("utf-8")).data["cells"]
    first, second = (ipynb.source_text(cells[at]) for at in (1, 2))
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner)["id"]
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        try:
            _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={}))
            # a page follows: it writes the run in itself, the engine does not
            run = _run_cell(client, owner, aid, "c0000001", first)
            _events(client, owner, aid, run)
            time.sleep(0.6)
            assert int(_ok(client.get(f"/api/artifacts/{aid}", headers=owner))["current_version"]) == 1
            _ok(client.post(f"{_base(aid)}/kernel/ack", headers=owner, json={"runs": [run]}))

            time.sleep(0.6)                                          # the page went away
            before = _source(client, owner, aid)
            run = _run_cell(client, owner, aid, "c0000002", second)
            written = _wait_for_version(client, owner, aid, 1)
            assert written["current_version"] == 2
            text = _source(client, owner, aid)
            cell = ipynb.parse(text).data["cells"][2]
            mark = cell["metadata"]["codicebook"]
            assert mark["written_by"] == "engine" and mark["run"] == run and mark["kernel"] == "machine"
            assert mark["finished_at"][:4] == time.strftime("%Y") and mark["session"]
            assert cell["outputs"][0]["data"]["text/plain"] == "0.6931" and cell["execution_count"] == 2
            old, new = ipynb.split(before).cells, ipynb.split(text).cells
            assert [at for at in range(len(old)) if old[at] != new[at]] == [2]         # only that cell's bytes
            behind = _ok(client.get(f"{_base(aid)}/kernel/events?after=-1", headers=owner))
            assert behind["resync"] is True and behind["runs"] == []                   # acknowledged: never twice
            latest = max(written["versions"], key=lambda version: version["version"])
            assert latest["author"] == "kernel" and "Results of a run on this machine" in latest["label"]
            restored = _ok(client.post(f"/api/artifacts/{aid}/restore", headers=owner, json={"version": 1}))
            assert int(restored["current_version"]) == 3 and _source(client, owner, aid) == before
        finally:
            client.post(f"{_base(aid)}/kernel/close", headers=owner, json={})
