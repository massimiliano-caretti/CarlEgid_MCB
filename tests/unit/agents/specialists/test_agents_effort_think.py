"""
Effort / thinking per agent definition:

  - agent files: optional `effort` (fast | normal | deep | heavy) and `think` (true | false); invalid values are
    reported in `ignored`, absent keys leave the definition as before; the export writes them back;
  - sub-agents: agent.specialists.<name>.effort / .think (settings) win over a custom agent file's keys; absent ->
    think off and the ToolContext's default effort, exactly as before (built-in specialists and the explorer);
  - chat turns through the real ChatRunner: the agent's effort replaces only "auto" (an explicit effort wins),
    think: true turns the turn's think flag on; an agent without the keys leaves effort and think unchanged.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.custom import definition as d
from engine.agents.custom import turn as custom_turn
from engine.agents.specialists.specialist_runner import specialist_tuning

FILE = """---
name: thinker
description: thinks hard
effort: deep
think: true
---
Think before answering.
"""


def test_agent_file_effort_and_think_are_parsed_and_exported():
    parsed = d.parse_agent_file(FILE)
    assert (parsed.effort, parsed.think, parsed.ignored) == ("deep", True, ())
    again = d.parse_agent_file(d.render_agent_file(parsed))
    assert (again.effort, again.think) == ("deep", True)
    assert parsed.to_dict()["effort"] == "deep" and parsed.to_dict()["think"] is True


def test_absent_and_invalid_values():
    plain = d.parse_agent_file("---\nname: plain\n---\nbody")
    assert (plain.effort, plain.think, plain.ignored) == ("", None, ())
    assert "effort" not in d.render_agent_file(plain) and "think" not in d.render_agent_file(plain)
    bad = d.parse_agent_file("---\nname: bad\neffort: maximum\nthink: maybe\n---\nbody")
    assert (bad.effort, bad.think) == ("", None)
    assert any("effort 'maximum'" in item for item in bad.ignored)
    assert any("think 'maybe'" in item for item in bad.ignored)
    off = d.parse_agent_file("---\nname: quiet\nthink: false\neffort: FAST\n---\nbody")
    assert (off.effort, off.think) == ("fast", False)


def settings_with(specialists):
    return SimpleNamespace(agent=SimpleNamespace(specialists=specialists))


def test_specialist_tuning_precedence():
    assert specialist_tuning("coder", settings_with({"coder": {"model": "x"}})) == ("", None)
    assert specialist_tuning("coder", settings_with({})) == ("", None)
    assert specialist_tuning("coder", settings_with({"coder": {"effort": "deep", "think": True}})) == ("deep", True)
    assert specialist_tuning("coder", settings_with({"coder": {"effort": "nonsense", "think": "x"}})) == ("", None)
    custom = d.parse_agent_file(FILE)
    assert specialist_tuning("thinker", settings_with({}), custom) == ("deep", True)
    owner = settings_with({"thinker": {"effort": "fast", "think": False}})
    assert specialist_tuning("thinker", owner, custom) == ("fast", False)       # the owner's settings win


def test_apply_effort_on_the_turn_request():
    request = SimpleNamespace(effort="auto", think=False)
    custom_turn.apply_effort(request, None)
    assert (request.effort, request.think) == ("auto", False)
    custom_turn.apply_effort(request, d.parse_agent_file("---\nname: plain\n---\nbody"))
    assert (request.effort, request.think) == ("auto", False)
    custom_turn.apply_effort(request, d.parse_agent_file(FILE))
    assert (request.effort, request.think) == ("deep", True)
    explicit = SimpleNamespace(effort="normal", think=False)
    custom_turn.apply_effort(explicit, d.parse_agent_file(FILE))
    assert explicit.effort == "normal" and explicit.think is True
    no_think = SimpleNamespace(effort="auto", think=True)
    custom_turn.apply_effort(no_think, d.parse_agent_file("---\nname: n\nthink: false\n---\nb"))
    assert no_think.think is True                                                # false never overrides the user


# --------------------------------------------------------------------------- #
# Sub-agents: what the loop receives
# --------------------------------------------------------------------------- #

class CapturingLoop:
    runs: list = []

    def __init__(self, services, config, transcript, context, build_prompt, on_safe_point=None):
        self.config, self.context = config, context
        self.produced_files = []
        self.closed_by_system = False
        self.steps = 1

    async def run(self):
        CapturingLoop.runs.append((self.config.think, getattr(self.context, "effort", None), self.config.agent_label))
        return "done"


@pytest.fixture()
def capturing(services, tmp_path, monkeypatch):
    from engine.agents.specialists import specialist_runner
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner_with_small_model(services, project)
    monkeypatch.setattr(specialist_runner, "AgentLoop", CapturingLoop)
    CapturingLoop.runs = []

    async def emit(event):
        return None

    from engine.tools.framework.base import ToolContext
    context = ToolContext(conversation_id="c1", model_name=MODEL, services=services, emit=emit, project_root=project)
    return services, context


def test_specialists_unchanged_without_keys_then_tuned(capturing):
    from engine.agents.specialists.specialist_runner import run_explorer, run_specialist

    services, context = capturing
    services.settings.agent.specialists = {"researcher": {"model": ""}}
    asyncio.run(run_specialist("researcher", "look", context))
    asyncio.run(run_explorer("where?", context))
    assert CapturingLoop.runs == [(False, "normal", "researcher"), (False, "normal", "explorer")]
    services.settings.agent.specialists = {"researcher": {"model": "", "think": True, "effort": "deep"},
                                           "explorer": {"effort": "fast"}}
    CapturingLoop.runs = []
    asyncio.run(run_specialist("researcher", "look", context))
    asyncio.run(run_explorer("where?", context))
    assert CapturingLoop.runs == [(True, "deep", "researcher"), (False, "fast", "explorer")]


# --------------------------------------------------------------------------- #
# Chat turns through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_with_agent_effort_and_think(services, tmp_path, monkeypatch):
    from engine.agents.chat import turn_phases
    from tests.unit.agents.chat.test_agents_turns import new_chat, setup, turn

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    (project / ".claude" / "agents" / "thinker.md").write_text(FILE, encoding="utf-8")
    configs = []
    original = turn_phases.loop_run.AgentConfig

    def spy(*args, **kwargs):
        configs.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(turn_phases.loop_run, "AgentConfig", spy)
    conversation = new_chat(services, project)

    def efforts():
        return [e.get("effort") for run in runner.task_store.runs(conversation["id"])
                for e in runner.task_store.events(run["id"]) if e.get("type") == "effort"]

    turn(services, runner, fake, conversation, "@reviewer what does average do?", effort="normal")
    assert configs[-1]["think"] is False                                        # an agent without the keys
    turn(services, runner, fake, conversation, "@thinker what does average do?", effort="auto")
    assert configs[-1]["think"] is True
    turn(services, runner, fake, conversation, "@thinker what does average do?", effort="fast")
    assert sorted(efforts()) == sorted(["normal", "deep", "fast"])               # explicit "fast" wins over deep
