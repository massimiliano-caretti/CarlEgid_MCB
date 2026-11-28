"""
Coding strategy switches per model / family (agent.strategy_overrides, engine/agents/strategy/strategy_overrides.py):

  - resolution: family < name without tag < exact name, general switches before the `tasks` ones of each entry,
    unknown switches and wrong values ignored, empty table = nothing;
  - the turn's scope: agent_of() returns the overridden view only inside the turn and only for its settings;
  - every reader of the switches honours the override;
  - MULTI-TURN through the real ChatRunner: an override for bug tasks of the model turns the family sampling on in
    the bug turn only; a table for another model sends exactly the same requests as no table at all.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

from engine.agents.strategy import strategy_overrides as S


def settings_with(table, **agent):
    return SimpleNamespace(agent=SimpleNamespace(strategy_overrides=table, **agent))


def model(name, family=""):
    return SimpleNamespace(name=name, prompt_family=family)


# --------------------------------------------------------------------------- #
# Resolution
# --------------------------------------------------------------------------- #

def test_keys_from_least_to_most_specific():
    assert S.model_keys(model("library/qwen3-coder:30b", "qwen")) == ["qwen", "qwen3-coder", "library/qwen3-coder:30b"]
    assert S.model_keys(model("m-small", "generic")) == ["generic", "m-small"]


def test_most_specific_value_wins_and_tasks_apply_to_their_kind():
    table = {
        "qwen": {"family_sampling": "on", "fresh_restart": True},
        "qwen3-coder": {"fresh_restart": False, "tasks": {"bug": {"fix_rounds_adaptive": True}}},
        "qwen3-coder:30b": {"probe_nudge": "ON", "tasks": {"change": {"code_mode": True}}},
    }
    settings = settings_with(table)
    bug = S.resolve(settings, model("qwen3-coder:30b", "qwen"), "bug")
    assert {k: v for k, (v, _) in bug.items()} == {"family_sampling": "on", "fresh_restart": False,
                                                    "fix_rounds_adaptive": True, "probe_nudge": "on"}
    assert bug["fix_rounds_adaptive"][1] == "qwen3-coder.tasks.bug"
    change = S.resolve(settings, model("qwen3-coder:30b", "qwen"), "change")
    assert "fix_rounds_adaptive" not in change and change["code_mode"] == (True, "qwen3-coder:30b.tasks.change")
    # another model of the family: the family entry only
    assert {k: v for k, (v, _) in S.resolve(settings, model("qwen3:8b", "qwen"), "bug").items()} == \
        {"family_sampling": "on", "fresh_restart": True}


def test_invalid_entries_are_ignored(caplog):
    table = {"m": {"fresh_restart": "yes", "nonsense": True, "harness": True, "architect_editor": "maybe",
                   "family_sampling": False, "harness_x": 1, "tasks": "bad"}}
    applied = S.resolve(settings_with(table), model("m"), "bug")
    assert applied == {"family_sampling": (False, "m")}           # YAML off -> False is accepted for a mode switch
    assert "unknown switch" in caplog.text


def test_empty_or_missing_table_is_nothing():
    assert S.resolve(settings_with({}), model("m"), "bug") == {}
    assert S.resolve(SimpleNamespace(agent=SimpleNamespace()), model("m"), "bug") == {}
    assert S.resolve(None, model("m"), "bug") == {}


def test_task_kind():
    assert S.task_kind("Fix the bug in calc.py: average() crashes") == S.BUG
    assert S.task_kind("Add a function median(values) to calc.py") == S.CHANGE


# --------------------------------------------------------------------------- #
# Scope of a turn and the readers
# --------------------------------------------------------------------------- #

def readers(settings):
    from engine.agents.strategy import architect_editor
    from engine.agents.loop import fresh_restart
    from engine.agents.review import levels
    from engine.coding.analysis import failing_test_prefetch
    from engine.coding.strategies import probe_scripts
    from engine.llm.catalogue import model_families

    return {"fresh_restart": fresh_restart.enabled(settings), "fix_rounds_adaptive": levels.adaptive_enabled(settings),
            "probe_nudge": probe_scripts.enabled(settings), "prefetch": failing_test_prefetch.enabled(settings),
            "architect_editor": architect_editor.mode(settings),
            "family_sampling": model_families.sampling_enabled(settings),
            "family_sampling_agent": model_families.sampling_enabled(settings.agent)}


DEFAULTS = dict(family_sampling="off", fresh_restart=False, fix_rounds_adaptive=False, architect_editor="off",
                failing_test_prefetch="auto", probe_nudge="auto", code_mode=False, helper_tools=False, harness="full")


def test_readers_follow_the_override_only_inside_the_turn():
    table = {"m": {"family_sampling": "on", "fresh_restart": True, "fix_rounds_adaptive": True,
                   "architect_editor": "on", "failing_test_prefetch": "on", "probe_nudge": "on"}}
    settings = settings_with(table, **DEFAULTS)
    other = settings_with(table, **DEFAULTS)
    services = SimpleNamespace(settings=settings)
    before = readers(settings)
    assert not any(v for k, v in before.items() if k != "architect_editor") and before["architect_editor"] == "off"

    async def scenario():
        state = await S.begin_turn(services, model("m"), True, "Fix the bug in x.py", None)
        inside, unrelated = readers(settings), readers(other)
        S.end_turn(state)
        return state, inside, unrelated, readers(settings)

    state, inside, unrelated, after = asyncio.run(scenario())
    assert inside == {"fresh_restart": True, "fix_rounds_adaptive": True, "probe_nudge": True, "prefetch": True,
                      "architect_editor": "on", "family_sampling": True, "family_sampling_agent": True}
    assert unrelated == before == after                          # another settings object, and after the turn
    assert settings.agent.fresh_restart is False                 # the shared settings are never changed
    assert state.kind == "bug" and state.profile == "full"


def test_no_override_and_non_coding_turns_set_no_scope():
    settings = settings_with({"m": {"fresh_restart": True}}, **DEFAULTS)
    services = SimpleNamespace(settings=settings)

    async def scenario():
        chat = await S.begin_turn(services, model("m"), False, "hello", None)
        chat_view = S.agent_of(settings)
        other = await S.begin_turn(services, model("x"), True, "Fix the bug", None)
        other_view = S.agent_of(settings)
        return chat, chat_view, other, other_view

    chat, chat_view, other, other_view = asyncio.run(scenario())
    assert chat.applied == {} and chat.token is None and chat_view is settings.agent
    assert other.applied == {} and other.token is None and other_view is settings.agent
    assert S.current() is None


def test_turn_tools_offer_code_mode_from_the_override():
    from engine.agents.loop.turn_tools import CODE_MODE_TOOL, offer_turn_tools

    settings = settings_with({"m": {"code_mode": True}}, **DEFAULTS)
    services = SimpleNamespace(settings=settings)

    def loop():
        return SimpleNamespace(_services=services, _tools={}, successful_scripts=[],
                               _ctx=SimpleNamespace(plan_mode=False, computer_access=True, restricted=False),
                               _config=SimpleNamespace(coding=True, model=SimpleNamespace(has_tools=True)))

    plain = loop()
    offer_turn_tools(plain)

    async def scenario():
        state = await S.begin_turn(services, model("m"), True, "Fix the bug", None)
        overridden = loop()
        offer_turn_tools(overridden)
        S.end_turn(state)
        return overridden

    assert CODE_MODE_TOOL not in plain._tools
    assert CODE_MODE_TOOL in asyncio.run(scenario())._tools


def test_harness_override_and_request_order():
    settings = settings_with({"m": {"harness": "lean"}}, **DEFAULTS)
    services = SimpleNamespace(settings=settings)

    async def scenario():
        results = []
        for requested in (None, "full"):
            state = await S.begin_turn(services, model("m"), True, "Fix the bug", requested)
            results.append((state.profile, state.cap_verification))
            S.end_turn(state)
        return results

    assert asyncio.run(scenario()) == [("lean", True), ("full", False)]     # override > setting, request > override


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner
# --------------------------------------------------------------------------- #

CHANGE_REQUEST = "Add a function median(values) to calc.py that returns the median of the list"
SAMPLING_SENT = ("temperature", "top_p", "top_k", "min_p", "repeat_penalty")


def run_turns(services, tmp_path, name, messages):
    """Coding turns of the scripted model (family gpt-oss); per turn the streamed requests and the decisions."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, make_project, runner_with_small_model

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    original_get = services.models.get

    async def get_model(model_name):
        info = await original_get(model_name)
        if info is not None:
            info.prompt_family = "gpt-oss"
        return info

    services.models.get = get_model
    sent: list[dict] = []
    stream = fake.chat_stream

    def recording_stream(model_name, messages, tools=None, think=None, options=None, **kwargs):
        sent.append({"options": dict(options or {}), "think": think,
                     "tools": [t["function"]["name"] for t in tools or []],
                     "messages": [normalized(str(m.get("content")), project) for m in messages]})
        return stream(model_name, messages, tools=tools, think=think, options=options, **kwargs)

    services.ollama.chat_stream = recording_stream

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        turns = []
        for message in messages:
            mark = len(sent)
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                           model=MODEL, language="en")))
            await asyncio.gather(*runner._background, return_exceptions=True)
            latest = runner.task_store.latest_run(conversation["id"])
            decisions = [e for e in runner.task_store.events(latest["id"]) if e["kind"] == "decision"]
            turns.append({"sent": sent[mark:], "decisions": decisions})
        assert S.current() is None                               # the scope ends with the turn
        return turns

    return asyncio.run(scenario())


