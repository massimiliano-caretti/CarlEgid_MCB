"""
"Stop everything of mine" (SR26-19, engine/agents/runs/stop_everything.py and the runs hold of
engine/core/platform/agents_block.py), with fake runs and REAL child processes (harmless sleepers, each in its own
process group, started through the engine's own helpers):

  - one press ends the user's background sub-agent run, his background terminal command and his running scheduled
    job (its turn found by the job id it carries), kills their process groups, ends the "this turn" grants of their
    chats, records the stopped automation run and holds his automatic runs; his interactive turn (and the grant of
    the chat it works in) and another user's runs and programs survive;
  - pressed twice: nothing more happens, the hold keeps its first time;
  - held scheduling does not fire; Resume fires no burst: a task that fell due while held moves on to its next time
    ("skipped while held") and runs then, a loop goes on from its place; the background wake and the unasked answer
    of a cut message wait as well; the hold is per user, kept after a restart, 0600;
  - a detached turn he started (a Reproduce run: its task carries log_context.DETACHED_JOB) is stopped too;
  - through the real ChatRunner and SchedulerService: a scheduled agent task's real turn is stopped, its schedule
    moves on, and the owner's own chat turn goes on.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.runs import stop_everything as stop_all
from engine.core.ids import new_id
from engine.core.platform import agents_block

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc to see the processes")


@pytest.fixture()
def hold(tmp_path):
    agents_block.configure(tmp_path, owner_id="owner-1")
    yield tmp_path
    agents_block.configure(None)


# --------------------------------------------------------------------------- #
# Real sleepers: a leader and its child in one process group, their pids written down
# --------------------------------------------------------------------------- #

def sleeper(folder: Path, name: str) -> tuple[str, Path]:
    """A shell command: a child sleeper, the leader waiting for it; both pids written under folder/name.*"""
    leader, child = folder / f"{name}.leader", folder / f"{name}.child"
    return f"sleep 300 & echo $! > '{child}'; echo $$ > '{leader}'; wait", folder / name


async def pids_of(base: Path, timeout: float = 10.0) -> tuple[int, int]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            leader = int(base.with_suffix(".leader").read_text().strip())
            child = int(base.with_suffix(".child").read_text().strip())
            return leader, child
        except (OSError, ValueError):
            await asyncio.sleep(0.05)
    raise AssertionError(f"{base.name}: the sleeper did not start")


def alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state not in ("Z", "X")                 # a zombie waiting for its reaper is gone


async def gone(*pids: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(alive(pid) for pid in pids):
            return True
        await asyncio.sleep(0.05)
    return False


def kill_own(*leaders: int) -> None:
    """Cleanup: only the groups this test started, by their own leader pid."""
    for leader in leaders:
        try:
            os.killpg(leader, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


# --------------------------------------------------------------------------- #
# Fakes around the real pieces
# --------------------------------------------------------------------------- #

class FakeRunner:
    """The ChatRunner API the action uses: running_turns(), stop() (the chat's Stop) and the background wake."""

    def __init__(self, permissions):
        self.turns: dict[str, asyncio.Task] = {}
        self.users: dict[str, str | None] = {}
        self.woken: set[str] = set()
        self.stops: list[str] = []
        self.permissions = permissions
        self.background_wake = SimpleNamespace(woken_turn=lambda cid: cid in self.woken)

    def start_turn(self, conversation_id: str, user_id: str | None, work) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(work)       # copies the caller's context (a job's id)
        self.turns[conversation_id], self.users[conversation_id] = task, user_id
        return task

    def running_turns(self):
        return [(cid, self.users[cid], task) for cid, task in self.turns.items() if not task.done()]

    def stop(self, conversation_id: str) -> bool:
        self.stops.append(conversation_id)
        self.permissions.cancel_conversation(conversation_id)
        task = self.turns.get(conversation_id)
        if task is not None and not task.done():
            task.cancel()
            return True
        return False


def iso(delta: timedelta) -> str:
    return (datetime.now(timezone.utc) + delta).isoformat(timespec="seconds")


class FakeTasks:
    """The scheduler's task store: the scheduled tasks by id, what is due, and what the action recorded (a run moves a
    task on by a day, as a daily schedule would)."""

    def __init__(self, *tasks: dict):
        self.rows = {task["id"]: task for task in tasks}
        self.marked: list[tuple[str, str]] = []
        self.recorded: list[tuple[str, str]] = []

    def get(self, task_id):
        return self.rows.get(task_id)

    def list(self, user_id):
        return [task for task in self.rows.values() if task["user_id"] == user_id]

    def mark_run(self, task, status, conversation_id=None):
        self.marked.append((task["id"], status))
        self.rows[task["id"]]["next_run_at"] = iso(timedelta(days=1))

    def record_run(self, task_id, status, conversation_id=None):
        self.recorded.append((task_id, status))

    def due(self, now):
        return [task for task in self.rows.values() if task["enabled"] and task["next_run_at"] <= iso(timedelta())]


def scheduled_task(user_id: str | None, kind: str = "agent_task") -> dict:
    return {"id": new_id(), "user_id": user_id, "title": f"task of {user_id}", "kind": kind, "enabled": True,
            "next_run_at": iso(-timedelta(minutes=1)), "schedule_type": "daily", "schedule": {"time": "07:00"}}


def scheduler_for(tasks: FakeTasks):
    from engine.assistant.scheduler.scheduler_service import SchedulerService

    return SchedulerService(SimpleNamespace(), tasks)


def start_scheduled_job(scheduler, runner, task: dict, conversation_id: str, command: str, folder: Path):
    """What _tick does for a due agent task: a RunningJob and its job task; its turn runs a sleeper and the job only
    listens to it (a stream: cancelling the job alone would leave the turn running, as with the real stream_turn)."""
    from engine.assistant.scheduler.scheduler_service import RunningJob
    from engine.sandbox.core.process import run_process

    async def job():
        running = RunningJob(task["id"], task["title"], task["kind"], task["user_id"])
        scheduler.running[running.id] = running
        try:
            turn = runner.start_turn(conversation_id, task["user_id"],
                                     run_process(command, folder, 600, shell=True))
            await asyncio.shield(turn)
        finally:
            scheduler.running.pop(running.id, None)

    return scheduler._spawn(job(), job_id=task["id"])


def background_shell(manager, registry, user_id: str, conversation_id: str, command: str, folder: Path):
    from engine.tools.code.shell_session import register_background

    async def start():
        process = await manager.start_background(conversation_id, f"server-{user_id}", command, folder,
                                                 folder / "logs")
        register_background(registry, manager, process,
                            SimpleNamespace(conversation_id=conversation_id, user_id=user_id, restricted=False))
        return process
    return start()


def background_agent(services, user_id: str, conversation_id: str, command: str, folder: Path):
    """A background sub-agent run through the real BackgroundAgents: its work runs a sleeper (run_process)."""
    from engine.agents.delegation.background import controller
    from engine.sandbox.core.process import run_process

    context = SimpleNamespace(conversation_id=conversation_id, user_id=user_id, model_name="m", services=services,
                              delegation=None, restricted=False)

    async def work(own_context):
        await run_process(command, folder, 600, shell=True)
        return SimpleNamespace(report="done", status="ok")
    return controller(services).start("researcher", "look things up", context, work=work)


# --------------------------------------------------------------------------- #
# The hold itself
# --------------------------------------------------------------------------- #

def test_the_hold_is_per_user_kept_after_a_restart_and_private(hold):
    assert stop_all.state("u1") == {"held": False, "since": None}
    assert agents_block.set_held("u1", True) is True
    since = agents_block.held_since("u1")
    assert since and agents_block.held_for("u1") and not agents_block.held_for("u2")
    assert not agents_block.held_for(None)                                      # the owner is not u1
    assert stat.S_IMODE((hold / agents_block.HOLD_FILE_NAME).stat().st_mode) == 0o600
    assert json.loads((hold / agents_block.HOLD_FILE_NAME).read_text()) == {"held": {"u1": since}}
    agents_block.configure(hold, owner_id="owner-1")                           # a restart
    assert agents_block.held_for("u1") and agents_block.set_held("u1", True) and agents_block.held_since("u1") == since
    assert agents_block.set_held(None, True) and agents_block.held_for("owner-1")   # no user: the owner
    assert stop_all.resume(None, "u1") == {"held": False, "since": None, "skipped": 0}
    assert agents_block.held_for(None) and not agents_block.blocked_for("u1")      # the Agents button is separate
    (hold / agents_block.HOLD_FILE_NAME).write_text("{broken")
    agents_block.configure(hold, owner_id="owner-1")
    assert not agents_block.held_for(None)                                     # unreadable: nothing held


# --------------------------------------------------------------------------- #
# The action, with real child processes
# --------------------------------------------------------------------------- #

@linux_only
def test_one_press_ends_my_runs_and_their_programs_and_spares_the_rest(hold, tmp_path):
    from engine.agents.runs.background_registry import BackgroundTaskRegistry
    from engine.coding.workspace.shell_sessions import ShellSessionManager
    from engine.security.permissions.grants import KIND_TURN
    from engine.security.permissions.permission_manager import PermissionManager

    async def scenario():
        permissions = PermissionManager({})
        registry, manager, runner = BackgroundTaskRegistry(), ShellSessionManager(), FakeRunner(permissions)
        mine, theirs = scheduled_task("u1"), scheduled_task("u2")
        tasks = FakeTasks(mine, theirs)
        scheduler = scheduler_for(tasks)
        services = SimpleNamespace(
            scheduler=scheduler, background_tasks=registry, permissions=permissions, database=None, residency=None,
            settings=SimpleNamespace(agent=SimpleNamespace(background_agents_max=2),
                                     paths=SimpleNamespace(workspace_dir=tmp_path / "workspace")))
        chat_agent, chat_live, chat_job, chat_other_job, chat_other = (new_id() for _ in range(5))
        leaders = []
        try:
            for chat in (chat_agent, chat_live, chat_job):
                permissions.grants.add(KIND_TURN, {"network": ["pypi.org"]}, user_id="u1", conversation_id=chat)
            # u1: a background sub-agent, a background terminal command in the chat he works in, a scheduled job
            command, agent_pids = sleeper(tmp_path, "agent")
            await background_agent(services, "u1", chat_agent, command, tmp_path)
            command, shell_pids = sleeper(tmp_path, "shell")
            await background_shell(manager, registry, "u1", chat_live, command, tmp_path)
            command, job_pids = sleeper(tmp_path, "job")
            start_scheduled_job(scheduler, runner, mine, chat_job, command, tmp_path)
            # u1 is chatting in chat_live meanwhile: his own turn, not one of the runs
            from engine.sandbox.core.process import run_process
            command, live_pids = sleeper(tmp_path, "live")
            runner.start_turn(chat_live, "u1", run_process(command, tmp_path, 600, shell=True))
            # u2: a background terminal command and a scheduled job of his own
            command, other_shell_pids = sleeper(tmp_path, "other-shell")
            await background_shell(manager, registry, "u2", chat_other, command, tmp_path)
            command, other_job_pids = sleeper(tmp_path, "other-job")
            start_scheduled_job(scheduler, runner, theirs, chat_other_job, command, tmp_path)

            pids = {name: await pids_of(base) for name, base in (
                ("agent", agent_pids), ("shell", shell_pids), ("job", job_pids), ("live", live_pids),
                ("other_shell", other_shell_pids), ("other_job", other_job_pids))}
            leaders = [leader for leader, _ in pids.values()]
            assert all(alive(pid) for pair in pids.values() for pid in pair)

            result = await stop_all.stop_everything(services, runner, "u1")

            assert result["held"] is True and result["already_held"] is False and result["since"]
            assert result["stopped"] == {"scheduled": 1, "background": 2, "woken": 0, "detached": 0, "projects": 0}
            assert result["still_stopping"] == 0 and result["left"] == []
            for name in ("agent", "shell", "job"):                      # the whole process group of each run
                assert await gone(*pids[name]), name
            for name in ("live", "other_shell", "other_job"):           # his own chat, and the other user's work
                assert all(alive(pid) for pid in pids[name]), name
            assert runner.stops == [chat_job]                           # only the scheduled job's turn: the chat Stop
            assert not runner.turns[chat_live].done() and not runner.turns[chat_other_job].done()
            assert mine["id"] not in scheduler.running and theirs["id"] in scheduler.running
            assert tasks.marked == [(mine["id"], stop_all.STOPPED_STATUS)] and tasks.recorded == []
            assert [task.status for task in registry.running()] == ["running"]          # u2's command only
            assert result["revoked_grants"] == 2                        # the agent's and the job's chats
            assert permissions.grants.active("u1", chat_live) and not permissions.grants.active("u1", chat_job)
            assert not permissions.grants.active("u1", chat_agent)
            assert agents_block.held_for("u1") and not agents_block.held_for("u2")

            again = await stop_all.stop_everything(services, runner, "u1")      # idempotent
            assert again["already_held"] is True and again["since"] == result["since"]
            assert again["stopped"] == {"scheduled": 0, "background": 0, "woken": 0, "detached": 0, "projects": 0}
            assert again["revoked_grants"] == 0 and runner.stops == [chat_job]
            assert all(alive(pid) for name in ("live", "other_shell", "other_job") for pid in pids[name])
        finally:
            for task in list(runner.turns.values()):
                task.cancel()
            kill_own(*leaders)
            await manager.shutdown()
            await scheduler.stop()
            await asyncio.sleep(0)

    asyncio.run(scenario())


@linux_only
def test_woken_and_detached_turns_are_stopped_and_other_jobs_are_reported(hold, tmp_path):
    from engine.assistant.scheduler.scheduler_service import RunningJob
    from engine.core import log_context
    from engine.sandbox.core.process import run_process
    from engine.security.permissions.permission_manager import PermissionManager

    async def scenario():
        permissions = PermissionManager({})
        runner, scheduler = FakeRunner(permissions), scheduler_for(FakeTasks())
        scheduler.running["idx"] = RunningJob("idx", "Indexing my notes", "documents", None)
        scheduler.running["sys"] = RunningJob("sys", "Backup", "system", None)
        services = SimpleNamespace(scheduler=scheduler, background_tasks=None, permissions=permissions, database=None)
        chat = new_id()
        command, base = sleeper(tmp_path, "woken")
        runner.woken.add(chat)
        runner.start_turn(chat, None, run_process(command, tmp_path, 600, shell=True))
        reproduced, other = new_id(), new_id()             # a Reproduce run of his, and one of another user
        command, detached_base = sleeper(tmp_path, "detached")
        with log_context.scope(job_id=log_context.DETACHED_JOB + reproduced):     # as engine/api/routes/chat/runs.py
            runner.start_turn(reproduced, None, run_process(command, tmp_path, 600, shell=True))
        command, other_base = sleeper(tmp_path, "other-detached")
        with log_context.scope(job_id=log_context.DETACHED_JOB + other):
            runner.start_turn(other, "u2", run_process(command, tmp_path, 600, shell=True))
        leader, child = await pids_of(base)
        detached, others = await pids_of(detached_base), await pids_of(other_base)
        try:
            result = await stop_all.stop_everything(services, runner, None)        # the owner, from this computer
            assert result["stopped"]["woken"] == 1 and await gone(leader, child)
            assert result["stopped"]["detached"] == 1 and await gone(*detached)
            assert all(alive(pid) for pid in others) and not runner.turns[other].done()
            assert result["left"] == [{"title": "Indexing my notes", "kind": "documents"}]   # never a system job
            assert agents_block.held_for("owner-1")
        finally:
            runner.turns[other].cancel()
            kill_own(leader, detached[0], others[0])

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# Held: nothing of his starts by itself until Resume
# --------------------------------------------------------------------------- #

def test_held_scheduling_does_not_fire_and_resume_fires_no_burst(hold):
    mine, loop, theirs = scheduled_task("u1"), scheduled_task("u1", kind="loop"), scheduled_task("u2")
    tasks = FakeTasks(mine, loop, theirs)
    scheduler = scheduler_for(tasks)
    fired = []

    async def run_user_task(task):
        fired.append(task["kind"] if task["user_id"] == "u1" else task["user_id"])
        tasks.mark_run(task, "completed")                         # a run moves its task on (a loop: by itself)
    scheduler._run_user_task = run_user_task

    def tick():
        async def once():
            await scheduler._tick()
            await asyncio.gather(*list(scheduler._job_tasks))
        fired.clear()
        asyncio.run(once())
        return sorted(fired)

    agents_block.set_held("u1", True)
    assert tick() == ["u2"]                                       # u1's task and loop stay due, u2's runs
    tasks.rows[theirs["id"]]["next_run_at"] = iso(-timedelta(minutes=1))
    assert tick() == ["u2"]
    resumed = stop_all.resume(SimpleNamespace(scheduler=scheduler), "u1")
    assert resumed == {"held": False, "since": None, "skipped": 1}
    assert (mine["id"], stop_all.SKIPPED_STATUS) in tasks.marked and mine["next_run_at"] > iso(timedelta())
    assert tick() == ["loop"]                                     # no burst: the loop goes on, the task does not run
    assert tick() == []
    mine["next_run_at"] = iso(-timedelta(seconds=1))              # its next normal time comes
    assert tick() == ["agent_task"]


def test_a_held_user_is_not_woken_nor_answered_unasked(hold):
    from engine.agents.chat.background_wake import BackgroundWake
    from engine.agents.runs import auto_resume
    from engine.agents.runs.background_registry import BackgroundTaskRegistry

    registry = BackgroundTaskRegistry()
    chat = new_id()
    task = registry.register(chat, "shell", "build", command="make", user_id="u1")
    registry.finish(task, 0)
    woken = []
    links = SimpleNamespace(start_woken_turn=lambda *args, **kwargs: woken.append(args[:2]) or True)
    services = SimpleNamespace(background_tasks=registry, settings=SimpleNamespace(agent=SimpleNamespace(
        background_wake=True, background_wake_per_hour=6, background_wake_network_users=False)),
        conversations=SimpleNamespace(get_conversation=lambda cid: {"id": cid, "user_id": "u1"}))
    wake = BackgroundWake(services, SimpleNamespace(is_busy=lambda cid: False, links=links))
    agents_block.set_held("u1", True)
    wake._wake(chat)
    assert woken == [] and not task.noticed                      # the next turn's step note still tells it
    stop_all.resume(None, "u1")
    wake._wake(chat)
    assert woken == [("u1", chat)] and task.noticed

    streamed = []

    async def stream_turn(request):
        streamed.append(request.conversation_id)
        return
        yield
    runner = SimpleNamespace(is_busy=lambda cid: False, stream_turn=stream_turn,
                             journal=SimpleNamespace(_turn_row=lambda cid: {"conversation_id": cid}))
    row = {"conversation_id": chat, "user_id": None, "options": "{}"}
    agents_block.set_held(None, True)
    asyncio.run(auto_resume._answer(SimpleNamespace(users=None), runner, row))
    assert streamed == []                                         # the [Continue] card waits for him
    stop_all.resume(None, None)
    asyncio.run(auto_resume._answer(SimpleNamespace(users=None), runner, row))
    assert streamed == [chat]


# --------------------------------------------------------------------------- #
# Through the real ChatRunner and SchedulerService
# --------------------------------------------------------------------------- #

def test_a_real_scheduled_turn_stops_and_the_owners_chat_goes_on(services):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.assistant.scheduler.scheduler_service import SchedulerService
    from engine.assistant.scheduler.task_store import TaskStore
    from tests.support.reliability_chat import MODEL, offline

    started: list[str] = []

    async def hang():
        started.append("model")
        await asyncio.sleep(3600)                                 # the model is still answering

    offline(services, [[hang], [hang]], [])
    services.settings.ollama.default_model = MODEL            # the scheduled chat has no model of its own

    async def scenario():
        runner = ChatRunner(services)
        scheduler = SchedulerService(services, TaskStore(services.database))
        services.scheduler = scheduler
        scheduler.attach_runner(runner)
        task = scheduler.tasks.create(None, "Morning summary", "agent_task", "Summarise", "interval",
                                      {"every_minutes": 60})
        scheduler.tasks.reschedule(task["id"], datetime.now().astimezone() - timedelta(minutes=1), "due")
        chat = services.conversations.create_conversation(title="My chat")
        live = runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message="Hello", model=MODEL,
                                                  language="en"))
        reader = asyncio.ensure_future(_drain(live))
        await scheduler._tick()
        for _ in range(200):
            if len(started) == 2 and len(runner.running_turns()) == 2:
                break
            await asyncio.sleep(0.05)
        assert len(runner.running_turns()) == 2
        try:
            result = await stop_all.stop_everything(services, runner, None)
            assert result["stopped"]["scheduled"] == 1 and result["still_stopping"] == 0
            assert [cid for cid, _, _ in runner.running_turns()] == [chat["id"]]      # his chat goes on
            assert task["id"] not in scheduler.running
            stored = scheduler.tasks.get(task["id"])
            assert stored["last_status"] == stop_all.STOPPED_STATUS
            assert stored["next_run_at"] > datetime.now(timezone.utc).isoformat()   # on to its next time
            scheduler.tasks.reschedule(task["id"], datetime.now().astimezone() - timedelta(minutes=1), "due")
            await scheduler._tick()
            assert task["id"] not in scheduler.running                                # held: not fired
        finally:
            runner.stop(chat["id"])
            await asyncio.wait_for(reader, 10)
            await scheduler.stop()
            agents_block.set_held(None, False)

    asyncio.run(scenario())


async def _drain(stream):
    async for _ in stream:
        pass
