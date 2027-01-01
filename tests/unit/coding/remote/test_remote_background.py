"""
Background processes of a remote chat (engine/coding/remote/background.py) through shell_session start / logs /
stop / list, over the FAKE ssh transport (tests/support/remote_ssh.py: the remote scripts run in a local sh, the
supervisor's folder under the test's own XDG_CACHE_HOME; no network, no ssh):

  lifecycle  start (the sandbox badge, the PID), a name already running refused, list, the log's head then its tail,
             the last N lines, stop (its files gone), an unknown name, the exit code of a process that ended
  limits     at most MAX_JOBS running per chat; a reused pid without the process's token is never taken for it
  cleanup    unbinding, moving and deleting the chat, and CarlEgid stopping, stop every process and remove the folder;
             a container's record is removed with its process
"""

from __future__ import annotations

import asyncio
import os
import time
from types import SimpleNamespace

import pytest

from engine.coding.remote import background
from tests.support.remote_ssh import install, trust


@pytest.fixture()
def chat(services, isolated_settings, tmp_path, monkeypatch):
    from engine.coding.remote import binding
    from engine.tools.framework.base import ToolContext

    install(monkeypatch, isolated_settings, tmp_path)
    monkeypatch.setattr(background, "_STARTED", {})
    monkeypatch.setattr(background, "_OBSERVED", set())
    trust(isolated_settings)
    root = tmp_path / "remote" / "app"
    root.mkdir(parents=True)
    conversation = services.conversations.create_conversation(user_id="owner")
    asyncio.run(binding.bind(services, conversation, f"ssh://max@build{root}"))
    conversation = services.conversations.get_conversation(conversation["id"])
    workspace = binding.workspace_for(services, conversation)

    async def emit(event):
        pass

    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          interactive=False, remote=workspace)
    yield SimpleNamespace(services=services, root=root, conversation=conversation, workspace=workspace,
                          context=context, cache=tmp_path / "remote_cache" / "carlegid" / "remote-jobs")
    asyncio.run(background.close_conversation(conversation["id"]))     # nothing outlives the test


def _session(chat, **arguments):
    from engine.coding.remote.tools import swap

    tool = swap(chat.services.tools.get("shell_session"), chat.context)
    return asyncio.run(tool.run(arguments, chat.context))


