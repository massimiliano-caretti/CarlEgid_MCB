"""
The chats' background tasks (engine/agents/runs/background_registry.py, T17): a task is registered running, its watcher
finishes it when its process ends (exit code 0 = exited, else failed), a stopped task is never reported as finished,
the "noticed" flag is shared with the chat terminal's own one (reported once, by a step note or by a wake), finished
entries are capped per chat, a chat's tasks are forgotten with it, and shell_session start registers its process.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.runs import background_registry as br
from engine.agents.runs.background_registry import BackgroundTaskRegistry
from engine.coding.workspace.shell_sessions import ShellSessionManager


def test_a_task_is_finished_by_its_watcher_and_listeners_are_told():
    async def scenario():
        registry = BackgroundTaskRegistry()
        heard = []
        registry.subscribe(heard.append)
        ended = asyncio.Event()

        async def wait():
            await ended.wait()
            return 3

        task = registry.register("c", br.KIND_SHELL, "build", command="make", wait=wait)
        assert task.status == br.RUNNING and registry.unnoticed("c") == []
        ended.set()
        await asyncio.sleep(0.01)
        return registry, task, heard

    registry, task, heard = asyncio.run(scenario())
    assert task.status == br.FAILED and task.exit_code == 3 and task.ended_at and heard == [task]
    assert registry.unnoticed("c") == [task]
    assert registry.take_unnoticed("c") == [task] and registry.unnoticed("c") == [] and task.noticed
    assert task.public()["status"] == "failed" and "stop_with" not in task.public()


def test_exit_zero_is_exited_and_a_task_without_notify_is_never_unnoticed():
    registry = BackgroundTaskRegistry()
    quiet = registry.register("c", "agent", "silent", notify_on_exit=False)
    loud = registry.register("c", "agent", "loud")
    registry.finish(quiet, 0)
    registry.finish(loud, 0)
    assert quiet.status == loud.status == br.EXITED
    assert registry.unnoticed("c") == [loud]


def test_a_stopped_task_tells_nobody():
    async def scenario():
        registry = BackgroundTaskRegistry()
        heard = []
        registry.subscribe(heard.append)
        stopped = []

        async def stop():
            stopped.append(True)
            registry.finish(task, -15)             # the process ends because it was killed
            return True

        task = registry.register("c", br.KIND_SHELL, "server", stop=stop)
        result = await registry.stop("c", task.id)
        again = await registry.stop("c", task.id)
        return task, heard, stopped, result, again, registry

    task, heard, stopped, result, again, registry = asyncio.run(scenario())
    assert result is True and again is False and stopped == [True]
    assert task.status == br.STOPPED and task.exit_code == -15 and heard == [] and registry.unnoticed("c") == []


def test_finished_entries_are_capped_and_forget_drops_a_chat(monkeypatch):
    monkeypatch.setattr(br, "MAX_FINISHED_PER_CHAT", 2)
    registry = BackgroundTaskRegistry()
    running = registry.register("c", "agent", "long")
    for index in range(4):
        registry.finish(registry.register("c", "agent", f"t{index}"), 0)
    registry.register("c", "agent", "last")
    labels = [task.label for task in registry.tasks("c")]
    assert labels == ["long", "t2", "t3", "last"] and running in registry.tasks("c")
    registry.forget("c")
    assert registry.tasks("c") == [] and registry.get("c", running.id) is None


def test_turn_hops_are_given_to_the_tasks_of_that_turn():
    registry = BackgroundTaskRegistry()
    registry.set_turn_hops("c", 2)
    assert registry.register("c", "agent", "a").hops == 2 and registry.register("d", "agent", "b").hops == 0
    registry.set_turn_hops("c", None)
    assert registry.register("c", "agent", "c").hops == 0


def test_output_tail(tmp_path):
    log = tmp_path / "out.log"
    log.write_text("".join(f"line {n}\n" for n in range(50)))
    registry = BackgroundTaskRegistry()
    task = registry.register("c", br.KIND_SHELL, "x", output_path=log)
    assert registry.output_tail(task, 2) == "line 48\nline 49"
    assert registry.output_tail(registry.register("c", "agent", "none")) == ""


def test_shell_session_start_registers_and_shares_the_noticed_flag(tmp_path):
    from engine.tools.code.shell_session import register_background

    async def scenario():
        manager = ShellSessionManager()
        registry = BackgroundTaskRegistry()
        context = SimpleNamespace(services=SimpleNamespace(shells=manager, background_tasks=registry),
                                  conversation_id="c", user_id=None, restricted=False)
        process = await manager.start_background("c", "crash", "echo boom; exit 2", tmp_path, tmp_path / "logs")
        register_background(registry, manager, process, context)
        await process.process.wait()
        await asyncio.sleep(0.01)
        task = registry.tasks("c")[0]
        state = (task.status, task.exit_code, task.output_path == str(process.log_path), task.command)
        exited = manager.take_exited("c")              # the step note takes it: the registry knows it was told
        unnoticed = registry.unnoticed("c")
        server = await manager.start_background("c", "server", "sleep 30", tmp_path, tmp_path / "logs")
        register_background(registry, manager, server, context)
        stopped = await registry.stop("c", registry.tasks("c")[1].id)
        await asyncio.sleep(0.01)
        return state, exited, unnoticed, stopped, registry.tasks("c")[1], manager

    state, exited, unnoticed, stopped, server_task, manager = asyncio.run(scenario())
    assert state == (br.FAILED, 2, True, "echo boom; exit 2")
    assert [p.name for p in exited] == ["crash"] and unnoticed == []
    assert stopped is True and server_task.status == br.STOPPED and manager.background("c").get("server") is None


def test_a_wake_note_marks_the_shell_process_seen(tmp_path):
    async def scenario():
        manager = ShellSessionManager()
        registry = BackgroundTaskRegistry()
        from engine.tools.code.shell_session import register_background

        context = SimpleNamespace(services=SimpleNamespace(shells=manager, background_tasks=registry),
                                  conversation_id="c", user_id=None, restricted=False)
        process = await manager.start_background("c", "job", "exit 0", tmp_path, tmp_path / "logs")
        register_background(registry, manager, process, context)
        await process.process.wait()
        await asyncio.sleep(0.01)
        taken = registry.take_unnoticed("c")
        return taken, manager.take_exited("c")

    taken, exited = asyncio.run(scenario())
    assert [task.label for task in taken] == ["job"] and exited == []
