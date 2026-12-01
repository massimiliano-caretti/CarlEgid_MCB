"""
I2 architect -> editor (engine/agents/strategy/architect_editor.py; decision D1 pending, agent.architect_editor OFF):

  - the setting (off / auto / on, YAML booleans) and the editor choice (explicit, or the best installed coder model);
  - decide(): off, not coding, fast effort, Plan first, one model only -> None; on -> the pair; auto -> only with the
    turn model's measured edit-reject share at threshold (and a better editor), or both models co-resident;
  - THROUGH THE CHATRUNNER, two turns: with "on" the architect writes the description (ARCHITECT_REQUEST, no tools),
    every step after it runs on the editor model with the handoff note, the run records the decision, the fix is
    verified; with "off" (default) and an editor configured, every request of the turn is byte-identical to the
    requests of the same turn with the default settings.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from engine.agents.strategy import architect_editor as ae
from engine.llm.catalogue.model_registry import ModelInfo

ARCHITECT, EDITOR = "m-small", "qwen2.5-coder:7b"


def models_with_editor(services):
    models = {ARCHITECT: ModelInfo(name=ARCHITECT, capabilities=["tools", "completion"], context_length=8192,
                                   parameter_size="4.0B"),
              EDITOR: ModelInfo(name=EDITOR, capabilities=["tools", "completion"], context_length=8192,
                                parameter_size="7.6B")}

    async def get(name):
        return models.get(name)

    async def list_models():
        return list(models.values())

    services.models.get = get
    services.models.list_models = list_models
    return models


@pytest.mark.parametrize("value, expected", [("off", ae.OFF), (False, ae.OFF), ("", ae.OFF), ("auto", ae.AUTO),
                                             ("on", ae.ON), (True, ae.ON), ("bogus", ae.OFF)])
def test_mode(services, value, expected):
    services.settings.agent.architect_editor = value
    assert ae.mode(services.settings) == expected


def test_decide_off_on_and_guards(services):
    models = models_with_editor(services)
    architect = models[ARCHITECT]

    def decide(**kwargs):
        options = {"coding": True, **kwargs}
        return asyncio.run(ae.decide(services, architect, **options))

    assert decide() is None                                              # off by default
    services.settings.agent.architect_editor = "on"
    plan = decide()
    assert plan.architect.name == ARCHITECT and plan.editor.name == EDITOR      # auto pick: the installed coder model
    assert decide(coding=False) is None and decide(fast=True) is None and decide(plan_turn=True) is None
    services.settings.agent.editor_model = ARCHITECT                      # same model as the architect: nothing to do
    assert decide() is None
    services.settings.agent.editor_model = "not-installed"
    assert decide() is None
    services.settings.agent.editor_model = EDITOR
    services.settings.agent.planner_model = EDITOR                         # architect = planner = editor: one model
    assert decide() is None


def test_auto_needs_a_measured_reason(services):
    from engine.coding.assist.edit_format import stats_for

    models = models_with_editor(services)
    services.settings.agent.architect_editor = "auto"
    services.settings.agent.edit_format_min_samples = 4

    async def cannot(names):
        return False

    services.residency.can_coexist = cannot
    assert asyncio.run(ae.decide(services, models[ARCHITECT], coding=True)) is None
    stats = stats_for(services)
    for ok in (True, False, False, True):                                   # 50% rejected >= 35%
        stats.record(ARCHITECT, "edit_file", ok)
    plan = asyncio.run(ae.decide(services, models[ARCHITECT], coding=True))
    assert plan is not None and "rejected" in plan.reason
    for _ in range(4):
        stats.record(EDITOR, "edit_file", False)                           # the editor is measured worse: no
    assert asyncio.run(ae.decide(services, models[ARCHITECT], coding=True)) is None

    async def can(names):
        assert sorted(names) == sorted([ARCHITECT, EDITOR])
        return True

    services.residency.can_coexist = can                                    # both fit together: yes
    plan = asyncio.run(ae.decide(services, models[ARCHITECT], coding=True))
    assert plan is not None and plan.reason == "both models can stay loaded together"


def test_installed_pair_of_this_machine(services, caplog):
    """
    T29 (2026-12-01): the installed chat models are qwen3.5:9b and qwen3.5:4b, no coder name among them. auto never
    engages (no edit history, and the pair cannot stay loaded together in 8 GB) and "on" does nothing until
    agent.editor_model names the editor, with a warning once; named, both directions give the pair.
    """
    models = {name: ModelInfo(name=name, capabilities=["tools", "completion"], context_length=32768,
                              parameter_size=size) for name, size in (("qwen3.5:9b", "9.7B"), ("qwen3.5:4b", "4.7B"))}

    async def get(name):
        return models.get(name)

    async def list_models():
        return list(models.values())

    async def cannot(names):
        return False

    services.models.get, services.models.list_models = get, list_models
    services.residency.can_coexist = cannot
    nine, four = models["qwen3.5:9b"], models["qwen3.5:4b"]
    services.settings.agent.architect_editor = "auto"
    services.settings.agent.editor_model = "qwen3.5:4b"
    assert asyncio.run(ae.decide(services, nine, coding=True)) is None
    services.settings.agent.architect_editor = "on"
    services.settings.agent.editor_model = ""
    ae._warned.discard(("qwen3.5:9b", ""))                      # once per process: another test may have warned
    with caplog.at_level("WARNING", logger=ae.__name__):
        assert asyncio.run(ae.decide(services, nine, coding=True)) is None
        assert asyncio.run(ae.decide(services, nine, coding=True)) is None
    assert sum("no coder model is installed" in r.getMessage() for r in caplog.records) == 1
    for architect, editor in ((nine, four), (four, nine)):
        services.settings.agent.editor_model = editor.name
        plan = asyncio.run(ae.decide(services, architect, coding=True))
        assert (plan.architect.name, plan.editor.name) == (architect.name, editor.name)


# --------------------------------------------------------------------------- #
# Through the ChatRunner
# --------------------------------------------------------------------------- #

def play(services, tmp_path, name, setup=None):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIRST, fix_script, make_project, runner_with_small_model

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    models_with_editor(services)
    if setup:
        setup()
    used: list[tuple[str, list[dict]]] = []
    stream = fake.chat_stream

    def chat_stream(model, messages, *args, **kwargs):
        used.append((model, [dict(m) for m in messages]))
        return stream(model, messages, *args, **kwargs)

    services.ollama.chat_stream = chat_stream

    async def scenario():
        conversation = services.conversations.create_conversation(model=ARCHITECT)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST,
                                                                model=ARCHITECT, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, events

    conversation, events = asyncio.run(scenario())
    return runner, conversation, events, used, project


def test_on_architect_describes_and_the_editor_makes_the_edits(services, tmp_path):
    def setup():
        services.settings.agent.architect_editor = "on"

    runner, conversation, events, used, project = play(services, tmp_path, "on", setup)
    analysis = [i for i, (_, messages) in enumerate(used) if str(messages[-1]["content"]).startswith("[Before using")]
    assert len(analysis) == 1
    model, messages = used[analysis[0]]
    assert model == ARCHITECT and messages[-1]["content"] == ae.ARCHITECT_REQUEST
    after = [model for model, _ in used[analysis[0] + 1:]]
    assert after and set(after) == {EDITOR}, after                          # every step on the editor
    first_step = used[analysis[0] + 1][1]
    assert any("[Architect -> editor]" in str(m.get("content")) for m in first_step)
    assert "if not values" in (project / "calc.py").read_text()             # the editor's fix is in place
    run = runner.task_store.latest_run(conversation["id"])
    decisions = [e for e in runner.task_store.events(run["id"]) if e.get("type") == "architect_editor" and "editor" in e]
    assert decisions and decisions[0]["editor"] == EDITOR and decisions[0]["reason"] == "architect_editor: on"
    assert any("carries out the plan" in str(e) for e in events if e.get("type") == "status")


def normalized(used, conversation_id, project):
    text = repr([(model, messages) for model, messages in used])
    text = text.replace(conversation_id, "<chat>").replace(str(project), "<project>")
    return re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "<time>", text)


def test_off_with_an_editor_configured_sends_byte_identical_requests(services, tmp_path):
    _, default_chat, _, default_used, default_project = play(services, tmp_path, "default")

    def setup():
        services.settings.agent.architect_editor = "off"
        services.settings.agent.editor_model = EDITOR

    _, off_chat, _, off_used, off_project = play(services, tmp_path, "off", setup)
    assert {model for model, _ in off_used} == {ARCHITECT}
    assert normalized(off_used, off_chat["id"], off_project) == normalized(default_used, default_chat["id"],
                                                                           default_project)
