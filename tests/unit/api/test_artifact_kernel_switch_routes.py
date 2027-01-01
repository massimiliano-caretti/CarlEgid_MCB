"""
A CodiCEBook's own "Run cells" switch through the real engine (PUT .../runtime/permissions/kernel,
runtime/kernel_switch.py): off by default for every notebook, new or with an older record (an "allowed" record of the
previous version reads as on, a "denied" one as off: no migration); off, every path that runs or loads something is
refused with the reason (open, exec, a widget's message, the browser kernel's record) and the state imports nothing of
the kernel host; only the owner moves it, and turning it on needs a master switch (interface.notebook_kernel, or the
browser kernel) while turning it off never does; switched off while a kernel runs, the kernel is shut down at once,
with its run recorder and its "write the unseen results" hook detached first, so nothing new is recorded or written.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.assistant.artifacts.runtime import kernel_switch
from engine.assistant.artifacts.runtime.ask import Permissions
from engine.tools.code import notebook_kernel as nk
from tests.unit.api.test_artifact_notebook_routes import _notebook, _user_id
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

OFF = "switched off for this CodiCEBook"


def _base(aid: str) -> str:
    return f"/api/artifacts/{aid}/runtime"


class _Stdin:
    def __init__(self):
        self.lines: list[dict] = []

    def write(self, data: bytes) -> None:
        self.lines.append(json.loads(data))

    async def drain(self) -> None:
        return None


class _Process:
    """A kernel helper that ends when asked to (never killed: wait() ends it)."""
    pid = 0

    def __init__(self):
        self.returncode = None
        self.stdin = _Stdin()

    async def wait(self) -> int:
        self.returncode = 0
        return 0


def _running(aid: str, folder: Path) -> tuple[nk.NotebookKernel, dict]:
    seen: dict = {"events": [], "unseen": 0}
    kernel = nk.NotebookKernel(aid, None, "Growth", _Process(), None, folder, nk.KernelLimits())
    kernel.on_event = seen["events"].append                          # as runtime/provenance.py attaches it

    async def unseen(found, runs):
        seen["unseen"] += 1
        return [run.run_id for run in runs]

    kernel.on_unseen = unseen
    kernel.recorder = object()
    nk.host().kernels[aid] = kernel
    return kernel, seen


def test_off_by_default_and_every_running_path_refused_with_the_reason(isolated_settings):
    isolated_settings.interface.notebook_kernel = True
    isolated_settings.interface.notebook_widgets = True
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner)["id"]
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["switch"] == {"on": False} and state["can_run"] is False and state["reason"] == ""
        assert "limits" not in state and state["kernel"] is None and state["languages"]["python"] == ""
        for path, body in (("kernel/open", {}), ("kernel/exec", {"cell_id": "c1", "code": "1"}),
                           ("kernel/complete", {"code": "im", "pos": 2}),
                           ("kernel/comm", {"comm_id": "s1", "data": {"method": "update", "state": {}}})):
            refused = client.post(f"{_base(aid)}/{path}", headers=owner, json=body)
            assert refused.status_code == 403 and OFF in refused.json()["detail"], path
            assert "Run cells switch" in refused.json()["detail"]                   # where to turn it on
        assert nk.host().get(aid) is None                                           # nothing was started

        isolated_settings.interface.notebook_browser_kernel = True
        isolated_settings.interface.artifact_run = True
        record = client.post(f"{_base(aid)}/kernel/browser-run", headers=owner, json={
            "run": "r1", "session": "b1", "code": "1", "status": "ok"})
        assert record.status_code == 403 and OFF in record.json()["detail"]          # nothing new recorded


def test_older_records_read_the_same_and_only_the_owner_moves_it(isolated_settings):
    isolated_settings.interface.notebook_kernel = True
    with _client() as client:
        owner, colleague = _register(client, "lab"), _register(client, "bench")
        allowed, denied = _notebook(client, owner)["id"], _notebook(client, owner)["id"]
        services = client.app.state.services
        database = services.database
        Permissions(database).decide(allowed, True, "lab", "kernel")               # what the previous version wrote
        Permissions(database).decide(denied, False, "lab", "kernel")
        assert _ok(client.get(f"{_base(allowed)}/kernel", headers=owner))["switch"] == {"on": True}
        assert _ok(client.get(f"{_base(denied)}/kernel", headers=owner))["switch"] == {"on": False}

        _ok(client.put(f"/api/artifacts/{allowed}/members/{_user_id(client, colleague)}", json={"role": "editor"},
                       headers=owner))
        for on in (True, False):
            moved = client.put(f"{_base(allowed)}/permissions/kernel", headers=colleague, json={"allowed": on})
            assert moved.status_code == 403
        seen = _ok(client.get(f"{_base(allowed)}/kernel", headers=colleague))
        assert seen["switch"] == {"on": True} and seen["can_run"] is False          # he sees it, never moves it

        isolated_settings.interface.notebook_kernel = False                        # no master switch on
        refused = client.put(f"{_base(denied)}/permissions/kernel", headers=owner, json={"allowed": True})
        assert refused.status_code == 403 and "interface.notebook_kernel" in refused.json()["detail"]
        assert _ok(client.put(f"{_base(allowed)}/permissions/kernel", headers=owner,
                              json={"allowed": False}))["state"] == "denied"        # off: always possible
        isolated_settings.interface.notebook_browser_kernel = True                 # the browser kernel alone
        isolated_settings.interface.artifact_run = True
        assert kernel_switch.masters(services) == ""
        assert _ok(client.put(f"{_base(denied)}/permissions/kernel", headers=owner,
                              json={"allowed": True}))["state"] == "allowed"


def test_switched_off_while_running_the_kernel_is_shut_down_and_nothing_more_recorded(isolated_settings, tmp_path):
    isolated_settings.interface.notebook_kernel = True
    with _client() as client:
        owner = _register(client, "lab")
        aid = _notebook(client, owner)["id"]
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        kernel, seen = _running(aid, tmp_path / "folder")
        try:
            run = nk.Run(run_id="r1", cell_id="c1", code_hash="h")
            run.status, kernel.runs["r1"] = "running", run
            assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["kernel"]["alive"] is True
            assert _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner,
                                  json={"allowed": False}))["state"] == "denied"
            assert nk.host().get(aid) is None and not kernel.alive                  # shut down at once
            assert kernel.process.stdin.lines == [{"op": "shutdown"}]
            assert kernel.closed == "Running cells was switched off: the kernel was shut down and its variables are lost"
            assert seen == {"events": [], "unseen": 0}                              # nothing recorded, nothing written
            assert kernel.on_event is None and kernel.on_unseen is None and kernel.recorder is None
            assert kernel.runs["r1"].status == "dead"
            told = kernel.events[-1]                                                # what a page following it gets
            assert told["kind"] == "closed" and "variables are lost" in told["reason"]
            assert _ok(client.get(f"{_base(aid)}/kernel/events?after=0&wait=0", headers=owner))["closed"] is True
            again = client.post(f"{_base(aid)}/kernel/open", headers=owner, json={})
            assert again.status_code == 403 and OFF in again.json()["detail"]
        finally:
            nk.host().kernels.pop(aid, None)


LOADS = r"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
from tests.support import network_guard
network_guard.install()
import tests.conftest as setup
config = setup.write_isolated_config(Path(sys.argv[1]))
os.environ["CARLEGID_CONFIG"] = str(config)
from engine.core import settings as settings_module
settings_module.get_settings.cache_clear()
settings = settings_module.get_settings()
for name in ("notebook_kernel", "notebook_julia_r", "notebook_widgets", "notebook_browser_kernel"):
    setattr(settings.interface, name, True)
settings.ensure_directories()
from fastapi.testclient import TestClient
from engine.main import create_app
HEAVY = ("engine.tools.code.notebook_kernel", "engine.tools.code.notebook_comms", "engine.tools.code.notebook_sandbox",
         "jupyter_client", "zmq", "ipykernel")
seen = {}
with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
    seen["start"] = [name for name in HEAVY if name in sys.modules]
    aid = client.post("/api/artifacts", json={"title": "N", "kind": "notebook"}).json()["id"]
    base = f"/api/artifacts/{aid}/runtime"
    seen["off"] = client.get(f"{base}/kernel").json()["switch"]
    client.post(f"{base}/kernel/open", json={})
    client.post(f"{base}/kernel/exec", json={"cell_id": "c1", "code": "1"})
    seen["off_loaded"] = [name for name in HEAVY if name in sys.modules]
    client.put(f"{base}/permissions/kernel", json={"allowed": True})
    seen["on"] = client.get(f"{base}/kernel").json()["switch"]
    seen["on_loaded"] = [name for name in HEAVY if name in sys.modules]
print(json.dumps(seen))
"""


def test_switched_off_the_engine_imports_nothing_of_the_kernel_host(tmp_path):
    """A fresh engine with every CodiCEBook setting on: its start, the state of a notebook switched off and its refused
    runs import no module of the kernel host (nor jupyter_client, zmq, ipykernel, which it never imports at all)."""
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[3]
    done = subprocess.run([sys.executable, "-c", LOADS, str(tmp_path)], cwd=root, capture_output=True, text=True,
                          timeout=240)
    assert done.returncode == 0, done.stderr[-2000:]
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    assert seen["start"] == [] and seen["off"] == {"on": False} and seen["off_loaded"] == []
    assert seen["on"] == {"on": True}
    assert seen["on_loaded"] == ["engine.tools.code.notebook_kernel", "engine.tools.code.notebook_comms"]   # limits
