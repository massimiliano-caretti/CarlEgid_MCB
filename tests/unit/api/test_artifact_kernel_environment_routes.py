"""
A CodiCEBook's own environment through the real engine (GET / POST .../runtime/kernel/environment[/build],
runtime/kernel_env.py). Nothing is downloaded or installed: the build's runner is a fake that makes an EMPTY venv
over the agent's interpreter (python -m venv, no pip), the proxy is not started.
  - off: the state says why, nothing is built, the kernel starts in the agent's environment as before, and a cell's
    %pip install is still refused;
  - on: the saved notebook's packages, what this machine lacks, no kernel until its environment is built; only the
    owner may build; the owner's approval is recorded (who, when, what);
  - built: a REAL kernel starts in the notebook's venv (sys.prefix is the venv, CarlEgid's environment read-only under
    it), and its run record carries the environment's key and list.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.runtime import kernel_env
from engine.formats import ipynb
from engine.sandbox.network import proxy as net_proxy
from tests.unit.api.test_artifact_kernel_routes import AGENT_PYTHON, _base, _events, needs_kernel
from tests.unit.api.test_artifact_notebook_routes import GROWTH, _user_id
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

DECLARED = ["ipykernel", "a-package-nobody-has>=1.0"]


@pytest.fixture
def settings(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(net_proxy, "endpoint_for", lambda hosts: None)          # no proxy: nothing reaches out
    made: list[list[str]] = []

    async def runner(argv, cwd, env, timeout, log):                             # the build, faked: an empty venv
        venv = Path(env["CARLEGID_ENV_CACHE"]) / "venv"
        made.append(argv)
        done = await asyncio.to_thread(subprocess.run, [str(AGENT_PYTHON), "-m", "venv", "--without-pip",
                                                        "--system-site-packages", str(venv)], capture_output=True)
        return done.returncode

    monkeypatch.setattr(kernel_env, "RUNNER", runner)
    monkeypatch.setattr(kernel_env, "_BUILDS", {})
    monkeypatch.setattr(kernel_env, "_LAST", {})
    isolated_settings.interface.notebook_kernel = True
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"
    return SimpleNamespace(interface=isolated_settings.interface, paths=isolated_settings.paths, made=made)


def _declaring(client, headers) -> str:
    data = json.loads(GROWTH.read_text("utf-8"))
    data.setdefault("metadata", {})[kernel_env.METADATA] = {"requirements": DECLARED}
    return _ok(client.post("/api/artifacts", headers=headers, json={
        "title": "Packages", "kind": "notebook", "files": [{"path": "notebook.ipynb", "content": ipynb.dumps(data)}]}))["id"]


def _built(client, headers, aid) -> dict:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        state = _ok(client.get(f"{_base(aid)}/kernel/environment", headers=headers))
        if not state["building"]:
            return state
        time.sleep(0.2)
    raise AssertionError("the build did not end")


def test_off_nothing_changes_but_a_cell_never_installs(settings):
    with _client() as client:
        owner = _register(client, "lab")
        aid = _declaring(client, owner)
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["environments"] is False
        off = _ok(client.get(f"{_base(aid)}/kernel/environment", headers=owner))
        assert off["enabled"] is False and "interface.notebook_environments" in off["reason"] and not off.get("declared")
        refused = client.post(f"{_base(aid)}/kernel/environment/build", headers=owner)
        assert refused.status_code == 403 and settings.made == []
        pip = client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c1", "code": "%pip install rdkit"})
        assert pip.status_code == 409 and "never installs from a cell" in pip.json()["detail"]
        assert "rdkit" in pip.json()["detail"]


def test_on_it_says_what_is_missing_and_only_the_owner_builds_after_approving(settings):
    settings.interface.notebook_environments = True
    with _client() as client:
        owner, colleague = _register(client, "lab"), _register(client, "bench")
        aid = _declaring(client, owner)
        _ok(client.put(f"/api/artifacts/{aid}/members/{_user_id(client, colleague)}", json={"role": "editor"},
                       headers=owner))
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["environments"] is True
        state = _ok(client.get(f"{_base(aid)}/kernel/environment", headers=owner))
        assert state["declared"] == sorted(DECLARED) and state["built"] is False and state["approved"] is None
        assert state["missing"] == ["a-package-nobody-has>=1.0"] and state["network"] == "registries"
        if AGENT_PYTHON.exists():
            assert state["present"] == ["ipykernel"]
        waiting = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={})
        assert waiting.status_code == 409 and "a-package-nobody-has" in waiting.json()["detail"]
        assert client.get(f"{_base(aid)}/kernel/environment", headers=colleague).status_code == 403
        assert client.post(f"{_base(aid)}/kernel/environment/build", headers=colleague).status_code == 403
        pip = client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c1", "code": "!pip install x"})
        assert pip.status_code == 409 and "Declare them in Packages" in pip.json()["detail"]
        assert settings.made == []                                                # nothing built before the owner's click


@needs_kernel
def test_built_the_kernel_runs_in_the_notebooks_own_venv(settings):
    settings.interface.notebook_environments = True
    with _client() as client:
        owner = _register(client, "lab")
        aid = _declaring(client, owner)
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        started = _ok(client.post(f"{_base(aid)}/kernel/environment/build", headers=owner))
        assert started["approved"]["by"] and started["approved"]["requirements"] == sorted(DECLARED)
        state = _built(client, owner, aid)
        assert state["built"] is True and state["ok"] is True and len(settings.made) == 1
        try:
            kernel = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={}))
            assert kernel["alive"] is True
            run = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={
                "cell_id": "c1", "code": "import sys, os\nprint(sys.prefix)\nprint(os.environ.get('VIRTUAL_ENV'))"}))
            events, _ = _events(client, owner, aid, run["run"])
            printed = "".join(event.get("text", "") for event in events if event["kind"] == "stream").split()
            venv = Path(printed[0])
            assert venv.name == "venv" and venv.parent.name.endswith(state["key"]) and printed[1] == str(venv)
            assert "xdg" in venv.parts                                            # the cache, not the agent's env
            assert _ok(client.get(f"{_base(aid)}/kernel/environment", headers=owner))["running"] == state["key"]
            records = _ok(client.get(f"{_base(aid)}/kernel/runs?run={run['run']}", headers=owner))
            assert records["environment"]["notebook_environment"] == {"key": state["key"],
                                                                      "requirements": sorted(DECLARED)}
        finally:
            client.post(f"{_base(aid)}/kernel/close", headers=owner, json={})
        approvals = kernel_env.approvals(Path(settings.paths.data_dir) / "codicebook" / f"{aid}.environment")
        assert len(approvals) == 1 and approvals[0]["key"] == state["key"] and approvals[0]["at"]