def _until(check, seconds: float = 10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if (value := check()):
            return value
        time.sleep(0.1)
    raise AssertionError("condition not met in time")


def _folders(chat) -> list:
    return [path for path in chat.cache.rglob("*") if path.is_dir()] if chat.cache.exists() else []


def test_start_list_logs_and_stop_a_remote_server(chat):
    started = _session(chat, action="start", name="dev server", command="echo ready; i=0; "
                       "while :; do i=$((i+1)); echo tick $i; sleep 0.2; done")
    assert started.ok and "'dev_server'" in started.output and "PID" in started.output
    assert started.cards[-1]["runs"] == [{"kind": "host", "network": "off", "remote": "max@build"}]
    again = _session(chat, action="start", name="dev_server", command="sleep 1")
    assert not again.ok and "already running" in again.output
    listed = _session(chat, action="list")
    assert "dev_server: running" in listed.output and "echo ready" in listed.output
    first = _until(lambda: (view := _session(chat, action="logs", name="dev_server")).output.count("tick") and view)
    assert "ready" in first.output and "running" in first.output
    _until(lambda: "tick 8" in _session(chat, action="logs", name="dev_server", lines=3).output)
    tail = _session(chat, action="logs", name="dev_server")
    assert "ready" not in tail.output and len([line for line in tail.output.splitlines() if "tick" in line]) <= 4
    assert _session(chat, action="stop", name="dev_server").ok
    assert "No background processes" in _session(chat, action="list").output
    assert not _session(chat, action="logs", name="dev_server").ok
    assert not _session(chat, action="stop", name="dev_server").ok
    assert not _session(chat, action="watch", name="x").ok                 # not available remotely


def test_an_ended_process_keeps_its_exit_code_and_its_log(chat):
    assert _session(chat, action="start", name="once", command="echo done; exit 3").ok
    _until(lambda: "ended (code 3)" in _session(chat, action="list").output)
    assert "done" in _session(chat, action="logs", name="once").output


def test_at_most_max_jobs_run_and_a_reused_pid_is_not_taken_for_a_process(chat, monkeypatch):
    monkeypatch.setattr(background, "MAX_JOBS", 2)
    assert _session(chat, action="start", name="a", command="sleep 30").ok
    assert _session(chat, action="start", name="b", command="sleep 30").ok
    refused = _session(chat, action="start", name="c", command="sleep 30")
    assert not refused.ok and "2 background processes are already running" in refused.output
    folder = next(path for path in _folders(chat) if any(path.glob("a.pid")))
    for name in ("a", "b"):                                             # stopped by hand: the slot is free again
        asyncio.run(background.stop(chat.workspace, name))
    (folder / "ghost.start").write_text(str(int(time.time())) + "\n")
    (folder / "ghost.pid").write_text(str(os.getpid()))              # alive, but not the process of that name
    (folder / "ghost.tok").write_text("token-not-in-this-command-line")
    (folder / "ghost.cmd").write_text("server\n")
    jobs = asyncio.run(background.listing(chat.workspace))
    assert [(job.name, job.running) for job in jobs] == [("ghost", False)]
    assert asyncio.run(background.stop(chat.workspace, "ghost")) and os.getpid()      # never signalled


def test_unbinding_moving_and_deleting_the_chat_stop_its_processes(chat, monkeypatch):
    from engine.api.chat_deletion import forget_chat
    from engine.coding.remote import binding

    assert _session(chat, action="start", name="w", command="sleep 30").ok
    pid = int(_session(chat, action="start", name="v", command="sleep 30").output.split("PID ")[1].split(")")[0])
    asyncio.run(binding.unbind(chat.services, chat.conversation))
    assert not _folders(chat) or not any(path.glob("*.pid") for path in _folders(chat))
    _until(lambda: not os.path.exists(f"/proc/{pid}") or open(f"/proc/{pid}/stat").read().split()[2] == "Z")
    # a container's record goes with its process (the runtime here: `true`, which removes nothing)
    other = chat.root.parent / "other"
    other.mkdir()
    conversation = chat.services.conversations.get_conversation(chat.conversation["id"])
    asyncio.run(binding.bind(chat.services, conversation, f"ssh://max@build{chat.root}"))
    workspace = binding.workspace_for(chat.services, chat.services.conversations.get_conversation(conversation["id"]))
    from engine.coding.remote import isolation

    prefix = isolation.prefix(isolation.Choice(isolation.NONE), network=False)
    asyncio.run(background.start(workspace, "ctr", "sleep 30", workspace.root, prefix, ("true", "carlegid-run-x")))
    assert any(path.glob("ctr.ctr") for path in _folders(chat))
    conversation = chat.services.conversations.get_conversation(conversation["id"])
    asyncio.run(binding.move(chat.services, conversation, f"ssh://max@build{other}"))     # another folder
    assert not any(path.glob("*.start") for path in _folders(chat))
    workspace = binding.workspace_for(chat.services, chat.services.conversations.get_conversation(conversation["id"]))
    asyncio.run(background.start(workspace, "last", "sleep 30", workspace.root, prefix))
    asyncio.run(forget_chat(chat.services, conversation["id"]))
    assert not any(path.glob("*.start") for path in _folders(chat)) and background.started_count() == 0


def test_carlegid_stopping_stops_every_remote_process(chat):
    assert _session(chat, action="start", name="z", command="sleep 30").ok
    assert background.started_count() == 1
    assert asyncio.run(background.stop_all()) == 1 and background.started_count() == 0
    assert not any(path.glob("*.start") for path in _folders(chat))
