"""
Container tasks (T46: container_task, engine/agents/delegation/container_tasks.py), with FAKE sandbox / container
runners (no podman, docker or real sandboxed process):

  - through the real ChatRunner (multi-turn): turn 1 starts 2 attempts in the background in the project's environment;
    the copies work at once (each a coder in its own worktree; their model calls one at a time, their sandboxed test
    runs side by side, every run in the environment: no network, the secret by name only); the idle chat is woken
    with the comparison card on its message; turn 3 applies attempt 1 (restore point); turn 4 reads the applied file;
  - sub-tasks: one isolated-work card per sub-task;
  - stop: the run is cancelled, its container removed by its label, its copies dropped, nothing reported;
  - refusals: a network user, no project, plan mode, an unknown environment, a missing secret, no isolation here;
  - QueuedModels: the copies' model calls queue, their tool steps do not.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from engine.agents.chat import background_wake as bw
from engine.agents.delegation import background, container_tasks
from engine.agents.specialists.arena_runner.common import APPROACH_HINTS
from engine.coding.strategies.arena import arena_store
from engine.sandbox.core import container, detection
from engine.sandbox.core import limits as limits_module
from tests.support.reliability_chat import drain
from tests.unit.agents.chat.test_background_wake_turns import idle
from tests.unit.agents.chat.test_workflow_examples import COMPACTION_KEYS, MODEL, call, make_project, \
    runner_with_small_model
from tests.unit.coding.workspace.test_agent_web_hooks import make_context

SECRET = "tok-123-never-in-argv"
ENVIRONMENT = "base: host\nsetup: python -m venv $CARLEGID_ENV_CACHE/venv\nsecrets: [API_TOKEN]\nenv: {MODE: ci}\n"
FIXES = {1: "def average(values):\n    if not values:\n        return 0.0\n    return sum(values) / len(values)\n",
         2: "def average(values):\n    return sum(values) / len(values) if values else 0.0\n"}
COPY = re.compile(r"ISOLATED COPY of the project: (\S+)")
SECOND_APPROACH = f"Approach for this attempt: {APPROACH_HINTS[1]}"


# --------------------------------------------------------------------------- #
# Fakes: the sandbox, the processes, the attempts' model
# --------------------------------------------------------------------------- #

class Processes:
    """
    run_process of the code tools: records every sandboxed command, a test run takes a while and passes. With
    `together`, a run waits (30 s at most) until that many runs are in flight at once: the copies' runs overlap however
    late the other copy's run starts (on a loaded machine the two copies drifted more than one 0.2 s run apart and the
    peak was 1); runs started one after another never meet and the peak stays below `together`.
    """

    def __init__(self, block: asyncio.Event | None = None, together: int = 0):
        self.calls: list[tuple[list[str], dict]] = []
        self.active = self.peak = 0
        self.block = block
        self.together = together
        self.met: asyncio.Event | None = None

    async def run(self, command, cwd, timeout, *args, base_env=None, extra_env=None, **kwargs):
        self.calls.append((list(command) if not isinstance(command, str) else [command], dict(base_env or {})))
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.block is not None:
                await self.block.wait()
            if self.together:
                self.met = self.met or asyncio.Event()
                if self.active >= self.together:
                    self.met.set()
                try:
                    await asyncio.wait_for(self.met.wait(), 30)
                except TimeoutError:
                    pass                                 # never together: the peak the test reads says so
            await asyncio.sleep(0.2)
        finally:
            self.active -= 1
        return 0, "2 passed in 0.10s"


def fake_sandbox(monkeypatch, tmp_path, processes):
    from engine.sandbox.core import process as execution            # where the sandbox runner starts programs

    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(limits_module, "systemd_scope_works", lambda: False)
    monkeypatch.setattr(execution, "run_process", processes.run)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))

    async def setup_runner(argv, cwd, env, timeout, log):
        assert SECRET not in " ".join(argv) and "API_TOKEN" not in env          # the setup never gets a secret
        (Path(env["CARLEGID_ENV_CACHE"]) / "venv" / "bin").mkdir(parents=True)
        return 0

    monkeypatch.setattr(container_tasks, "SETUP_RUNNER", setup_runner)


class AttemptModel:
    """The copies' coder: write the fix of its attempt, run the tests, report. Counts its model calls in flight."""

    def __init__(self, main_stream, main_chat):
        self.main_stream, self.main_chat = main_stream, main_chat
        self.active = self.peak = 0
        self.copies: set[str] = set()
        self.steps: dict[str, int] = {}
        self.hold: asyncio.Event | None = None

    @staticmethod
    def copy_of(messages) -> str:
        found = COPY.search("\n".join(str(m.get("content") or "") for m in messages))
        return found.group(1) if found else ""

    def chat_stream(self, model, messages, tools=None, *args, **kwargs):
        root = self.copy_of(messages)
        if not root:
            return self.main_stream(model, messages, tools, *args, **kwargs)
        self.copies.add(root)
        last = str(messages[-1].get("content") or "")
        # attempt 2 by its own approach line: "edge cases" alone is also in the code-review pack, which the brief of
        # attempt 1 carries when the temporary folder's path does not say "pytest" twice (TMPDIR=/tmp/cg1)
        number = 2 if SECOND_APPROACH in "\n".join(str(m.get("content") or "") for m in messages) else 1
        if last.startswith("[Before using the tools]"):                # the analysis side question
            chunk = {"message": {"content": "Analysis: guard the empty list in calc.py."}, "done": True}
        elif last.startswith("[Internal context compaction request"):
            chunk = {"message": {"content": json.dumps(dict.fromkeys(COMPACTION_KEYS, "as above"))}, "done": True}
        else:
            step = self.steps.get(root, 0)
            self.steps[root] = step + 1
            chunk = [call("read_file", path="calc.py"), call("write_file", path="calc.py", content=FIXES[number]),
                     call("run_tests")][step] if step < 3 else \
                {"message": {"content": f"Fixed average() in calc.py (attempt {number}); the tests pass."}, "done": True}

        async def stream():
            self.active += 1
            self.peak = max(self.peak, self.active)
            try:
                if self.hold is not None:
                    await self.hold.wait()
                await asyncio.sleep(0.05)
                yield chunk
            finally:
                self.active -= 1
        return stream()

    async def chat(self, model, messages, *args, **kwargs):
        text = "\n".join(str(m.get("content") or "") for m in messages)
        if "You review a code change" in text:
            return {"content": "RATING: 8\nSUMMARY: handles the empty list."}
        if "Two code changes" in text:
            return {"content": "WINNER: A\nREASON: the clearer guard."}
        return await self.main_chat(model, messages, *args, **kwargs)


