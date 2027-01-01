"""
CodiCEBook widgets with a REAL ipykernel and the real ipywidgets of interface.notebook_widgets_path (slow): `interact`
over a slider draws its models through the comms, its first output is captured by its Output widget (never the
cell's), the page's update of the slider's value reaches the kernel and the function's printed output changes, the
models are kept for a page that comes back (as Jupyter saves them), and the page cannot reach a comm the kernel did
not open. With the switch off the same cell's comms never leave the kernel. Skipped without ipykernel, ipywidgets
in its folder, or bubblewrap.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path

import pytest

from engine.tools.code import notebook_comms
from engine.tools.code import notebook_kernel as nk

AGENT_PYTHON = Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))
WIDGETS = Path(os.path.expanduser("~/.local/share/carlegid/notebook-widgets"))

pytestmark = [pytest.mark.slow, pytest.mark.skipif(
    not AGENT_PYTHON.exists() or not (WIDGETS / "ipywidgets").is_dir() or not shutil.which("bwrap"),
    reason="the agent's environment (ipykernel), ipywidgets in its own folder or bubblewrap is not on this computer")]

INTERACT = ("from ipywidgets import interact, IntSlider\n"
            "def f(x):\n    print('value', x * 10)\n"
            "shown = interact(f, x=IntSlider(value=1, min=0, max=5))")


def _settings(isolated_settings, on: bool):
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"
    isolated_settings.interface.notebook_widgets = on
    isolated_settings.interface.notebook_widgets_path = str(WIDGETS)
    return isolated_settings


async def _open(host, settings, folder):
    services = type("Services", (), {"settings": settings})()
    limits = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)
    return await host.open("w1", owner=None, title="Widgets", python=AGENT_PYTHON, folder=folder, limits=limits,
                           plan_factory=lambda: nk.sandbox_plan(services, folder, limits, None))


async def _events_until(kernel, after, done, timeout=60.0):
    seen, deadline = [], time.monotonic() + timeout
    while time.monotonic() < deadline:
        answer = await kernel.wait(after, 2)
        for event in answer["events"]:
            seen.append(event)
            after = event["seq"]
        if done(seen):
            return seen, after
    raise AssertionError(f"not seen in time: {[event['kind'] for event in seen][-12:]}")


def _printed(events) -> list[str]:
    """The text the Output widget holds after each of its updates."""
    found = []
    for event in events:
        state = (event.get("data") or {}).get("state") or {} if event["kind"] == "comm" else {}
        if "outputs" in state and state["outputs"]:
            found.append("".join(item.get("text", "") for item in state["outputs"]))
    return found


def test_interact_over_a_slider_changes_the_printed_output(isolated_settings, tmp_path):
    settings = _settings(isolated_settings, True)

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await _open(host, settings, tmp_path / "w1")
            assert kernel.plan.injected_env.get("CODICEBOOK_WIDGETS") == str(WIDGETS.resolve())
            run = await kernel.execute("c1", INTERACT)
            events, after = await _events_until(kernel, 0, lambda seen: any(
                e["kind"] == "done" for e in seen) and any("value 10" in text for text in _printed(seen)))
            opened = {e["data"]["state"]["_model_name"]: e["comm"] for e in events
                      if e["kind"] == "comm" and e["op"] == "open"}
            views = [e["output"]["data"] for e in events if e["kind"] == "output"]
            cell_text = "".join(e.get("text", "") for e in events if e["kind"] == "stream")
            began = time.monotonic()
            await notebook_comms.send(kernel, opened["IntSliderModel"],
                                      {"method": "update", "state": {"value": 3}, "buffer_paths": []})
            moved, after = await _events_until(kernel, after, lambda seen: any("value 30" in t for t in _printed(seen)))
            took = time.monotonic() - began
            with pytest.raises(nk.KernelRefused):
                await notebook_comms.send(kernel, "not-a-comm", {"method": "update", "state": {"value": 1}})
            with pytest.raises(nk.KernelRefused):
                await notebook_comms.send(kernel, opened["IntSliderModel"], {"method": "exec", "code": "1"})
            resync = await kernel.wait(-5, 0)
            return run, events, opened, views, cell_text, took, resync
        finally:
            await host.shutdown_all()

    run, events, opened, views, cell_text, took, resync = asyncio.run(scenario())
    print(f"\nslider moved to the new printed output: {took * 1000:.0f} ms")
    assert {"IntSliderModel", "OutputModel", "VBoxModel", "LayoutModel"} <= set(opened)
    assert views and notebook_comms.VIEW_MIME in views[0]
    assert views[0][notebook_comms.VIEW_MIME]["model_id"] == opened["VBoxModel"]
    assert "value 10" not in cell_text                      # captured by the Output widget, never the cell's
    assert took < 5
    saved = resync["widgets"]
    assert resync["resync"] is True and saved["version_major"] == 2
    slider = saved["state"][opened["IntSliderModel"]]
    assert slider["model_name"] == "IntSliderModel" and slider["state"]["value"] == 3
    assert slider["model_module"] == "@jupyter-widgets/controls"
    output = saved["state"][opened["OutputModel"]]["state"]["outputs"]
    assert output == [{"output_type": "stream", "name": "stdout", "text": "value 30\n"}]


def test_with_the_switch_off_no_comm_leaves_the_kernel(isolated_settings, tmp_path):
    settings = _settings(isolated_settings, False)

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await _open(host, settings, tmp_path / "w2")
            assert "CODICEBOOK_WIDGETS" not in kernel.plan.injected_env
            await kernel.execute("c1", "import sys; sys.path.insert(0, %r)\n%s" % (str(WIDGETS), INTERACT))
            events, _ = await _events_until(kernel, 0, lambda seen: any(e["kind"] == "done" for e in seen))
            return events
        finally:
            await host.shutdown_all()

    events = asyncio.run(scenario())
    assert not [event for event in events if event["kind"].startswith("comm")]
    assert events[-1]["status"] in ("ok", "error")          # the HOME hidden: ipywidgets may not even import
