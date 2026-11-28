"""
shell_session action='watch' / 'unwatch' (engine/tools/code/shell_watch.py, T18): a watch of a background process or of
a project file is a background task of kind "watch"; its matches reach the model at the next step boundary as one step
note (engine/agents/loop/turn_notices.py), `until` ends it, it is listed and stopped like the other tasks (the stop
route's registry.stop, or action='unwatch'), a new watch of the same target replaces the old one, the arguments are
checked, files outside the project are refused, and the number of watches of a chat is capped.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.loop.turn_notices import TurnNoticesMixin
from engine.agents.runs import background_registry as br
from engine.agents.runs import output_watch as ow
from engine.agents.runs.background_registry import BackgroundTaskRegistry
from engine.coding.workspace.shell_sessions import ShellSessionManager
from engine.tools.code import shell_watch
from engine.tools.code.shell_session import ShellSessionTool, register_background


class Boundary(TurnNoticesMixin):
    """The part of AgentLoop a step boundary's watch note needs."""

    def __init__(self, services, conversation_id):
        self._services, self._ctx = services, SimpleNamespace(conversation_id=conversation_id)
        self.notes: list[str] = []
        self._trace = SimpleNamespace(event=lambda *args, **kwargs: None)

    def add_note(self, text):
        self.notes.append(text)


def setting(tmp_path, monkeypatch):
    monkeypatch.setattr(ow, "FIRST_DELAY_S", 0.01)
    monkeypatch.setattr(ow, "MAX_DELAY_S", 0.03)
    manager, registry = ShellSessionManager(), BackgroundTaskRegistry()
    services = SimpleNamespace(shells=manager, background_tasks=registry)
    project = tmp_path / "project"
    project.mkdir()
    context = SimpleNamespace(services=services, conversation_id="c", user_id=None, restricted=False,
                              code_root=project, workspace=tmp_path / "work")
    return services, context, project


async def start(services, context, name, command, cwd):
    process = await services.shells.start_background("c", name, command, cwd, cwd / "logs")
    register_background(services.background_tasks, services.shells, process, context)
    return process


async def wait_events(registry, seconds=5.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not registry.with_events("c") and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.02)


def test_matches_reach_the_next_step_boundary_and_until_ends_the_watch(tmp_path, monkeypatch):
    services, context, project = setting(tmp_path, monkeypatch)
    tool, registry = ShellSessionTool(), services.background_tasks
    reported = []
    registry.subscribe_events(reported.append)

    async def scenario():
        await start(services, context, "server", "sleep 0.2; echo 'warn: cold cache'; sleep 0.2; "
                                                 "echo 'ready on :8000'; sleep 30", project)
        result = await tool.run({"action": "watch", "name": "server", "on": "warn", "until": "ready"}, context)
        boundary = Boundary(services, "c")
        boundary._note_watch_events()                     # nothing matched yet: no note
        empty = list(boundary.notes)
        await wait_events(registry)
        await asyncio.sleep(0.6)                          # the `until` line too
        boundary._note_watch_events()
        later = Boundary(services, "c")
        later._note_watch_events()                        # told once
        listed = await tool.run({"action": "list"}, context)
        await services.shells.close_conversation("c")
        return result, empty, boundary.notes, later.notes, listed

    result, empty, notes, later, listed = asyncio.run(scenario())
    assert result.ok and "Watching the output of 'server' (on /warn/, until /ready/, up to 600 s)" in result.output
    assert empty == [] and later == [] and reported
    assert len(notes) == 1
    assert notes[0].startswith("[Watch] 'watch:server' (on /warn/, until /ready/): 2 new matching lines: "
                               "warn: cold cache | ready on :8000; Watch ended: the until pattern matched.")
    task = next(task for task in registry.tasks("c") if task.kind == br.KIND_WATCH)
    assert task.status == br.EXITED and task.exit_code == 0 and not task.notify_on_exit
    assert "- watch:server: exited " in listed.output and "- server: running" in listed.output