def normalized(text, project):
    """A message without what differs between two chats: the project folder, ids, digits (times, sizes)."""
    text = re.sub(r"\b[0-9a-f]{32}\b", "<id>", text.replace(str(project), "<project>"))
    return re.sub(r"\d", "0", text)


def sampling_of(options):
    return {key: options[key] for key in SAMPLING_SENT if key in options}


def test_bug_override_applies_to_the_bug_turn_only(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import FIRST

    coding = dict(services.settings.agent.coding_options)
    expected_off = {key: coding[key] for key in SAMPLING_SENT if key in coding}
    services.settings.agent.strategy_overrides = {"m-small": {"tasks": {"bug": {"family_sampling": "on"}}}}
    bug, change = run_turns(services, tmp_path, "kinds", [FIRST, CHANGE_REQUEST])
    assert bug["sent"] and change["sent"]
    assert all(sampling_of(r["options"]) == {"temperature": 1.0, "top_p": 1.0, "top_k": 0} for r in bug["sent"])
    assert all(sampling_of(r["options"]) == expected_off for r in change["sent"])
    overrides = [d for d in bug["decisions"] if d.get("type") == "strategy_overrides"]
    assert len(overrides) == 1 and "family_sampling on (m-small.tasks.bug)" in overrides[0]["text"]
    assert not [d for d in change["decisions"] if d.get("type") == "strategy_overrides"]
    assert services.settings.agent.family_sampling == "off"      # the global switch is untouched


def test_a_table_for_another_model_sends_identical_requests(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import FIRST, SECOND

    plain = run_turns(services, tmp_path, "plain", [FIRST, SECOND])
    services.settings.agent.strategy_overrides = {"other-model": {"family_sampling": "on", "code_mode": True,
                                                                  "harness": "lean"},
                                                  "llama": {"helper_tools": True}}
    other = run_turns(services, tmp_path, "other", [FIRST, SECOND])
    for before, after in zip(plain, other):
        assert before["sent"] == after["sent"]                 # options, think flags, tools and prompts
        assert not [d for d in after["decisions"] if d.get("type") in ("strategy_overrides", "harness")]
