"""
The session container in the engine (PC-3.1, sandbox.session_container), with the real services and a fake `podman`
on PATH (tests/support/fake_container_runtime.py): its `exec` runs the command on this computer in a process tree of
its own, so the runs, the reuse between turns and the kill of a timed-out command are real; nothing is pulled.

  - off (the default): plans, runs and tool results are exactly as before;
  - on: a coding session's commands (tests, scripts, the persistent terminal) run in one container, started once
    and reused by later plans; a host Python becomes the image's python3; a timeout kills the command inside;
  - what the container cannot serve (GPU, folders outside the session, a missing image) stays in bubblewrap, and the
    model is told once per chat how to get the image (never pulled);
  - the tool card says which sandbox ran; the engine's job removes a previous run's containers and stops idle ones;
    the chat's deletion stops its containers; Settings (the route) and the live monitor show the state.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb
from engine.sandbox.core import run_cards
from engine.sandbox.session import lifecycle, report
from engine.sandbox.session.manager import MANAGER
from tests.support.fake_container_runtime import install

IMAGE = "docker.io/library/python:3.12-slim"


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    return install(tmp_path, monkeypatch, images=(IMAGE,))


@pytest.fixture()
def registry():
    """The engine's one registry, emptied before and after (a test never leaves a container behind)."""
    def empty():
        MANAGER.close_all()
        MANAGER._failed.clear()
        MANAGER._images.clear()
        MANAGER._chowned.clear()
        MANAGER._setup_done.clear()
        MANAGER.told.clear()
        MANAGER.instance, MANAGER.marker = "", None
    empty()
    yield MANAGER
    empty()


def switch(services, on: bool = True, **agent) -> None:
    services.settings.sandbox.session_container = on
    values = {"sandbox": "task", "sandbox_backend": "bubblewrap", "sandbox_container_image": IMAGE,
              "sandbox_container_engine": "podman", **agent}
    for key, value in values.items():
        setattr(services.settings.agent, key, value)


def context_for(services, tmp_path):
    from engine.tools.framework.base import ToolContext

    project = tmp_path / "proj"
    project.mkdir(exist_ok=True)
    conversation = services.conversations.create_conversation()

    async def ignore(event):
        pass

    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=ignore,
                       project_root=project, restricted=False, computer_access=True)


def plan(context, **options):
    made = sb.plan_for(context, purpose=options.pop("purpose", sb.PURPOSE_TESTS), **options)
    made.net_context = None                     # no deletion snapshot in these unit tests
    return made


def run(made, command, cwd, timeout_s=60, **options):
    return asyncio.run(sb.run_sandboxed(made, command, cwd, timeout_s, workspace=cwd, label="t", **options))


@pytest.fixture()
def no_bubblewrap_runs(monkeypatch):
    """A run that falls back to bubblewrap is recorded, never started (these tests are about the container)."""
    from engine.sandbox.core import process

    started = []
    real = process.run_process

    async def fake_run(command, cwd, timeout_s, **kwargs):
        if command and isinstance(command, list) and Path(str(command[0])).name == "podman":
            return await real(command, cwd, timeout_s, **kwargs)
        started.append(command)
        return 0, "ran in bubblewrap"

    monkeypatch.setattr(process, "run_process", fake_run)
    return started


# --------------------------------------------------------------------------- #
# Off (the default)
# --------------------------------------------------------------------------- #

def test_off_by_default_nothing_changes(services, tmp_path, fake, registry, no_bubblewrap_runs):
    assert services.settings.sandbox.session_container is False
    switch(services, on=False)
    made = plan(context_for(services, tmp_path))
    assert made.session is None and "session-container" not in " ".join(made.mechanisms)
    with run_cards.collecting(run_cards.cards_on(services.settings)) as runs:
        result = run(made, ["python3", "-c", "print(1)"], tmp_path)
    assert result.output == "ran in bubblewrap" and runs == [] and fake.calls() == []
    assert lifecycle.system_job(services.settings) is None


# --------------------------------------------------------------------------- #
# On: one container for the session
# --------------------------------------------------------------------------- #