def container_chat(services, tmp_path, monkeypatch, processes):
    monkeypatch.setattr(bw, "DEBOUNCE_S", 0.05)
    monkeypatch.setattr(background, "POLL_S", 0.01)
    fake_sandbox(monkeypatch, tmp_path, processes)
    project = make_project(tmp_path)
    (project / ".carlegid").mkdir()
    (project / ".carlegid" / "environment.yaml").write_text(ENVIRONMENT)
    container_tasks.secret_store(services, "API_TOKEN").save(SECRET)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    attempts = AttemptModel(fake.chat_stream, fake.chat)
    services.ollama.chat_stream, services.ollama.chat = attempts.chat_stream, attempts.chat
    for name, value in (("background_wake", True), ("think_tool", "off"), ("delegation_retry", "off"),
                        ("arena_cross_tests", False), ("harness_delegation", "off"),
                 ("warm_test_runner", False)):      # the fake is the cold run's process layer (warm: test_warm_tests)
        setattr(services.settings.agent, name, value)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("container_task", "arena", "read_file")]

    services.tool_selector.select = select
    chat = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(chat["id"], code_folder=str(project))
    return runner, fake, attempts, chat, project


def tool_context(services, chat, project):
    """A direct call of the tool in the chat (its model is the chat's)."""
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=chat["id"], model_name=MODEL, services=services, emit=emit, project_root=project)


def request(chat, message):
    from engine.agents.chat.runner import ChatTurnRequest

    return ChatTurnRequest(conversation_id=chat["id"], message=message, model=MODEL, language="en", verification="off")


