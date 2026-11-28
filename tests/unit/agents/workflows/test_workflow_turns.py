"""
Workflows through the real ChatRunner (T26), multi-turn:

  - "/workflow:review-all area=calc" starts the run in the background before the turn's first request (the note says
    so) and turn 1 answers at once; the run's sub-agents work only after that turn (the chat holds the GPU first),
    the chat is woken with the report in one line and the run page's path, and a third turn works normally;
  - run_workflow: 'format' answers the file format without a dialog, a start asks (requires_confirmation), an
    unknown name lists the available ones; a cloned project's workflow needs the owner's consent once (remembered);
  - the ultra effort: off = the requests of a deep turn are byte-identical to a turn without the feature; on = one
    note at the start, nothing else changes; normal effort never gets it.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.agents.runs.background_registry import KIND_AGENT
from engine.agents.workflows import discovery, ultra
from engine.agents.workflows.state import DONE, load
from tests.unit.agents.chat.test_background_wake_turns import idle
from tests.unit.agents.delegation.test_background_agents import background_chat, fake_context, fake_services, request
from tests.support.reliability_chat import drain

WORKFLOW = """
description: Review all the functions of a module
inputs: [{name: area, default: engine}]
steps:
  - {id: scan, agent: researcher, task: "List the functions of ${inputs.area}.py"}
  - {id: review, agent: researcher, task: "Review these functions: ${steps.scan.output}"}