def test_a_sessions_commands_run_in_one_container_reused_by_later_plans(services, tmp_path, fake, registry):
    switch(services)
    context = context_for(services, tmp_path)
    project = context.project_root
    (project / "hello.py").write_text("import os\nprint('cwd', os.getcwd())\nprint('mark', 'CARLEGID_EXEC' in "
                                      "os.environ)\n")
    first = plan(context)
    assert first.session is not None and first.session.wanted is not None and not first.session.active
    done = run(first, [sys.executable, "hello.py"], project, extra_env={"PYTHONPATH": "/lib", "API_TOKEN": "no"})
    assert done.code == 0 and f"cwd {project}" in done.output and "mark True" in done.output, done.output
    assert first.session.active and first.mechanisms == ["session-container:podman"]
    second = plan(context, purpose=sb.PURPOSE_SCRIPT)
    again = run(second, "echo turn two from $PWD", project)
    assert again.code == 0 and f"turn two from {project}" in again.output
    assert len(fake.calls("run")) == 1 and registry.count() == 1               # started once, reused
    name = first.session.container.spec.name
    execs = [call for call in fake.calls("exec") if call[1] == "-i" and call[-1] != "true"]
    python_run = next(call for call in execs if "hello.py" in call)
    mark = python_run[python_run.index("-e") + 1]
    assert python_run[:5] == ["exec", "-i", "-w", str(project), "-e"] and mark.startswith("CARLEGID_EXEC=")
    assert python_run[-3:] == [name, "python3", "hello.py"] and "PYTHONPATH=/lib" in python_run
    assert not any("API_TOKEN" in part for part in python_run)                # secrets never cross
    shell_run = next(call for call in execs if any("turn two" in part for part in call))
    assert shell_run[-4:-1] == [name, "/bin/bash", "-c"] and shell_run[shell_run.index("-e") + 1] != mark
    assert not fake.calls("pull") and not fake.calls("build")


def test_a_timed_out_command_is_killed_inside_the_container(services, tmp_path, fake, registry):
    switch(services)
    context = context_for(services, tmp_path)
    project = context.project_root
    done = run(plan(context), "echo $$ > pid.txt; exec sleep 60", project, timeout_s=2)
    assert done.code == -1 and done.output.startswith("Timed out")
    pid = int((project / "pid.txt").read_text())
    kills = [call for call in fake.calls("exec") if call[2:4] == ["/bin/sh", "-c"] and "kill -9" in call[4]]
    assert kills and kills[-1][-1].startswith("CARLEGID_EXEC=")
    assert gone(pid), "the command outlived its timeout"
    assert registry.count() == 1                                  # the container stays for the next command


def gone(pid: int, wait_s: float = 5.0) -> bool:
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


def test_the_persistent_terminal_runs_in_the_session_container(services, tmp_path, fake, registry):
    switch(services)
    context = context_for(services, tmp_path)
    project = context.project_root

    async def scenario():
        made = plan(context, purpose=sb.PURPOSE_SESSION)
        shell = await services.shells.session(context.conversation_id, project, made)
        first = await shell.run("export KEPT=yes; echo in $PWD", 30)
        second = await shell.run("echo kept=$KEPT", 30)
        await services.shells.close_conversation(context.conversation_id)
        return made, first, second

    from engine.core.platform.os_support import interactive_shell_argv

    made, first, second = asyncio.run(scenario())
    assert made.session.active and f"in {project}" in first[1] and "kept=yes" in second[1], (first, second)
    mark, name = f"CARLEGID_EXEC={made.session.mark}", made.session.container.spec.name
    started = [call for call in fake.calls("exec") if mark in call and call[1] == "-i"]
    assert started and started[0][-4:] == [name, *interactive_shell_argv()]
    killed = [call for call in fake.calls("exec") if call[-1] == mark and "kill -9" in call[4]]
    assert killed, "the closed terminal's shell is killed inside the container"
    assert len(fake.calls("run")) == 1


# --------------------------------------------------------------------------- #
# What stays in bubblewrap, and what the model is told
# --------------------------------------------------------------------------- #

def test_a_missing_image_keeps_bubblewrap_and_says_how_once(services, tmp_path, fake, registry, no_bubblewrap_runs):
    switch(services)
    fake.change(images=[])
    context = context_for(services, tmp_path)
    first = run(plan(context), ["python3", "-V"], context.project_root)
    second = run(plan(context), ["python3", "-V"], context.project_root)
    assert first.output == second.output == "ran in bubblewrap" and len(no_bubblewrap_runs) == 2
    note = first.note()
    assert f"`podman pull {IMAGE}`" in note and "about 43 MB" in note and "never downloads" in note
    assert "podman pull" not in second.note()                       # once per chat
    assert not fake.calls("run") and not fake.calls("pull")
    described = run_cards.summary(first.plan)
    assert described["session_reason"] == "image_missing" and described["kind"] != "container"


def test_runs_the_container_cannot_serve_stay_in_bubblewrap(services, tmp_path, fake, registry):
    switch(services)
    context = context_for(services, tmp_path)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    gpu = plan(context, gpu=True)
    assert gpu.session.reason == ("gpu" if gpu.gpu else "")       # without a GPU here the plan drops it
    assert plan(context, writable=[outside]).session.reason == "needs_paths"
    assert plan(context, purpose="install").session is None        # installs, app checks, hooks: their own sandbox


# --------------------------------------------------------------------------- #
# The tool card
# --------------------------------------------------------------------------- #

