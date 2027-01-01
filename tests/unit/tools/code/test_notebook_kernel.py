"""
The CodiCEBook machine kernel (engine/tools/code/notebook_kernel.py) with a REAL ipykernel of the agent's environment,
on the CPU only: it runs 1+1, the sandbox plan is applied to the kernel process itself (no network, no secret
variable, the memory and CPU limits, the HOME hidden, only its own folder writable), Stop interrupts and keeps the
variables, a cut output is said and kept whole in the notebook's folder, an idle kernel closes by itself and a second
notebook is refused by the budget. Every kernel started here is stopped. Skipped without the agent's environment.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import time
from pathlib import Path

import pytest

from engine.tools.code import notebook_kernel as nk

AGENT_PYTHON = Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))
REPOSITORY = Path(__file__).resolve().parents[4]

pytestmark = pytest.mark.skipif(not AGENT_PYTHON.exists() or not shutil.which("bwrap"),
                                reason="the agent's environment (ipykernel) or bubblewrap is not on this computer")


def _settings(isolated_settings):
    isolated_settings.agent.python_executable = AGENT_PYTHON
    isolated_settings.agent.sandbox = "task"
    isolated_settings.agent.sandbox_gpu = "never"                     # the tests never touch the GPU
    return isolated_settings


async def _open(host, key, settings, folder, limits):
    services = type("Services", (), {"settings": settings})()
    return await host.open(key, owner=None, title=f"Notebook {key}", python=AGENT_PYTHON, folder=folder,
                           limits=limits, plan_factory=lambda: nk.sandbox_plan(services, folder, limits, None))


async def _until_done(kernel, run_id, after=0, timeout=60.0):
    """Every event up to the run's "done" (or the kernel's end)."""
    seen, deadline = [], time.monotonic() + timeout
    while time.monotonic() < deadline:
        answer = await kernel.wait(after, 5)
        for event in answer["events"]:
            seen.append(event)
            after = event["seq"]
            if (event["kind"] == "done" and event["run"] == run_id) or event["kind"] == "closed":
                return seen, after
    raise AssertionError(f"no end for {run_id}: {seen[-5:]}")


def _value(events):
    return [event["output"]["data"]["text/plain"] for event in events
            if event["kind"] == "output" and event["output"].get("output_type") == "execute_result"]


def test_a_kernel_runs_under_the_sandbox_plan(isolated_settings, tmp_path, monkeypatch):
    settings = _settings(isolated_settings)
    monkeypatch.setenv("CARLEGID_PROBE_API_KEY", "must-not-reach-the-kernel")
    folder = tmp_path / "codicebook" / "a1"
    limits = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)
    listener = socket.create_server(("127.0.0.1", 0))                  # the engine's loopback: never reached
    port = listener.getsockname()[1]
    probe = (f"import os, json, pathlib\n"
             f"limits = open('/proc/self/limits').read()\n"
             f"cgroup = open('/proc/self/cgroup').read().strip().split('::')[-1]\n"
             f"memory = pathlib.Path('/sys/fs/cgroup' + cgroup + '/memory.max')\n"
             f"for place in ({str(tmp_path)!r}, __import__('sys').prefix):\n"
             f"    try:\n        pathlib.Path(place, 'outside.txt').write_text('x'); outside = place\n"
             f"    except OSError:\n        outside = False\n"
             f"pathlib.Path('inside.txt').write_text('ok')\n"
             f"import socket\ntry:\n    socket.create_connection(('127.0.0.1', {port}), timeout=2).close(); reached = True\n"
             f"except OSError:\n    reached = False\n"
             f"nets = sorted(l.split(':')[0].strip() for l in open('/proc/net/dev').read().splitlines()[2:])\n"
             f"print(json.dumps({{'secret': 'CARLEGID_PROBE_API_KEY' in os.environ, 'nets': nets, 'reached': reached,"
             f" 'repository': os.path.exists({str(REPOSITORY / 'README.md')!r}), 'cwd': os.getcwd(), 'outside': outside,"
             f" 'memory': memory.read_text().strip() if memory.exists() else '', 'cpu': [l for l in limits.splitlines() if l.startswith('Max cpu time')]}}))")

    async def scenario():
        host = nk.KernelHost()
        try:
            began = time.monotonic()
            kernel = await _open(host, "a1", settings, folder, limits)
            run = await kernel.execute("c1", "1+1")
            events, after = await _until_done(kernel, run.run_id)
            first = time.monotonic() - began
            assert _value(events) == ["2"] and events[-1]["status"] == "ok" and events[-1]["count"] == 1
            assert [event["kind"] for event in events][:2] == ["queued", "busy"]
            assert kernel.plan.network is False and kernel.plan.purpose == "script"
            assert kernel.describe()["network"] == "off" and kernel.info["language"] == "python"
            run = await kernel.execute("c2", probe)
            events, after = await _until_done(kernel, run.run_id, after)
            printed = json.loads("".join(event["text"] for event in events if event["kind"] == "stream"))
            idle_mb = kernel.memory_mb()
            return first, printed, idle_mb, kernel.plan
        finally:
            await host.shutdown_all()

    try:
        first, printed, idle_mb, plan = asyncio.run(scenario())
    finally:
        listener.close()
    print(f"\nstart to first result {first:.2f} s; idle kernel {idle_mb} MB; plan {plan.mechanisms}")
    assert first < 10                                                    # the target is 2 s; a busy machine is slower
    assert printed["secret"] is False                                   # no secret-looking variable
    assert printed["cwd"] == str(folder.resolve()) and (folder / "inside.txt").read_text() == "ok"
    assert printed["outside"] is False                                  # the agent's environment: read-only
    assert not (tmp_path / "outside.txt").exists()                      # only its own folder reaches the disk
    if plan.isolated:
        assert printed["nets"] == ["lo"] and printed["reached"] is False   # no network: its own loopback only
        assert printed["repository"] is False                            # the HOME is hidden
    if "systemd-scope" in plan.mechanisms:
        assert printed["memory"] == str(1536 * 1024 * 1024)              # the notebook's memory limit
    if "prlimit" in plan.mechanisms:
        assert str(plan.limits.cpu_s) in printed["cpu"][0]               # the CPU-time limit


def test_stop_interrupts_and_keeps_the_variables_and_a_long_output_is_cut(isolated_settings, tmp_path, monkeypatch):
    settings = _settings(isolated_settings)
    monkeypatch.setattr(nk, "STREAM_CHARS", 100)
    folder = tmp_path / "codicebook" / "b1"
    limits = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await _open(host, "b1", settings, folder, limits)
            await kernel.execute("c1", "x = 41")
            slow = await kernel.execute("c2", "import time\ntime.sleep(60)")
            after = 0
            while not any(e["kind"] == "busy" and e["run"] == slow.run_id for e in list(kernel.events)):
                await asyncio.sleep(0.05)
            began = time.monotonic()
            await kernel.interrupt()
            events, after = await _until_done(kernel, slow.run_id, after)
            stopped = time.monotonic() - began
            error = [e["output"] for e in events if e["kind"] == "output" and e["run"] == slow.run_id][0]
            again = await kernel.execute("c3", "x + 1")
            later, after = await _until_done(kernel, again.run_id, after)
            loud = await kernel.execute("c4", "print('y' * 1000)")
            cut_events, after = await _until_done(kernel, loud.run_id, after)
            return stopped, error, _value(later), cut_events, kernel.runs[loud.run_id]
        finally:
            await host.shutdown_all()

    stopped, error, value, events, run = asyncio.run(scenario())
    print(f"\nStop gave control back in {stopped:.2f} s")
    assert stopped < 1.0 and error["ename"] == "KeyboardInterrupt"
    assert value == ["42"]                                               # the session survived
    cut = [event for event in events if event["kind"] == "cut"][0]
    assert sum(len(e["text"]) for e in events if e["kind"] == "stream") == 100 == cut["shown"]
    assert (folder / cut["file"]).read_text() == "y" * 1000 + "\n"        # the whole text, kept
    assert run.total == 1001 and run.cut["file"] == cut["file"]


def test_an_idle_kernel_closes_and_the_budget_refuses_a_second_notebook(isolated_settings, tmp_path):
    settings = _settings(isolated_settings)
    limits = nk.KernelLimits(memory_mb=1024, cell_s=0, idle_s=60, budget=1)

    async def scenario():
        host = nk.KernelHost()
        try:
            first = await _open(host, "n1", settings, tmp_path / "n1", limits)
            with pytest.raises(nk.KernelRefused) as refused:
                await _open(host, "n2", settings, tmp_path / "n2", limits)
            assert await host.close_idle(time.monotonic() + 30) == 0        # not idle long enough yet
            pid = first.process.pid
            closed = await host.close_idle(time.monotonic() + 61)
            return refused.value, closed, first, pid
        finally:
            await host.shutdown_all()

    refused, closed, first, pid = asyncio.run(scenario())
    assert refused.status == 409 and refused.holder["key"] == "n1" and "Notebook n1" in refused.message
    assert closed == 1 and not first.alive and first.closed.startswith("Closed after 1 minutes")
    assert first.process.returncode is not None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_the_kernel_completes_from_its_live_names_never_while_a_cell_runs(isolated_settings, tmp_path):
    settings = _settings(isolated_settings)
    limits = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await _open(host, "c1", settings, tmp_path / "c1", limits)
            run = await kernel.execute("c1", "import os\nexperiment_rate = 0.5")
            _, after = await _until_done(kernel, run.run_id)
            began = time.monotonic()
            names = await kernel.complete("experiment_ra", 13)
            took = time.monotonic() - began
            began = time.monotonic()
            dotted = await kernel.complete("os.pa", 5)
            warm = time.monotonic() - began
            unicode = await kernel.complete("é = 1\nexperiment_ra", 19)          # code points, not bytes
            slow = await kernel.execute("c2", "import time\ntime.sleep(30)")
            while not kernel.busy or slow.status != "running":
                await asyncio.sleep(0.05)
            began = time.monotonic()
            busy = await kernel.complete("experiment_ra", 13)
            busy_took = time.monotonic() - began
            await kernel.interrupt()
            await _until_done(kernel, slow.run_id, after)
            return names, (took, warm), dotted, unicode, busy, busy_took, len(kernel._completions)
        finally:
            await host.shutdown_all()

    names, took, dotted, unicode, busy, busy_took, pending = asyncio.run(scenario())
    took, warm = took
    print(f"\ncompletion from the kernel: first {took * 1000:.0f} ms, then {warm * 1000:.0f} ms")
    assert names["matches"] == ["experiment_rate"] and (names["start"], names["end"]) == (0, 13)
    assert names["running"] is True and names["busy"] is False and took < nk.COMPLETE_TIMEOUT_S
    assert "path" in dotted["matches"] and (dotted["start"], dotted["end"]) == (3, 5)
    assert unicode["matches"] == ["experiment_rate"] and unicode["start"] == 6
    assert busy["matches"] == [] and busy["busy"] is True and busy_took < 0.2       # never queued behind a run
    assert pending == 0


def test_the_files_a_cell_opens_reach_its_run_record(isolated_settings, tmp_path):
    """The helper's audit hook notes the files a cell reads and writes (a failed cell's: not known, and not given to
    the next one); the engine records the run with their hashes (runtime/provenance.py). Prints the time per run."""
    from types import SimpleNamespace

    from engine.assistant.artifacts.runtime import provenance

    settings = _settings(isolated_settings)
    settings.paths.data_dir = tmp_path / "data"
    folder = tmp_path / "data" / "codicebook" / "p1"
    folder.mkdir(parents=True)
    (folder / "input.csv").write_text("a,b\n1,2\n")
    limits = nk.KernelLimits(memory_mb=1536, cell_s=0, idle_s=60, budget=1)
    services = SimpleNamespace(settings=settings)

    async def run(kernel, cell, code, after):
        provenance.expect(kernel, code)
        queued = await kernel.execute(cell, code)
        events, after = await _until_done(kernel, queued.run_id, after)
        return kernel.runs[queued.run_id], after

    async def scenario():
        host = nk.KernelHost()
        try:
            kernel = await _open(host, "p1", settings, folder, limits)
            provenance.attach(services, "p1", kernel)
            read, after = await run(kernel, "c1", "rows = open('input.csv').read().splitlines()", 0)
            wrote, after = await run(kernel, "c2", "open('output.txt', 'w').write(str(len(rows)))", after)
            failed, after = await run(kernel, "c3", "open('input.csv').read()\n1/0", after)
            quiet, after = await run(kernel, "c4", "x = 1", after)
            timings = []
            for number in range(20):
                began = time.monotonic()
                await run(kernel, f"t{number}", "x = 1", after)
                timings.append(time.monotonic() - began)
                after = kernel.seq
            await kernel.recorder._chain
            return read, wrote, failed, quiet, sorted(timings)[len(timings) // 2]
        finally:
            await host.shutdown_all()

    read, wrote, failed, quiet, median = asyncio.run(scenario())
    print(f"\na cell run, queued to recorded: median {median * 1000:.1f} ms")
    assert read.files["read"] == [str(folder / "input.csv")] and read.files["wrote"] == []
    assert wrote.files["wrote"] == [str(folder / "output.txt")]
    assert failed.status == "error" and failed.files is None                    # not known
    assert quiet.files == {"read": [], "wrote": [], "more": 0}                  # the failed cell's file not carried on
    records, environments = provenance.load(provenance.store_path(SimpleNamespace(settings=settings), "p1"))
    by_cell = {record["cell"]: record for record in records}
    assert by_cell["c1"]["inputs"][0]["path"] == "input.csv" and len(by_cell["c1"]["inputs"][0]["sha256"]) == 64
    assert by_cell["c2"]["written"][0]["path"] == "output.txt"
    assert by_cell["c2"]["depends"][0]["cell"] == "c1"                          # rows, from c1's run
    assert by_cell["c3"]["files_known"] is False and len(environments) == 1
    assert next(iter(environments.values()))["python"].startswith("3.")