report: "Review of ${inputs.area}: ${steps.review.output}"
"""
STARTED_ANSWER = "The review-all workflow is running in the background."
SCAN = "average, median"
REVIEW = "average() divides by zero on an empty list."
WOKEN_ANSWER = "The workflow finished: average() crashes on an empty list."
LAST_ANSWER = "Add a guard for the empty list."


def is_run(item) -> bool:
    return "web_search" in item["tools"] and "delegate_task" not in item["tools"]


def text_of(item) -> str:
    return "\n".join(str(m.get("content") or "") for m in item["messages"])


def write_workflow(folder: Path, name: str = "review-all", text: str = WORKFLOW) -> Path:
    path = folder / ".carlegid" / "workflows" / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# /workflow:<name> through the ChatRunner
# --------------------------------------------------------------------------- #

def test_a_slash_workflow_runs_in_the_background_and_wakes_the_chat(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = background_chat(services, tmp_path, monkeypatch)
    write_workflow(tmp_path / "home")                         # the owner's folder (HOME set by the setup)
    cid = chat["id"]

    async def scenario():
        fake.scripts = [{"message": {"content": STARTED_ANSWER}, "done": True},
                        {"message": {"content": SCAN}, "done": True},           # step scan, after turn 1
                        {"message": {"content": REVIEW}, "done": True},         # step review
                        {"message": {"content": WOKEN_ANSWER}, "done": True}]   # turn 2, by itself
        first = await drain(runner.stream_turn(request(chat, "/workflow:review-all area=calc")))
        await idle(services, runner, chat)
        fake.scripts = [{"message": {"content": LAST_ANSWER}, "done": True}]
        third = await drain(runner.stream_turn(request(chat, "What should I change first?")))
        return first, third

    first, third = asyncio.run(scenario())
    assert first[-1]["type"] == "done" and not [e for e in first if e["type"] == "error"]
    main = [item for item in seen if not is_run(item)]
    assert "Started workflow review-all as run workflow-1 in the background (2 steps)" in text_of(main[0])
    # the run's sub-agents worked only after turn 1 had answered, in order, with the references filled
    runs = [item for item in seen if is_run(item)]
    assert len(runs) == 2 and seen.index(runs[0]) > seen.index(main[0])
    assert "List the functions of calc.py" in text_of(runs[0]) and f"Review these functions: {SCAN}" in text_of(runs[1])
    task = services.background_tasks.tasks(cid)[0]
    assert task.kind == KIND_AGENT and task.label == "workflow review-all" and task.command == "workflow-1"
    assert task.status == "exited" and task.noticed and task.output_path.endswith("workflow-1.md")
    state = load(services, cid, "workflow-1")
    assert state.status == DONE and state.report == f"Review of calc: {REVIEW}" and state.cost()["runs"] == 2
    assert "## review: done" in Path(task.output_path).read_text(encoding="utf-8")
    # turn 2 started by itself on the one-line note with the report and the run page's path
    woken = next(item for item in seen[seen.index(runs[1]) + 1:] if not is_run(item))
    note = text_of(woken)
    assert "[Background agent finished] 'workflow review-all' (run workflow-1): finished; Review of calc:" in note
    assert f"full report: {task.output_path}" in note
    messages = services.conversations.list_messages(cid)
    users = [m for m in messages if m["role"] == "user"]
    assert len(users) == 3 and [a.get("kind") for a in users[1]["attachments"]] == ["background_task"]
    answers = [m["content"] for m in messages if m["role"] == "assistant"]
    assert answers[-3:] == [STARTED_ANSWER, WOKEN_ANSWER, LAST_ANSWER]
    assert third[-1]["type"] == "done" and not [e for e in third if e["type"] == "error"]


def test_a_slash_workflow_that_cannot_start_says_why(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = background_chat(services, tmp_path, monkeypatch)
    write_workflow(tmp_path / "home", text=WORKFLOW.replace("default: engine", "description: required"))

    async def scenario():
        fake.scripts = [{"message": {"content": "It needs the area."}, "done": True}]
        return await drain(runner.stream_turn(request(chat, "/workflow:review-all")))

    events = asyncio.run(scenario())
    assert events[-1]["type"] == "done" and not services.background_tasks.tasks(chat["id"])
    assert "The workflow could not start: workflow review-all: input area is required" in text_of(seen[0])


# --------------------------------------------------------------------------- #
# The tool and the consent
# --------------------------------------------------------------------------- #

def test_run_workflow_tool_format_dialog_and_unknown_names(services, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    tool = services.tools.get("run_workflow")
    assert services.permissions.policy_for("run_workflow") == "auto"
    assert not tool.requires_confirmation({"name": "format"}, None) and tool.requires_confirmation({"name": "x"}, None)
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    context = ToolContext(conversation_id="chat-t", model_name="m", services=services, emit=emit)
    result = asyncio.run(tool.run({"name": "format"}, context))
    assert result.ok and "pipeline:" in result.output and ".carlegid/workflows/<name>.yaml" in result.output
    result = asyncio.run(tool.run({"name": "nothing"}, context))
    assert not result.ok and "no workflow nothing (available: none" in result.output
    services.settings.agent.workflows = False
    assert "workflows are off" in asyncio.run(tool.run({"name": "nothing"}, context)).output


def test_a_cloned_projects_workflow_needs_the_owners_consent_once(tmp_path, monkeypatch):
    project = tmp_path / "clone"
    workflow = discovery.parse_workflow(WORKFLOW, "review-all", path=str(write_workflow(project)),
                                        source=discovery.SOURCE_PROJECT)
    monkeypatch.setattr("engine.coding.workspace.project_trust.foreign_reason", lambda root: "cloned repository")
    services = fake_services(tmp_path)
    services.settings.paths.data_dir = tmp_path / "data"
    asked: list[str] = []

    async def ask(conversation_id, tool, arguments, summary, emit, **options):
        asked.append(summary)
        options["report"]["answered"] = True
        return True

    services.permissions.request = ask
    context = fake_context(services)
    context.project_root = project
    assert not discovery.trusted(workflow, project, services.settings)
    assert asyncio.run(discovery.ensure_trusted(context, workflow)) is True
    assert asyncio.run(discovery.ensure_trusted(context, workflow)) is True and len(asked) == 1   # remembered
    assert "looks cloned or downloaded" in asked[0] and discovery.trusted(workflow, project, services.settings)
    other = tmp_path / "other"
    context.project_root, context.interactive = other, False          # a background resume: nobody to ask
    assert asyncio.run(discovery.ensure_trusted(context, workflow)) is False and len(asked) == 1
    own = discovery.parse_workflow(WORKFLOW, "mine", source=discovery.SOURCE_USER)
    assert asyncio.run(discovery.ensure_trusted(context, own)) is True                   # the owner's folder


# --------------------------------------------------------------------------- #
# The ultra effort
# --------------------------------------------------------------------------- #

def deep_turn(services, tmp_path, monkeypatch, ultra_on: bool | None, effort: str = "deep"):
    runner, fake, seen, chat = background_chat(services, tmp_path, monkeypatch)
    if ultra_on is not None:
        services.settings.agent.ultra_effort = ultra_on
    from engine.agents.chat.runner import ChatTurnRequest

    async def scenario():
        fake.scripts = [{"message": {"content": "Planned."}, "done": True}]
        return await drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=chat["id"], message="Compare the three storage engines in depth", model="m-small",
            language="en", verification="off", effort=effort)))

    asyncio.run(scenario())
    import json

    def same(text: str) -> str:                               # the chat's own folders and id are not the feature's
        return text.replace(str(tmp_path), "<tmp>").replace(chat["id"], "<chat>")
    return [{"schemas": item["schemas"], "messages": json.loads(same(json.dumps(item["messages"])))}
            for item in seen if not is_run(item)]


def test_ultra_off_is_byte_identical_and_on_adds_one_note(services, tmp_path, monkeypatch):
    assert services.settings.agent.ultra_effort is False                    # off by default
    baseline = deep_turn(services, tmp_path / "a", monkeypatch, None)
    off = deep_turn(services, tmp_path / "b", monkeypatch, False)

    def comparable(items):
        return [(item["schemas"], item["messages"]) for item in items]

    assert comparable(off) == comparable(baseline) and "[Ultra effort]" not in text_of(off[0])
    on = deep_turn(services, tmp_path / "c", monkeypatch, True)
    assert "[Ultra effort]" in text_of(on[0]) and on[0]["schemas"] == off[0]["schemas"]
    normal = deep_turn(services, tmp_path / "d", monkeypatch, True, effort="normal")
    assert "[Ultra effort]" not in text_of(normal[0])


def test_ultra_applies_only_to_the_owners_main_deep_turns(tmp_path):
    services = fake_services(tmp_path)
    services.settings.agent.ultra_effort = True
    context = fake_context(services)
    context.computer_access = True
    tools = ["delegate_task", "read_file"]
    assert ultra.note_for(services.settings, context, "heavy", tools).startswith("[Ultra effort]")
    assert "at most 4" in ultra.note_for(services.settings, context, "deep", tools)
    assert not ultra.note_for(services.settings, context, "deep", ["read_file"])
    assert not ultra.note_for(services.settings, context, "deep", tools, plan_turn=True)
    context.delegation_depth = 1
    assert not ultra.note_for(services.settings, context, "deep", tools)