def test_the_tool_card_says_which_sandbox_ran(services, tmp_path, fake, registry):
    from engine.agents.loop.call_ceiling import bounded
    from engine.tools.framework.base import ToolResult

    switch(services)
    context = context_for(services, tmp_path)

    async def tool_run(arguments, ctx):
        done = await sb.run_sandboxed(plan(ctx), ["python3", "-c", "print(2)"], ctx.project_root, 30,
                                      workspace=ctx.project_root, label="t")
        return ToolResult(output=done.output)

    tool = SimpleNamespace(name="run_tests", run=tool_run)
    loop = SimpleNamespace(_services=services, _ctx=context)
    result = asyncio.run(bounded(loop, tool, {"arguments": {}}))
    card = [item for item in result.cards or [] if item["kind"] == "sandbox"]
    assert len(card) == 1 and card[0]["id"]
    entry = card[0]["runs"][0]
    assert entry["kind"] == "container" and entry["session"] is True and entry["runtime"] == "podman"
    assert entry["image"] == IMAGE and entry["network"] == "off" and entry["container"].startswith("carlegid-")
    switch(services, on=False)
    plain = asyncio.run(bounded(loop, SimpleNamespace(name="x", run=lambda a, c: _ok()), {"arguments": {}}))
    assert not plain.cards


async def _ok():
    from engine.tools.framework.base import ToolResult

    return ToolResult(output="ok")


# --------------------------------------------------------------------------- #
# The engine's hooks: the job, the chat's deletion, Settings, the monitor
# --------------------------------------------------------------------------- #

def test_the_engines_job_cleans_a_previous_run_then_stops_idle_ones(services, tmp_path, fake, registry):
    switch(services)
    services.settings.sandbox.container_idle_s = 60
    job = lifecycle.system_job(services.settings)
    assert job is not None and registry.instance
    fake.add_container("carlegid-left-by-a-crash", **{"carlegid.session": registry.instance})
    fake.add_container("carlegid-of-the-staging-copy", **{"carlegid.session": "other"})
    context = context_for(services, tmp_path)
    made = plan(context)
    run(made, ["python3", "-c", "print(3)"], context.project_root)
    asyncio.run(job())                                       # first tick: the leftover goes, ours stays
    assert fake.running() == sorted(["carlegid-of-the-staging-copy", made.session.container.spec.name])
    made.session.container.last_used = 0
    asyncio.run(job())                                       # later ticks: the idle one stops
    assert fake.running() == ["carlegid-of-the-staging-copy"] and registry.count() == 0


def test_the_chats_deletion_and_the_engines_stop_end_its_containers(services, tmp_path, fake, registry):
    switch(services)
    context = context_for(services, tmp_path)
    run(plan(context), ["python3", "-c", "print(4)"], context.project_root)
    (tmp_path / "b").mkdir()
    other = context_for(services, tmp_path / "b")
    run(plan(other), ["python3", "-c", "print(5)"], other.project_root)
    assert registry.count() == 2 and lifecycle.count() == 2
    assert asyncio.run(lifecycle.close_conversation(context.conversation_id)) == 1
    assert asyncio.run(lifecycle.close_all()) == 1 and fake.running() == []


def test_settings_and_the_monitor_show_the_state(services, tmp_path, fake, registry, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from engine.api.contracts.owner_tools import SessionContainerState
    from engine.api.routes.system import session_container, system
    from engine.maintenance import live_monitor

    switch(services)
    context = context_for(services, tmp_path)
    missing = tmp_path / "other"
    (missing / ".carlegid").mkdir(parents=True)
    (missing / ".carlegid" / "sandbox.yaml").write_text("image: ghcr.io/acme/tools:2\n")
    run(plan(context), ["python3", "-c", "print(6)"], context.project_root)
    monkeypatch.setattr(system, "open_code_roots", lambda svc: [str(context.project_root), str(missing)])
    app = FastAPI()
    app.include_router(session_container.router)
    app.state.services = services
    answer = TestClient(app, client=("127.0.0.1", 50000)).get("/api/system/session-container")
    assert answer.status_code == 200, answer.text
    state = answer.json()
    SessionContainerState.model_validate(state)
    assert state["on"] and state["runtime"]["name"] == "podman" and state["default_image"] == IMAGE
    here, there = state["projects"]
    assert (here["image"], here["source"], here["present"], here["get"]) == (IMAGE, "default", True, "")
    assert (there["image"], there["source"], there["present"]) == ("ghcr.io/acme/tools:2", "sandbox.yaml", False)
    assert there["get"] == "podman pull ghcr.io/acme/tools:2" and there["file"] == ".carlegid/sandbox.yaml"
    assert len(state["running"]) == 1 and state["running"][0]["image"] == IMAGE and state["running"][0]["runs"] == 1
    part = live_monitor._containers(services)
    assert part["on"] and part["count"] == 1 and part["busy"] == 0 and part["containers"][0]["project"] == "proj"
    assert report.monitor_part(SimpleNamespace(sandbox=SimpleNamespace(session_container=False))) is not None
    MANAGER.close_all()
    assert report.monitor_part(SimpleNamespace(sandbox=SimpleNamespace(session_container=False))) is None