def test_a_file_watch_is_stopped_by_the_stop_route_and_by_unwatch(tmp_path, monkeypatch):
    services, context, project = setting(tmp_path, monkeypatch)
    tool, registry = ShellSessionTool(), services.background_tasks
    log = project / "app.log"
    log.write_text("error: before the watch\n")

    async def scenario():
        first = await tool.run({"action": "watch", "path": "app.log", "on": "error", "timeout": 60}, context)
        with open(log, "a") as handle:
            handle.write("error: disk full\n")
        await wait_events(registry)
        task = registry.tasks("c")[0]
        stopped = await registry.stop("c", task.id)       # POST /api/chat/{id}/background-tasks/{task}/stop
        await asyncio.sleep(0.05)
        again = await tool.run({"action": "watch", "path": "app.log", "until": "done"}, context)
        replaced = await tool.run({"action": "watch", "path": "app.log", "until": "finished"}, context)
        await asyncio.sleep(0.05)
        unwatched = await tool.run({"action": "unwatch", "path": "app.log"}, context)
        missing = await tool.run({"action": "unwatch", "path": "app.log"}, context)
        await asyncio.sleep(0.05)
        return first, task, stopped, again, replaced, unwatched, missing

    first, task, stopped, again, replaced, unwatched, missing = asyncio.run(scenario())
    assert first.ok and f"Watching {log}" in first.output and task.kind == br.KIND_WATCH
    assert task.output_path == str(log) and task.command == "on /error/"
    assert stopped is True and task.status == br.STOPPED and not task.events.has_events()   # dropped, never told
    assert again.ok and replaced.ok and "in place of the earlier watch" in replaced.output
    assert unwatched.ok and not missing.ok
    watches = [t for t in registry.tasks("c") if t.kind == br.KIND_WATCH]
    assert [t.status for t in watches] == [br.STOPPED] * 3 and registry.with_events("c") == []


def test_arguments_targets_and_the_cap_are_checked(tmp_path, monkeypatch):
    services, context, project = setting(tmp_path, monkeypatch)
    tool = ShellSessionTool()
    (project / "a.log").write_text("")
    outside = tmp_path / "outside.log"
    outside.write_text("")
    monkeypatch.setattr(shell_watch, "MAX_WATCHES_PER_CHAT", 2)

    async def scenario():
        results = {
            "neither": await tool.run({"action": "watch", "on": "x"}, context),
            "both": await tool.run({"action": "watch", "name": "s", "path": "a.log", "on": "x"}, context),
            "no pattern": await tool.run({"action": "watch", "path": "a.log"}, context),
            "bad regex": await tool.run({"action": "watch", "path": "a.log", "on": "("}, context),
            "no process": await tool.run({"action": "watch", "name": "ghost", "on": "x"}, context),
            "outside": await tool.run({"action": "watch", "path": str(outside), "on": "x"}, context),
            "secret": await tool.run({"action": "watch", "path": ".env", "on": "x"}, context),
        }
        (project / "b.log").write_text("")
        (project / "c.log").write_text("")
        ok = [await tool.run({"action": "watch", "path": name, "on": "x"}, context) for name in ("a.log", "b.log")]
        results["cap"] = await tool.run({"action": "watch", "path": "c.log", "on": "x"}, context)
        for task in services.background_tasks.tasks("c"):
            await services.background_tasks.stop("c", task.id)
        return results, ok

    results, ok = asyncio.run(scenario())
    assert all(not result.ok for result in results.values())
    assert "one of them" in results["neither"].output and "one of them" in results["both"].output
    assert "invalid regex" in results["bad regex"].output
    assert "no background process named ghost" in results["no process"].output
    assert "inside the project" in results["outside"].output and "sensitive" in results["secret"].output
    assert all(result.ok for result in ok) and "2 watches already run" in results["cap"].output


def test_the_schema_offers_watch_with_its_path_judged_by_the_permission_rules(tmp_path):
    tool = ShellSessionTool()
    properties = tool.input_schema["properties"]
    assert {"watch", "unwatch"} <= set(properties["action"]["enum"]) and {"path", "on", "until"} <= set(properties)
    assert tool.operations["watch"].path_arguments == ("path",) and tool.operations["run"].path_arguments == ()
    context = SimpleNamespace(code_root=tmp_path, project_root=tmp_path, workspace=tmp_path)
    assert tool.target_paths({"action": "watch", "path": "app.log", "on": "x"}, context) == [tmp_path / "app.log"]
    assert tool.permission_summary({"action": "watch", "name": "server", "until": "ready"}) == \
        "Chat terminal: watch server for ready"