def allowing(services):
    async def run(stream):
        return await drain(stream, lambda event: services.permissions.resolve(event["request_id"], "allow_once"))
    return run


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_two_attempts_in_containers_wake_the_chat_with_the_card_and_one_is_applied(services, tmp_path, monkeypatch):
    processes = Processes(together=2)
    runner, fake, attempts, chat, project = container_chat(services, tmp_path, monkeypatch, processes)
    cid, run = chat["id"], allowing(services)

    async def scenario():
        fake.scripts = [call("container_task", task="Fix average() on an empty list", attempts=2),
                        {"message": {"content": "Two attempts are running in containers."}, "done": True},
                        {"message": {"content": "Both attempts are ready: compare them on the card."}, "done": True}]
        first = await run(runner.stream_turn(request(chat, "Fix average() in 2 parallel containers")))
        await idle(services, runner, chat, seconds=60)
        record = next(r for r in arena_store(services).for_conversation(cid) if r.kind == "arena")
        compared = [(len(a.changes), bool(a.diff), a.tests_ran, a.tests_passed) for a in record.attempts]
        fake.scripts = [call("arena", action="apply", arena_id=record.id, attempt=1),
                        {"message": {"content": "Attempt 1 is applied."}, "done": True}]
        third = await run(runner.stream_turn(request(chat, "Apply attempt 1")))
        fake.scripts = [call("read_file", path="calc.py"),
                        {"message": {"content": "calc.py returns 0.0 for an empty list."}, "done": True}]
        fourth = await run(runner.stream_turn(request(chat, "What does calc.py do now?")))
        return first, third, fourth, record.id, compared

    first, third, fourth, arena_id, compared = asyncio.run(scenario())
    for events in (first, third, fourth):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    task = services.background_tasks.tasks(cid)[0]
    assert task.kind == "agent" and task.status == "exited" and task.label.startswith("containers (default) x2: ")
    assert f"arena {arena_id}: 2 copies ready" in task.summary and task.noticed
    # the copies worked at once, each in its own worktree; their model calls one at a time, their test runs together
    assert len(attempts.copies) == 2 and attempts.peak == 1 and processes.peak == 2
    assert not any(Path(root).exists() for root in attempts.copies)                  # dropped after scoring
    # every sandboxed run of the copies ran in the environment: bubblewrap, no network, the secret by name only
    assert processes.calls
    for argv, env in processes.calls:
        bubblewrap = "/usr/bin/bwrap" in argv or any(arg.endswith(("bwrap-seccomp.sh", "bwrap-scoped.sh"))
                                                     for arg in argv)          # SEC-3, SBX-IPC-2 (filter off)
        assert bubblewrap and "--unshare-net" in argv and SECRET not in " ".join(argv)
        assert env["API_TOKEN"] == SECRET and env["MODE"] == "ci" and env["CARLEGID_ENVIRONMENT"] == "default"
    log = (Path(services.settings.paths.workspace_dir) / cid / "logs" / ".sandbox_runs.jsonl")
    assert not log.exists() or SECRET not in log.read_text()
    # turn 2 woke by itself, its message carrying the comparison card after the background marker
    messages = services.conversations.list_messages(cid)
    users = [m for m in messages if m["role"] == "user"]
    assert [a.get("kind") for a in users[1]["attachments"]] == ["background_task", "arena"]
    assert users[1]["attachments"][1]["arena_id"] == arena_id
    assert compared == [(1, True, True, 2), (1, True, True, 2)]               # both diffs and test results compared
    record = arena_store(services).get(arena_id)
    # turn 3 applied attempt 1 (restore point); turn 4 reads the applied file
    assert record.status == "applied" and record.applied_attempt == 1 and record.checkpoint_id
    assert (project / "calc.py").read_text() == FIXES[1]
    read = next(m for m in services.conversations.list_messages(cid)[::-1] if m.get("tool_name") == "read_file")
    assert "return 0.0" in read["content"]


def test_independent_sub_tasks_give_one_card_each(services, tmp_path, monkeypatch):
    processes = Processes()
    runner, fake, attempts, chat, project = container_chat(services, tmp_path, monkeypatch, processes)
    context = tool_context(services, chat, project)

    async def scenario():
        tool = services.tools.get("container_task")
        result = await tool.run({"tasks": ["Fix average()", "Document average()"]}, context)
        await asyncio.gather(*background.controller(services)._runs.values(), return_exceptions=True)
        return result

    result = asyncio.run(scenario())
    assert result.ok and "2 isolated copies in environment default" in result.output
    task = services.background_tasks.tasks(chat["id"])[0]
    assert len(task.cards) == 2 and {card["arena_kind"] for card in task.cards} == {"delegate"}
    assert "2 of 2 sub-tasks ready" in task.summary


