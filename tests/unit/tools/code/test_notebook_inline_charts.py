"""
Charts and desktop windows in a CodiCEBook cell, with a REAL ipykernel of the agent's environment (slow): matplotlib
defaults to the inline backend (the helper's MPLBACKEND), so `plt.show()` yields an image/png output and no
"non-interactive" warning; a tkinter window cannot open (the sandbox has no display) and its error is one the page's
NO_DISPLAY pattern recognises (notebook_render.js: the plain line naming ipywidgets and matplotlib under it). Skipped
without the agent's environment (ipykernel, matplotlib) or bubblewrap.
"""

from __future__ import annotations

import asyncio
import re
import shutil
from pathlib import Path

import pytest

from engine.tools.code import notebook_kernel as nk
from tests.unit.tools.code.test_notebook_kernel import AGENT_PYTHON, _open, _settings, _until_done

RENDER = Path(__file__).resolve().parents[4] / "engine" / "assistant" / "artifacts" / "kinds" / "assets" / \
    "notebook_render.js"

pytestmark = [pytest.mark.slow, pytest.mark.skipif(
    not AGENT_PYTHON.exists() or not shutil.which("bwrap"),
    reason="the agent's environment (ipykernel) or bubblewrap is not on this computer")]

CHART = "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])\nplt.show()"
WINDOW = "import tkinter as tk\nroot = tk.Tk()"


def _no_display_pattern() -> re.Pattern:
    """The page's NO_DISPLAY regular expression, read from notebook_render.js (one definition)."""
    found = re.search(r"var NO_DISPLAY = /(.+)/i;", RENDER.read_text(encoding="utf-8"))
    assert found, "NO_DISPLAY not found in notebook_render.js"
    return re.compile(found.group(1).replace("\\$", r"\$"), re.I)


def test_plt_show_draws_an_inline_png_and_a_tk_window_fails_with_a_recognised_error(isolated_settings, tmp_path):
    settings = _settings(isolated_settings)
    limits = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await _open(host, "m1", settings, tmp_path / "m1", limits)
            run = await kernel.execute("c1", CHART)
            chart, after = await _until_done(kernel, run.run_id, timeout=120)
            run = await kernel.execute("c2", WINDOW)
            window, _ = await _until_done(kernel, run.run_id, after)
            return chart, window
        finally:
            await host.shutdown_all()

    chart, window = asyncio.run(scenario())
    images = [event["output"] for event in chart if event["kind"] == "output"
              and "image/png" in (event["output"].get("data") or {})]
    stderr = "".join(event.get("text", "") for event in chart if event["kind"] == "stream" and event.get("name") == "stderr")
    assert chart[-1]["kind"] == "done" and chart[-1]["status"] == "ok"
    assert len(images) == 1 and images[0]["output_type"] == "display_data"
    assert len(images[0]["data"]["image/png"]) > 1000                     # a real PNG, base64
    assert "non-interactive" not in stderr
    errors = [event["output"] for event in window if event["kind"] == "output"
              and event["output"].get("output_type") == "error"]
    assert errors and errors[0]["ename"] == "TclError"
    print(f"\nchart: {len(images[0]['data']['image/png'])} base64 characters of PNG; window: TclError: {errors[0]['evalue']}")
    assert _no_display_pattern().search(f"{errors[0]['ename']}: {errors[0]['evalue']}")
