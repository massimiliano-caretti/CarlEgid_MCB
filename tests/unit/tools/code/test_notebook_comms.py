"""
CodiCEBook widgets with fakes (engine/tools/code/notebook_comms.py, the helper's Comms in
engine/sandbox/helpers/notebook_kernel.py): the engine keeps each widget model's state from the kernel's comms and the
page's updates and gives it back as Jupyter saves it (buffers included); the page reaches only an open widget comm the
kernel opened, with a widget's methods, within the size; the helper's Output widget captures the outputs of the
request it names (never the cell's), honours clear_output(wait), and a callback's print with no Output widget goes to
the comm that triggered it; the sandbox binds ipywidgets' folder read-only only with the switch on.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.sandbox.helpers import notebook_kernel as helper
from engine.tools.code import notebook_comms as comms
from engine.tools.code.notebook_kernel import KernelRefused


def _open(state: comms.CommState, comm: str, model: str, target: str = comms.WIDGET_TARGET, **values) -> dict:
    return state.kernel({"op": "open", "comm": comm, "target": target, "run": "r1",
                         "data": {"state": {"_model_name": model, "_model_module": "@jupyter-widgets/controls",
                                            "_model_module_version": "2.0.0", **values}, "buffer_paths": []},
                         "buffers": []})


def test_the_engine_keeps_the_models_and_saves_them_as_jupyter_does():
    state = comms.CommState()
    event = _open(state, "s1", "IntSliderModel", value=1)
    assert event == {**event, "kind": "comm", "op": "open", "comm": "s1", "origin_run": "r1"}
    state.kernel({"op": "msg", "comm": "s1", "data": {"method": "update", "state": {"value": 2}, "buffer_paths": []}})
    state.kernel({"op": "open", "comm": "i1", "target": comms.WIDGET_TARGET, "buffers": ["iVBORw=="],
                  "data": {"state": {"_model_name": "ImageModel", "format": "png"}, "buffer_paths": [["value"]]}})
    _open(state, "x1", "Other", target="some.other.target")
    assert state.page("s1", {"method": "update", "state": {"value": 4}}) == {
        "method": "update", "state": {"value": 4}, "buffer_paths": []}
    saved = state.snapshot()
    assert saved["version_major"] == 2 and saved["version_minor"] == 0 and set(saved["state"]) == {"s1", "i1"}
    assert saved["state"]["s1"]["model_name"] == "IntSliderModel" and saved["state"]["s1"]["state"]["value"] == 4
    assert saved["state"]["s1"]["model_module"] == "@jupyter-widgets/controls"
    assert saved["state"]["i1"]["buffers"] == [{"path": ["value"], "data": "iVBORw==", "encoding": "base64"}]
    state.kernel({"op": "close", "comm": "s1", "data": {}})
    assert "s1" not in state.snapshot()["state"]


def test_the_page_reaches_only_an_open_widget_with_a_widgets_methods():
    state = comms.CommState()
    _open(state, "s1", "IntSliderModel", value=1)
    _open(state, "x1", "Other", target="some.other.target")
    for comm, data in (("nope", {"method": "update", "state": {}}), ("x1", {"method": "update", "state": {}}),
                       ("s1", {"method": "exec", "code": "import os"}), ("s1", "update"),
                       ("s1", {"method": "update", "state": {"value": "x" * comms.MAX_MESSAGE_CHARS}}),
                       ("s1", {"method": "update", "state": [1]}),
                       ("s1", {"method": "update", "state": {"_model_name": "Other"}}),
                       ("s1", {"method": "update", "state": {"new_trait": 1}})):
        with pytest.raises(ValueError):
            state.page(comm, data)
    assert state.page("s1", {"method": "custom", "content": {"event": "click"}, "extra": 1}) == {
        "method": "custom", "content": {"event": "click"}}
    assert state.models["s1"]["state"]["value"] == 1


def test_send_refuses_with_the_kernels_refusal_and_sends_the_checked_message():
    sent = []

    class Kernel:
        last_active = 0.0

        async def _send(self, command):
            sent.append(command)

    kernel = Kernel()
    comms.comm_event(kernel, "comm", {"op": "open", "comm": "b1", "target": comms.WIDGET_TARGET,
                                      "data": {"state": {"_model_name": "ButtonModel"}}})
    asyncio.run(comms.send(kernel, "b1", {"method": "custom", "content": {"event": "click"}}))
    assert sent == [{"op": "comm", "comm": "b1", "data": {"method": "custom", "content": {"event": "click"}}}]
    assert kernel.last_active > 0
    with pytest.raises(KernelRefused) as refused:
        asyncio.run(comms.send(kernel, "b2", {"method": "custom"}))
    assert refused.value.status == 409
    assert comms.widget_state(kernel)["state"]["b1"]["model_name"] == "ButtonModel"
    assert comms.widget_state(SimpleNamespace()) is None
    printed = comms.comm_event(kernel, "comm_output", {"comm": "b1", "output": {"output_type": "stream", "text": "x"}})
    assert printed == {"kind": "comm_output", "comm": "b1", "output": {"output_type": "stream", "text": "x"}}


def test_the_helper_captures_an_output_widgets_outputs(monkeypatch):
    emitted = []
    monkeypatch.setattr(helper, "emit", lambda event, **fields: emitted.append({"ev": event, **fields}))

    def message(kind, content, parent="", buffers=None):
        return {"header": {"msg_type": kind}, "content": content, "parent_header": {"msg_id": parent},
                "buffers": buffers or []}

    async def scenario():
        relay = helper.Relay("/tmp", 1000, helper.Comms())
        relay.runs["exec-1"] = {"run": "r1", "shown": 0, "total": 0, "file": "", "handle": None, "kept": [],
                                "reply": None, "idle": False, "started": 0.0}
        relay.iopub(message("comm_open", {"comm_id": "o1", "target_name": "jupyter.widget", "data": {
            "state": {"_model_name": "OutputModel", "outputs": [], "msg_id": ""}, "buffer_paths": []}}, "exec-1",
            [b"\x00\x01"]))
        relay.iopub(message("comm_msg", {"comm_id": "o1", "data": {"method": "update", "state": {"msg_id": "exec-1"}}},
                            "exec-1"))
        relay.iopub(message("stream", {"name": "stdout", "text": "value 10\n"}, "exec-1"))
        relay.iopub(message("clear_output", {"wait": True}, "exec-1"))
        relay.iopub(message("stream", {"name": "stdout", "text": "value 20\n"}, "exec-1"))
        await asyncio.sleep(helper.Comms.FLUSH_S * 3)
        relay.iopub(message("comm_msg", {"comm_id": "o1", "data": {"method": "update", "state": {"msg_id": ""}}},
                            "exec-1"))
        relay.iopub(message("stream", {"name": "stdout", "text": "after\n"}, "exec-1"))
        relay.comms.requests["page-1"] = "b1"
        relay.iopub(message("stream", {"name": "stdout", "text": "clicked\n"}, "page-1"))
        relay.iopub(message("status", {"execution_state": "idle"}, "page-1"))

    asyncio.run(scenario())
    opened = emitted[0]
    assert opened["ev"] == "comm" and opened["op"] == "open" and opened["run"] == "r1"
    assert opened["buffers"] == ["AAE="]
    updates = [e["data"]["state"]["outputs"] for e in emitted if e["ev"] == "comm" and "outputs" in e["data"].get("state", {})]
    assert updates[-1] == [{"output_type": "stream", "name": "stdout", "text": "value 20\n"}]
    streams = [e for e in emitted if e["ev"] == "stream"]
    assert [e["text"] for e in streams] == ["after\n"]                 # captured outputs never reach the cell
    assert {"ev": "comm_output", "comm": "b1",
            "output": {"output_type": "stream", "name": "stdout", "text": "clicked\n"}} in emitted
    json.dumps(emitted)


def test_the_sandbox_binds_the_widgets_folder_only_with_the_switch_on(tmp_path):
    from engine.tools.code.notebook_sandbox import widgets_folder
    (tmp_path / "ipywidgets").mkdir()
    interface = SimpleNamespace(notebook_widgets=False, notebook_widgets_path=str(tmp_path))
    assert widgets_folder(SimpleNamespace(interface=interface)) is None
    interface.notebook_widgets = True
    assert widgets_folder(SimpleNamespace(interface=interface)) == tmp_path.resolve()
    for value in ("", "relative/folder", str(tmp_path / "missing")):
        interface.notebook_widgets_path = value
        assert widgets_folder(SimpleNamespace(interface=interface)) is None