def test_stop_removes_the_container_and_drops_the_copies(services, tmp_path, monkeypatch):
    block = asyncio.Event()
    processes = Processes(block)
    runner, fake, attempts, chat, project = container_chat(services, tmp_path, monkeypatch, processes)
    (project / ".carlegid" / "environment.yaml").write_text("base: python:3.12-slim\nsecrets: [API_TOKEN]\n")
    monkeypatch.setattr(container, "engine_for", lambda agent=None: "/usr/bin/podman")
    monkeypatch.setattr(container, "image_present", lambda engine, image: True)
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    removed: list[str] = []
    monkeypatch.setattr(container, "remove_containers", lambda engine, run_id: removed.append(run_id) or 1)
    context = tool_context(services, chat, project)

    async def scenario():
        result = await services.tools.get("container_task").run({"task": "Fix average()", "attempts": 2}, context)
        for _ in range(400):                                   # until both copies are inside a container run
            if processes.active == 2:
                break
            await asyncio.sleep(0.02)
        roots = set(attempts.copies)
        task = services.background_tasks.tasks(chat["id"])[0]
        stopped = await services.background_tasks.stop(chat["id"], task.id)
        await asyncio.gather(*background.controller(services)._runs.values(), return_exceptions=True)
        await asyncio.sleep(0.05)
        return result, roots, task, stopped

    result, roots, task, stopped = asyncio.run(scenario())
    assert result.ok and stopped and task.status == "stopped" and not task.noticed
    assert len(removed) == 2                                             # each running container, by its label
    assert roots and not any(Path(root).exists() for root in roots)      # every copy dropped
    record = next(r for r in arena_store(services).for_conversation(chat["id"]))
    assert record.status == "failed" and record.message == "stopped"
    argv = processes.calls[0][0]
    engine_at = argv.index("/usr/bin/podman")
    assert argv[engine_at + 1] == "run" and argv[argv.index("--network") + 1] == "none"
    assert argv[argv.index("API_TOKEN") - 1] == "-e" and SECRET not in " ".join(argv)
    assert processes.calls[0][1]["API_TOKEN"] == SECRET                 # the engine reads it from its environment


# --------------------------------------------------------------------------- #
# Refusals
# --------------------------------------------------------------------------- #

def test_refusals(services, tmp_path, monkeypatch):
    fake_sandbox(monkeypatch, tmp_path, Processes())
    project = make_project(tmp_path)
    tool = services.tools.get("container_task")
    assert tool.keyword_only and tool.owner_only and services.permissions.policy_for("container_task") == "ask"

    def refused(arguments, **extra):
        context, _ = make_context(services, **{"project_root": project, **extra})
        result = asyncio.run(tool.run(arguments, context))
        assert not result.ok
        return result.output

    assert "access to the computer" in refused({"task": "x"}, restricted=True)          # a network user
    assert "open project" in refused({"task": "x"}, project_root=None)
    assert "plan mode" in refused({"task": "x"}, plan_mode=True)
    assert "not defined" in refused({"task": "x"})
    (project / ".carlegid").mkdir()
    (project / ".carlegid" / "environment.yaml").write_text(ENVIRONMENT)
    assert "API_TOKEN is not in the secret store" in refused({"task": "x"})
    container_tasks.secret_store(services, "API_TOKEN").save(SECRET)
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    assert "bubblewrap cannot isolate" in refused({"task": "x"})
    (project / ".carlegid" / "environment.yaml").write_text("base: python:3.12-slim\n")
    monkeypatch.setattr(container, "engine_for", lambda agent=None: None)
    assert "Neither Podman nor Docker" in refused({"task": "x"})
    assert "empty task" in refused({})


# --------------------------------------------------------------------------- #
# One GPU: the model calls queue, the tool steps do not
# --------------------------------------------------------------------------- #

def test_queued_models_serialise_the_model_calls_only():
    state = {"model": 0, "model_peak": 0, "tools": 0, "tools_peak": 0}

    class Base:
        gpu = "shared"

        def chat_stream(self, model, messages, tools=None, think=None, options=None, format=None):
            async def stream():
                state["model"] += 1
                state["model_peak"] = max(state["model_peak"], state["model"])
                await asyncio.sleep(0.05)
                state["model"] -= 1
                yield {"message": {"content": "x"}, "done": True}
            return stream()

        async def chat(self, model, messages, **kwargs):
            return await self._chat()

        async def _chat(self):
            state["model"] += 1
            state["model_peak"] = max(state["model_peak"], state["model"])
            await asyncio.sleep(0.05)
            state["model"] -= 1
            return {"content": "y"}

    queued = container_tasks.QueuedModels(Base())

    async def copy_of_project():
        for _ in range(2):
            async for _chunk in queued.chat_stream("m", []):
                pass
            await queued.chat("m", [])
            state["tools"] += 1                                  # a test run in the container
            state["tools_peak"] = max(state["tools_peak"], state["tools"])
            await asyncio.sleep(0.12)
            state["tools"] -= 1

    async def scenario():
        await asyncio.gather(copy_of_project(), copy_of_project(), copy_of_project())

    asyncio.run(scenario())
    assert state["model_peak"] == 1 and state["tools_peak"] >= 2 and queued.gpu == "shared"
    import inspect

    assert "format" in inspect.signature(queued.chat_stream).parameters       # structured output still detected
