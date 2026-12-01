"""
Background sub-agents (T21: delegate_task background=true, engine/agents/delegation/background.py).

  - through the real ChatRunner (multi-turn): turn 1 starts a researcher in the background and finishes its answer at
    once; the run waits for the chat's turn to end (one GPU), works, finishes; turn 2 starts by itself on the
    one-line note with the report's path; turn 3 continues that run with continue=<id> (T22: restored from disk, its
    request extends the run's last one byte for byte); a run that finishes while a turn is running is told by a step
    note instead;
  - residency: a run waits while a chat turn holds its model (fake residency), runs beside it with a second slot,
    waits for a turn on another model unless its model fits beside;
  - at most agent.background_agents_max runs at once (the others queue); stop through the registry cancels the run
    and reports nothing; the plan mode allows only the explorer; a sub-agent cannot start one.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.chat import background_wake as bw
from engine.agents.delegation import background
from engine.agents.delegation.outcome import FINISHED, SpecialistOutcome
from engine.agents.runs.background_registry import KIND_AGENT, BackgroundTaskRegistry
from tests.unit.agents.chat.test_agents_turns import setup
from tests.unit.agents.chat.test_background_wake_turns import idle
from tests.unit.agents.chat.test_workflow_examples import MODEL, call
from tests.unit.domains.framework.test_framework_domain_agents import _with_delegation
from tests.support.reliability_chat import drain

TASK = "Find the boiling point of water at sea level"
REPORT = "Water boils at 100 degrees Celsius at sea level (101.325 kPa)."
STARTED_ANSWER = "A researcher is looking it up in the background."
WOKEN_ANSWER = "The researcher found it: 100 degrees Celsius."
FOLLOW_UP = "And at 2000 m of altitude?"
REPORT_2000 = "At 2000 m water boils at about 93 degrees Celsius."


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def background_chat(services, tmp_path, monkeypatch):
    monkeypatch.setattr(bw, "DEBOUNCE_S", 0.05)
    monkeypatch.setattr(background, "POLL_S", 0.01)
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    services.permissions.set_policy("delegate_task", "auto")
    services.settings.agent.delegation_retry = "off"
    services.settings.agent.background_wake = True
    services.settings.agent.think_tool = "off"
    services.settings.agent.delegation_resume = True                 # T22: turn 3 continues the run
    chat = services.conversations.create_conversation(model=MODEL)
    return runner, fake, seen, chat


def request(chat, message):
    from engine.agents.chat.runner import ChatTurnRequest

    return ChatTurnRequest(conversation_id=chat["id"], message=message, model=MODEL, language="en",
                           verification="off")


def is_run(item) -> bool:
    """A request of the researcher's run (its own tools), not of the chat's main loop."""
    return "web_search" in item["tools"] and "delegate_task" not in item["tools"]


def text_of(item) -> str:
    return "\n".join(str(m.get("content") or "") for m in item["messages"])


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_a_background_agent_wakes_the_chat_with_its_report(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = background_chat(services, tmp_path, monkeypatch)
    cid = chat["id"]

    async def scenario():
        fake.scripts = [call("delegate_task", agent="researcher", task=TASK, background=True),
                        {"message": {"content": STARTED_ANSWER}, "done": True},
                        {"message": {"content": REPORT}, "done": True},           # the run, after turn 1
                        {"message": {"content": WOKEN_ANSWER}, "done": True}]     # turn 2, by itself
        first = await drain(runner.stream_turn(request(chat, "How hot must water be to boil? Look it up")))
        await idle(services, runner, chat)
        before_third = len(seen)
        fake.scripts = [call("delegate_task", agent="researcher", task=FOLLOW_UP, **{"continue": "researcher-1"}),
                        {"message": {"content": REPORT_2000}, "done": True},           # the same run, continued
                        {"message": {"content": "About 93 degrees Celsius at 2000 m."}, "done": True}]
        third = await drain(runner.stream_turn(request(chat, "Ask it about 2000 m of altitude")))
        return first, third, before_third

    first, third, before_third = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and not [e for e in first if e["type"] == "error"]
    messages = services.conversations.list_messages(cid)
    result = next(m for m in messages if m["role"] == "tool" and m.get("tool_name") == "delegate_task")
    assert result["content"].startswith("Started researcher-1 (researcher) in the background")
    # the run worked only after turn 1 had answered (the chat's turn holds the model first)
    order = [("run" if is_run(item) else "main", text_of(item)) for item in seen]
    run_at = next(index for index, (kind, _) in enumerate(order) if kind == "run")
    answered_at = next(index for index, (kind, text) in enumerate(order)
                       if kind == "main" and "Started researcher-1" in text)
    assert run_at > answered_at
    task = services.background_tasks.tasks(cid)[0]
    assert task.kind == KIND_AGENT and task.status == "exited" and task.noticed
    assert task.label == f"researcher: {TASK}" and task.command == "researcher-1"
    assert REPORT in open(task.output_path, encoding="utf-8").read() and task.output_path.endswith("researcher-1.md")
    # turn 2 started by itself on one note: the report in one line and its path
    woken = [item for item in seen[run_at + 1:] if not is_run(item)]
    note = next(m["content"] for m in woken[0]["messages"] if "[Background agent finished]" in str(m.get("content")))
    note = note[note.index("[Background agent finished]"):]
    assert note.startswith(f"[Background agent finished] 'researcher: {TASK}' (run researcher-1): finished; ")
    assert REPORT in note and f"full report: {task.output_path}" in note
    users = [m for m in messages if m["role"] == "user"]
    assert len(users) == 3 and [a.get("kind") for a in users[1]["attachments"]] == ["background_task"]
    assert users[1]["attachments"][0]["tasks"][0]["kind"] == KIND_AGENT
    assert WOKEN_ANSWER in [m["content"] for m in messages if m["role"] == "assistant"]
    # turn 3: continue=researcher-1 restores the finished run from disk; its request extends the run's last one
    assert third[-1]["type"] == "done" and not [e for e in third if e["type"] == "error"]
    runs = [item for item in seen if is_run(item)]
    last, continued = runs[0], next(item for item in seen[before_third:] if is_run(item))
    assert continued["messages"][:len(last["messages"])] == last["messages"]
    assert continued["schemas"] == last["schemas"]
    assert continued["messages"][len(last["messages"])] == {"role": "assistant", "content": REPORT}
    assert continued["messages"][-1] == {"role": "user", "content": f"[Follow-up from the main agent] {FOLLOW_UP}"}
    results = [m for m in services.conversations.list_messages(cid)
               if m["role"] == "tool" and m.get("tool_name") == "delegate_task"]
    assert "run researcher-1" in results[-1]["content"] and REPORT_2000 in results[-1]["content"]


def test_a_run_that_finishes_during_a_turn_is_a_step_note(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = background_chat(services, tmp_path, monkeypatch)
    registry = services.background_tasks

    async def free(residency, model_name):                    # a second slot: the run works beside the turn
        return True

    monkeypatch.setattr(background, "model_free", free)

    async def scenario():
        done = asyncio.Event()

        async def work(_context):
            await done.wait()
            return SpecialistOutcome("researcher", REPORT, status=FINISHED)

        from engine.tools.orchestration import delegation

        async def started_by_hand(arguments, context):        # the run's work is a stand-in here
            done.set()
            return await delegation.start_background("researcher", TASK, context, work)

        tool = services.tools.get("delegate_task")
        monkeypatch.setattr(tool, "run", started_by_hand)
        fake.scripts = [call("delegate_task", agent="researcher", task=TASK, background=True),
                        call("read_file", path="calc.py"),
                        {"message": {"content": "Read; the researcher answered meanwhile."}, "done": True}]
        events = await drain(runner.stream_turn(request(chat, "Look it up while you read calc.py")))
        await idle(services, runner, chat)
        return events

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done"
    notes = [str(m.get("content")) for m in seen[-1]["messages"]
             if "[Background agent finished]" in str(m.get("content"))]
    assert len(notes) == 1 and REPORT in notes[0]
    assert registry.tasks(chat["id"])[0].noticed
    assert len([m for m in services.conversations.list_messages(chat["id"]) if m["role"] == "user"]) == 1  # no wake


# --------------------------------------------------------------------------- #
# Residency: the chat's turn comes first
# --------------------------------------------------------------------------- #

class FakeResidency:
    enabled = True

    def __init__(self, chat_model=None, second_slot=False, fits=False):
        self.chat_model, self.second_slot, self.fits = chat_model, second_slot, fits

    @property
    def turn_active(self):
        return self.chat_model is not None

    def chat_turn_running(self, model_name):
        return model_name == self.chat_model

    def second_slot_available(self):
        return self.second_slot

    async def is_resident(self, model_name):
        return False

    async def fits_alongside(self, model_name):
        return self.fits


def test_model_free_follows_the_chat_turn():
    async def check():
        return [await background.model_free(None, MODEL),
                await background.model_free(FakeResidency(), MODEL),
                await background.model_free(FakeResidency(chat_model=MODEL), MODEL),
                await background.model_free(FakeResidency(chat_model=MODEL, second_slot=True), MODEL),
                await background.model_free(FakeResidency(chat_model="other"), MODEL),
                await background.model_free(FakeResidency(chat_model="other", fits=True), MODEL)]

    assert asyncio.run(check()) == [True, True, False, True, False, True]


def fake_services(tmp_path, residency=None, limit=2):
    agent = SimpleNamespace(background_agents_max=limit, delegation_resume=False)
    settings = SimpleNamespace(agent=agent, paths=SimpleNamespace(workspace_dir=tmp_path))
    return SimpleNamespace(settings=settings, residency=residency, background_tasks=BackgroundTaskRegistry(),
                           permissions=SimpleNamespace(refuse_unanswerable=lambda request_id: True))


def fake_context(services, plan_mode=False, depth=0):
    async def emit(event):
        pass
    return SimpleNamespace(conversation_id="chat-1", model_name=MODEL, services=services, emit=emit, user_id=None,
                           restricted=False, plan_mode=plan_mode, delegation_depth=depth, delegation=None,
                           user_updates=None, interactive=True)


def test_a_run_waits_while_a_chat_turn_holds_its_model(tmp_path, monkeypatch, caplog):
    caplog.set_level("INFO", logger=background.__name__)
    monkeypatch.setattr(background, "POLL_S", 0.01)
    residency = FakeResidency(chat_model=MODEL)
    services = fake_services(tmp_path, residency)
    steps: list[str] = []

    async def work(context):
        steps.append("first step")
        residency.chat_model = MODEL                        # a chat turn comes in while the first step runs
        await context.step_gate(MODEL)                      # between two steps
        steps.append("second step")
        return SpecialistOutcome("researcher", REPORT, status=FINISHED)

    async def scenario():
        agents = background.BackgroundAgents(services)
        run_id, task = await agents.start("researcher", TASK, fake_context(services), work)
        await asyncio.sleep(0.1)
        waiting = list(steps)                               # the chat's turn holds the model: not started
        residency.chat_model = None
        await asyncio.sleep(0.1)
        paused = list(steps)                                # the new turn: paused before its second step
        residency.chat_model = None
        await asyncio.sleep(0.1)
        return run_id, task, waiting, paused

    run_id, task, waiting, paused = asyncio.run(scenario())
    assert run_id.startswith("researcher-") and waiting == [] and paused == ["first step"]
    assert steps == ["first step", "second step"]
    assert task.status == "exited" and task.summary == REPORT
    logged = [record.getMessage() for record in caplog.records]   # P3-20: the waits name the second slot's state
    assert any(f"Background run {run_id} starts on" in line and "second Ollama slot: False" in line for line in logged)
    assert any("waited" in line and "between two steps" in line and "second Ollama slot: False" in line
               for line in logged)


def test_queue_limit_stop_and_refusals(tmp_path, monkeypatch):
    monkeypatch.setattr(background, "POLL_S", 0.01)
    services = fake_services(tmp_path, limit=1)
    told = []
    services.background_tasks.subscribe(told.append)
    working: list[str] = []
    release = {}

    def work_named(name):
        async def work(context):
            working.append(name)
            event = release.setdefault(name, asyncio.Event())
            await event.wait()
            return SpecialistOutcome("researcher", f"report {name}", status=FINISHED)
        return work

    async def scenario():
        agents = background.BackgroundAgents(services)
        context = fake_context(services)
        _, first = await agents.start("researcher", "one", context, work_named("one"))
        _, second = await agents.start("researcher", "two", context, work_named("two"))
        await asyncio.sleep(0.05)
        queued = list(working)                              # agent.background_agents_max = 1: the second waits
        stopped = await services.background_tasks.stop("chat-1", first.id)
        await asyncio.sleep(0.05)
        release.setdefault("two", asyncio.Event()).set()
        await asyncio.sleep(0.05)
        return agents, first, second, queued, stopped

    agents, first, second, queued, stopped = asyncio.run(scenario())
    assert queued == ["one"] and stopped and first.status == "stopped"
    assert working == ["one", "two"] and second.status == "exited"
    assert told == [second]                                 # a stopped run is never reported
    assert agents.refusal("researcher", fake_context(services, plan_mode=True))
    assert agents.refusal("explorer", fake_context(services, plan_mode=True)) == ""
    assert agents.refusal("researcher", fake_context(services, depth=1))


def test_a_permission_in_the_background_is_refused_at_once(tmp_path):
    services = fake_services(tmp_path)
    refused_ids = []
    services.permissions = SimpleNamespace(refuse_unanswerable=refused_ids.append)
    refused: list[str] = []
    emit = background.quiet_emit(services, refused)
    event = SimpleNamespace(type="permission_request", data={"tool": "write_file", "request_id": "r1"})
    asyncio.run(emit(event))
    asyncio.run(emit(SimpleNamespace(type="status", data={"text": "working"})))
    assert refused == ["write_file"] and refused_ids == ["r1"]


@pytest.mark.parametrize("status,code", [("finished", 0), ("error", 1)])
def test_the_report_file_and_the_summary(tmp_path, status, code):
    services = fake_services(tmp_path)
    agents = background.BackgroundAgents(services)
    task = services.background_tasks.register("chat-1", KIND_AGENT, "researcher: x", command="researcher-1")
    report = tmp_path / "runs" / "researcher-1.md"
    outcome = SpecialistOutcome("researcher", "line one\nline two " + "x" * 400, status=status, run_id="researcher-1")
    assert agents._finished(task, outcome, report, ["write_file"]) == code
    text = report.read_text(encoding="utf-8")
    assert "[Delegation outcome]" in text and "Permissions refused" in text and "write_file" in text
    assert task.summary.startswith("line one line two") and "(permissions refused: write_file)" in task.summary
    assert len(task.summary) < background.SUMMARY_CHARS + 40
