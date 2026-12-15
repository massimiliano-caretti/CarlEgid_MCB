"""
Julia and R CodiCEBooks through the real engine (engine/api/routes/files/artifact_kernel.py, runtime/kernel.py):
off by their own switch (interface.notebook_julia_r) with its words, a missing Julia or R named in the state and in the
refusal, never a crash; on, a Julia or an R notebook the owner allowed runs 1+1 in its REAL kernel (IJulia, IRkernel)
through the same host, Stop interrupts it keeping the variables, the destructive-action guard reads its language, the
run record keeps the language's and the kernel package's versions, and a Python start closes the other language's
kernel. The real part is skipped without the agent's environment, bubblewrap or the language's kernel; slow.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from engine.formats import ipynb
from engine.tools.code import notebook_languages as languages
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

AGENT_PYTHON = Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))


def _installed(language: str) -> bool:
    try:
        languages.kernel_for(language, None)
        return True
    except languages.KernelMissing:
        return False


def _base(aid: str) -> str:
    return f"/api/artifacts/{aid}/runtime"


def _notebook(client, headers, language: str) -> str:
    return _ok(client.post("/api/artifacts", headers=headers, json={
        "title": f"A {language} notebook", "kind": "notebook",
        "files": [{"path": "notebook.ipynb", "content": ipynb.blank(language)}]}))["id"]


def test_julia_and_r_wait_for_their_own_switch_and_a_missing_kernel_is_named(isolated_settings, tmp_path):
    isolated_settings.interface.notebook_kernel = True
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner, "julia")
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["languages"]["python"] == "" and "interface.notebook_julia_r" in state["languages"]["julia"]
        for language in ("julia", "r"):
            refused = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={"language": language})
            assert refused.status_code == 403 and "interface.notebook_julia_r" in refused.json()["detail"]
        unknown = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={"language": "cobol"})
        assert unknown.status_code == 403 and "cobol is not one of them" in unknown.json()["detail"]

        isolated_settings.interface.notebook_julia_r = True
        isolated_settings.interface.notebook_julia = str(tmp_path / "no-julia" / "julia")
        isolated_settings.interface.notebook_r = str(tmp_path / "no-r" / "R")
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["languages"]["julia"].startswith("Julia is not installed at")
        assert state["languages"]["r"].startswith("R is not installed at")
        missing = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={"language": "julia"})
        assert missing.status_code == 503 and missing.json()["detail"].startswith("Julia is not installed at")
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["kernel"] is None      # nothing started


def _events(client, headers, aid, run_id, after=0):
    seen, deadline = [], time.monotonic() + 90
    while time.monotonic() < deadline:
        answer = _ok(client.get(f"{_base(aid)}/kernel/events?after={after}&wait=5", headers=headers))
        seen += answer["events"]
        after = answer["seq"]
        if any(event["kind"] == "done" and event["run"] == run_id for event in answer["events"]):
            return seen, after
    raise AssertionError(seen[-4:])


def _value(events) -> list[str]:
    return [event["output"]["data"]["text/plain"] for event in events if event["kind"] == "output"
            and event["output"].get("output_type") in ("execute_result", "display_data")]


REAL = {"julia": {"two": "2", "set": "x = 41", "slow": "sleep(60)", "again": "x + 1", "back": "42",
                  "delete": 'rm("/home"; recursive=true)', "word": "julia"},
        "r": {"two": "[1] 2", "set": "x <- 41", "slow": "Sys.sleep(60)", "again": "x + 1", "back": "[1] 42",
              "delete": 'unlink("/home", recursive = TRUE)', "word": "r"}}


@pytest.mark.slow
@pytest.mark.skipif(not AGENT_PYTHON.exists() or not shutil.which("bwrap"),
                    reason="the agent's environment (jupyter_client) or bubblewrap is not on this computer")
@pytest.mark.parametrize("language", [pytest.param(name, marks=pytest.mark.skipif(not _installed(name),
                                                                               reason=f"no {name} kernel here"))
                                      for name in ("julia", "r")])
def test_a_julia_or_r_notebook_runs_stops_and_records_through_the_routes(language, isolated_settings):
    cells = REAL[language]
    isolated_settings.interface.notebook_kernel = True
    isolated_settings.interface.notebook_julia_r = True
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"
    for name, value in languages.DEFAULTS.items():                     # the real ones (the test config moves "~")
        setattr(isolated_settings.interface, name, os.path.expanduser(value))
    expected = languages.kernel_for(language, isolated_settings.interface)
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner, language)
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["languages"][language] == ""
        try:
            kernel = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={"language": language}))
            assert kernel["name"] == expected.name and kernel["kernel_package"] == expected.package
            assert kernel["language"].lower() == cells["word"] and kernel["network"] == "off"
            run = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c1", "code": "1+1"}))
            events, after = _events(client, owner, aid, run["run"])
            assert _value(events) == [cells["two"]] and events[-1]["status"] == "ok"

            _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c2", "code": cells["set"]}))
            slow = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c3", "code": cells["slow"]}))
            deadline = time.monotonic() + 30
            while _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["kernel"]["running"] != "c3":
                assert time.monotonic() < deadline
                time.sleep(0.1)
            time.sleep(0.5)
            _ok(client.post(f"{_base(aid)}/kernel/interrupt", headers=owner))
            stopped, after = _events(client, owner, aid, slow["run"], after)
            assert [e for e in stopped if e["kind"] == "done" and e["run"] == slow["run"]][0]["status"] == "error"
            again = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c4", "code": cells["again"]}))
            later, after = _events(client, owner, aid, again["run"], after)
            assert _value(later) == [cells["back"]]                          # Stop kept the variables

            asked = _ok(client.post(f"{_base(aid)}/kernel/exec", headers=owner, json={"cell_id": "c5", "code": cells["delete"]}))
            assert asked["needs_confirmation"] is True and not asked.get("run")

            deadline = time.monotonic() + 20                                 # the records are written by a thread
            while True:
                records = _ok(client.get(f"{_base(aid)}/kernel/runs", headers=owner))
                if len(records["records"]) >= 4 or time.monotonic() > deadline:
                    break
                time.sleep(0.2)
            statuses = {record["cell"]: record["status"] for record in records["records"]}
            assert statuses["c1"] == "ok" and statuses["c3"] == "interrupted"
            environment = list(records["environments"].values())[0]
            assert environment["language"] == language and environment["language_version"] == expected.version
            assert environment["kernel_package"] == expected.package and environment["packages"] > 0
            whole = _ok(client.get(f"{_base(aid)}/kernel/runs?run={run['run']}", headers=owner))["record"]
            assert whole["kernel"]["language_version"] == expected.version
            assert whole["kernel"]["kernel_package"] == expected.package and whole["files_known"] is False

            python = _ok(client.post(f"{_base(aid)}/kernel/open", headers=owner, json={"language": "python"}))
            assert python["name"] == "python3" and python["session"] != kernel["session"]   # the other one closed
        finally:
            client.post(f"{_base(aid)}/kernel/close", headers=owner, json={})
