"""
Julia and R cells of a CodiCEBook through the SAME kernel host as Python (engine/tools/code/notebook_kernel.py,
notebook_languages.py), with the REAL IJulia and IRkernel of this computer: 1+1 gives 2, the kernel runs under the
sandbox plan (no network but its own loopback, no secret variable, its own folder the only writable one, HOME hidden
but for the language's own read-only folders), Stop interrupts the running cell and keeps the variables, the kernel
reports its language's version and the kernel package's. Every kernel started here is stopped. Skipped when the
agent's environment, bubblewrap, Julia / IJulia or R / IRkernel is missing; marked slow (a kernel start takes
seconds).
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from pathlib import Path

import pytest

from engine.tools.code import notebook_kernel as nk
from engine.tools.code import notebook_languages as languages
from engine.tools.code.notebook_sandbox import sandbox_plan

AGENT_PYTHON = Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))


def _installed(language: str) -> bool:
    try:
        languages.kernel_for(language, None)
        return True
    except languages.KernelMissing:
        return False


pytestmark = [pytest.mark.slow,
              pytest.mark.skipif(not AGENT_PYTHON.exists() or not shutil.which("bwrap"),
                                 reason="the agent's environment (jupyter_client) or bubblewrap is not on this computer")]
LANGUAGES = [pytest.param(language, marks=pytest.mark.skipif(not _installed(language),
                                                             reason=f"the {language} kernel is not installed here"))
             for language in ("julia", "r")]
VALUES = {"julia": ("2", "42"), "r": ("[1] 2", "[1] 42")}
# per language: a cell that sets a variable, one that runs long, the variable again, one that probes the sandbox
CELLS = {
    "julia": ("x = 41", "sleep(60)", "x + 1",
              'import Base: println\nprintln(string("{\\"secret\\": ", haskey(ENV, "CARLEGID_PROBE_API_KEY"), '
              '", \\"cwd\\": \\"", pwd(), "\\", \\"home\\": ", isfile(joinpath(homedir(), ".bashrc")), '
              '", \\"wrote\\": ", try; write(joinpath(homedir(), ".codicebook-probe"), "x"); true; catch; false; end, '
              '", \\"inside\\": ", (write("inside.txt", "ok"); true), "}"))'),
    "r": ("x <- 41", "Sys.sleep(60)", "x + 1",
          'cat(sprintf(\'{"secret": %s, "cwd": "%s", "home": %s, "wrote": %s, "inside": %s}\\n\', '
          'tolower(nzchar(Sys.getenv("CARLEGID_PROBE_API_KEY"))), getwd(), '
          'tolower(file.exists(file.path(path.expand("~"), ".bashrc"))), '
          'tolower(tryCatch({writeLines("x", file.path(path.expand("~"), ".codicebook-probe")); TRUE}, '
          'error = function(e) FALSE, warning = function(w) FALSE)), '
          'tolower({writeLines("ok", "inside.txt"); TRUE})))'),
}


def _settings(isolated_settings):
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"
    return isolated_settings


async def _until_done(kernel, run_id, after=0, timeout=90.0):
    seen, deadline = [], time.monotonic() + timeout
    while time.monotonic() < deadline:
        answer = await kernel.wait(after, 5)
        for event in answer["events"]:
            seen.append(event)
            after = event["seq"]
            if (event["kind"] == "done" and event["run"] == run_id) or event["kind"] == "closed":
                return seen, after
    raise AssertionError(f"no end for {run_id}: {seen[-5:]}")


def _plain(events) -> list[str]:
    """The values the cells gave (IJulia: an execute_result; IRkernel: a display_data, its text "[1] 2")."""
    return [event["output"]["data"]["text/plain"] for event in events if event["kind"] == "output"
            and event["output"].get("output_type") in ("execute_result", "display_data")]


def _printed(events) -> str:
    return "".join(event["text"] for event in events if event["kind"] == "stream" and event["name"] == "stdout")


@pytest.mark.parametrize("language", LANGUAGES)
def test_a_julia_or_r_cell_runs_in_the_same_host_and_stop_keeps_its_variables(language, isolated_settings, tmp_path,
                                                                              monkeypatch):
    settings = _settings(isolated_settings)
    monkeypatch.setenv("CARLEGID_PROBE_API_KEY", "must-not-reach-the-kernel")
    services = type("Services", (), {"settings": settings})()
    folder = tmp_path / "codicebook" / language
    limits = nk.KernelLimits(memory_mb=2048, cell_s=0, idle_s=60, budget=1)
    kernel_of = languages.kernel_for(language, None)
    setting, slow_code, again_code, probe = CELLS[language]

    async def scenario():
        host = nk.KernelHost()
        try:
            began = time.monotonic()
            kernel = await host.open(language, owner=None, title=language, python=AGENT_PYTHON, folder=folder,
                                     limits=limits, spec=kernel_of.spec(),
                                     plan_factory=lambda: sandbox_plan(services, folder, limits, None, "", None, kernel_of))
            ready = time.monotonic() - began
            run = await kernel.execute("c1", "1+1")
            events, after = await _until_done(kernel, run.run_id)
            first = time.monotonic() - began
            idle_mb = kernel.memory_mb()
            await kernel.execute("c2", setting)
            slow = await kernel.execute("c3", slow_code)
            while not any(e["kind"] == "busy" and e["run"] == slow.run_id for e in list(kernel.events)):
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.5)                                   # the cell is really sleeping
            stop_at = time.monotonic()
            await kernel.interrupt()
            _, after = await _until_done(kernel, slow.run_id, after)
            stopped = time.monotonic() - stop_at
            again = await kernel.execute("c4", again_code)
            later, after = await _until_done(kernel, again.run_id, after)
            probed = await kernel.execute("c5", probe)
            probe_events, after = await _until_done(kernel, probed.run_id, after)
            return (ready, first, idle_mb, events, stopped, later, probe_events, kernel.describe(),
                    kernel.runs[slow.run_id].status, kernel.runs[slow.run_id].interrupted, kernel.plan)
        finally:
            await host.shutdown_all()

    ready, first, idle_mb, events, stopped, later, probe_events, described, slow_status, slow_interrupted, plan = \
        asyncio.run(scenario())
    print(f"\n{language}: kernel ready in {ready:.2f} s, 1+1 back in {first:.2f} s, idle kernel {idle_mb} MB, "
          f"Stop back in {stopped:.2f} s; plan {plan.mechanisms}")
    two, forty_two = VALUES[language]
    assert _plain(events) == [two] and events[-1]["status"] == "ok"
    assert slow_status == "error" and stopped < 5.0 and slow_interrupted  # interrupted, not killed
    assert _plain(later) == [forty_two]                                      # the variables survived Stop
    assert described["language"].lower() == ("julia" if language == "julia" else "r")
    assert described["language_version"] == kernel_of.version and described["kernel_package"] == kernel_of.package
    assert described["name"] == kernel_of.name and described["network"] == "off"
    printed = json.loads(_printed(probe_events).strip().splitlines()[-1])
    assert printed["secret"] is False and printed["inside"] is True
    assert Path(printed["cwd"]).resolve() == folder.resolve() and (folder / "inside.txt").exists()
    if plan.isolated:
        assert printed["home"] is False                                 # HOME hidden (~/.bashrc not seen)
    assert not (Path.home() / ".codicebook-probe").exists()             # a write to HOME never reaches the disk
