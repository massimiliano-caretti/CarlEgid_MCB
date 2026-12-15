"""
CodiCEBook widgets through the real engine (engine/api/routes/files/artifact_kernel.py POST .../kernel/comm,
runtime/kernel_widgets.py), with a fake running kernel: the state says whether widgets are drawn (for every viewer)
and, to the owner only, that ipywidgets is missing from its folder; a page's message to a widget is refused with the
switch off, without a running kernel, to a comm the kernel did not open and for anybody but the owner; to an open
widget it reaches the kernel's helper as one checked command; a page coming back gets the models with its resync.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.tools.code import notebook_comms
from engine.tools.code import notebook_kernel as nk
from tests.unit.api.test_artifact_notebook_routes import _notebook, _user_id
from tests.unit.api.test_artifact_routes import _register
from tests.unit.api.test_web_contracts_owner_devices import _client, _ok


def _base(aid: str) -> str:
    return f"/api/artifacts/{aid}/runtime"


class _Stdin:
    def __init__(self):
        self.lines: list[dict] = []

    def write(self, data: bytes) -> None:
        self.lines.append(json.loads(data))

    async def drain(self) -> None:
        return None


def _fake_kernel(aid: str, folder: Path) -> nk.NotebookKernel:
    process = type("Process", (), {"returncode": None, "pid": 0, "stdin": _Stdin()})()
    kernel = nk.NotebookKernel(aid, None, "Growth", process, None, folder, nk.KernelLimits())
    notebook_comms.comm_event(kernel, "comm", {"op": "open", "comm": "s1", "target": notebook_comms.WIDGET_TARGET,
                                               "data": {"state": {"_model_name": "IntSliderModel", "value": 1}}})
    nk.host().kernels[aid] = kernel
    return kernel


def test_a_page_reaches_only_the_owners_running_kernels_widgets(isolated_settings, tmp_path):
    isolated_settings.interface.notebook_kernel = True
    isolated_settings.interface.notebook_widgets_path = str(tmp_path / "widgets")
    message = {"comm_id": "s1", "data": {"method": "update", "state": {"value": 3}, "buffer_paths": []}}
    with _client() as client:
        owner, colleague = _register(client, "lab"), _register(client, "bench")
        aid = _notebook(client, owner)["id"]
        _ok(client.put(f"/api/artifacts/{aid}/members/{_user_id(client, colleague)}", json={"role": "editor"},
                       headers=owner))
        _ok(client.put(f"{_base(aid)}/permissions/kernel", headers=owner, json={"allowed": True}))
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["widgets"] is False and state["widgets_reason"] == ""
        off = client.post(f"{_base(aid)}/kernel/comm", headers=owner, json=message)
        assert off.status_code == 403 and "interface.notebook_widgets" in off.json()["detail"]

        isolated_settings.interface.notebook_widgets = True
        state = _ok(client.get(f"{_base(aid)}/kernel", headers=owner))
        assert state["widgets"] is True and "ipywidgets is not in" in state["widgets_reason"]
        seen = _ok(client.get(f"{_base(aid)}/kernel", headers=colleague))
        assert seen["widgets"] is True and seen["widgets_reason"] == ""          # what is missing: the owner's
        (tmp_path / "widgets" / "ipywidgets").mkdir(parents=True)
        (tmp_path / "widgets" / "ipywidgets" / "__init__.py").write_text("")
        assert _ok(client.get(f"{_base(aid)}/kernel", headers=owner))["widgets_reason"] == ""
        assert client.post(f"{_base(aid)}/kernel/comm", headers=owner, json=message).status_code == 409   # no kernel

        kernel = _fake_kernel(aid, tmp_path / "folder")
        try:
            assert _ok(client.post(f"{_base(aid)}/kernel/comm", headers=owner, json=message)) == {"sent": True}
            assert kernel.process.stdin.lines == [{"op": "comm", "comm": "s1", "data": {
                "method": "update", "state": {"value": 3}, "buffer_paths": []}}]
            for refused, body in ((409, {**message, "comm_id": "not-opened"}),
                                  (409, {"comm_id": "s1", "data": {"method": "exec", "code": "import os"}})):
                answer = client.post(f"{_base(aid)}/kernel/comm", headers=owner, json=body)
                assert answer.status_code == refused
            assert client.post(f"{_base(aid)}/kernel/comm", headers=colleague, json=message).status_code == 403
            assert len(kernel.process.stdin.lines) == 1
            resync = _ok(client.get(f"{_base(aid)}/kernel/events?after=-5&wait=0", headers=owner))
            assert resync["resync"] is True
            assert resync["widgets"]["state"]["s1"]["state"]["value"] == 3      # the page's own update kept
        finally:
            nk.host().kernels.pop(aid, None)
