"""
Review 2026-10-11, section B (agents in general):

  B1  delegate_task / delegate_parallel keep ONE schema in every turn: the agents offered on demand are named only in
      the turn note; two-turn prefix stability through the ChatRunner (tool schemas, stable prompt, history);
  B2  complex_task comes from the difficulty decision / the router's reason, never from which model answers;
  B3  only the invalid calls the turn never recovered from count as a failed turn (router escalation);
  B4  delegate_parallel's writer plan reads the domain agents' declarations: no run is built, no dependency probe;
  B5  delegate_task is plan-safe: kept in read-only turns (its sub-agents inherit plan_mode), isolated work refused;
  B6  a domain playbook and an agent offer never reach the same turn (the offer wins);
  B7  one TurnClassification per turn: one INFO line, a Run-page decision, the provenance of every tool;
  B8  "@coder" honoured, the install line only with install_package, the shared working memory capped, the 40-tool
      cut logged, the tool guide says "enable first", packs follow the same gate as the offers.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _requests, _select_with_delegation, _turn
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

ANSWER = {"message": {"content": "Done."}, "done": True}
UNRELATED = "tell me about the history of rome please"


@pytest.fixture()
def sample():
    from engine.domains.framework import dependencies, registry
    from tests.support.samples.domain_agent_sample import AGENT

    registry.register(AGENT)
    dependencies.clear_cache()
    yield AGENT
    registry.unregister(AGENT.name)
    dependencies.clear_cache()


def _only_sample(services):
    """Only the sample agent can be offered (the built-in ones would match the test sentences by noise)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"skywatch"})


def _delegate_agent(item):
    delegate = next(s for s in json.loads(item["schemas"]) if s["function"]["name"] == "delegate_task")
    return delegate["function"]["parameters"]["properties"]["agent"]


# --------------------------------------------------------------------------- #
# B1: one fixed schema, prefix stability across turns
# --------------------------------------------------------------------------- #

def test_two_turns_keep_the_prefix_and_the_offer_is_only_in_the_note(services, tmp_path, monkeypatch, sample):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_sample(services)
    services.tool_selector.select = _select_with_delegation(services)
    chat = services.conversations.create_conversation(model=MODEL)

    _turn(runner, fake, chat, UNRELATED)
    first = [dict(r, messages=list(r["messages"])) for r in _requests(seen, 0)]
    start = len(seen)
    matching = "which constellation can I see tonight with my telescope?"
    _turn(runner, fake, chat, matching, scripts=[call("read_file", path="sky.txt"), ANSWER])
    second = [dict(r, messages=list(r["messages"])) for r in _requests(seen, start)]
    start = len(seen)
    _turn(runner, fake, chat, "and what about the roman empire after that")
    third = _requests(seen, start)

    everything = first + second + third
    assert len(second) >= 2
    # The tool definitions (the start of every request) never change: no per-turn enum
    assert len({r["schemas"] for r in everything}) == 1 and "enum" not in _delegate_agent(everything[0])
    # The stable system prompt never changes either
    assert len({r["messages"][0]["content"] for r in everything}) == 1
    # The offer is in the matching turn's note only, identical in both of its requests
    notes = [json.dumps(this_turn(r["messages"], matching), ensure_ascii=False) for r in second]
    assert all("## Agents available for this request (delegate_task)" in n and "- skywatch:" in n for n in notes)
    assert "skywatch" not in second[0]["messages"][0]["content"]
    assert "Agents available" not in json.dumps(this_turn(third[0]["messages"], "roman empire"))
    # The matching turn's first request extends the unrelated turn's request byte for byte (earlier messages never
    # edited); the next turn carries the matching turn's message, with its note, unchanged (this small test window
    # compacts before the third turn: only older turn notes may then be dropped, as designed)
    assert second[0]["messages"][:len(first[0]["messages"])] == first[0]["messages"]
    assert second[0]["messages"][-1] in third[0]["messages"]


def test_offers_never_clone_the_delegation_schema(services, sample):
    from engine.domains.framework import on_demand
    from engine.agents.tool_choice.tool_fit import KEEP_ATTRIBUTE
    from engine.tools.orchestration.delegation import DelegateTaskTool

    _only_sample(services)
    original = DelegateTaskTool()
    before = json.dumps(original.schema())
    request = SimpleNamespace(restricted=False, user_id=None, autonomous=False)
    tools, note = asyncio.run(on_demand.for_turn(services, request, "c", "point my telescope at Orion", [original], None))
    assert "- skywatch:" in note
    copy = tools[0]
    assert json.dumps(copy.schema()) == before and copy.input_schema is original.input_schema
    assert getattr(copy, KEEP_ATTRIBUTE, False) and not getattr(original, KEEP_ATTRIBUTE, False)


# --------------------------------------------------------------------------- #
# B2: complex task from the decisions
# --------------------------------------------------------------------------- #

def test_complex_task_rules():
    from engine.agents.strategy.difficulty import DifficultyDecision
    from engine.agents.strategy.turn_classification import complex_task_of

    agent_turn = {"model": "big", "reason": "chosen", "auto": False}
    assert complex_task_of(False, False, agent_turn) is False                    # the agent model by itself: no
    assert complex_task_of(False, False, {"reason": "multi-step task"}) is True
    assert complex_task_of(False, False, {"reason": "simple request", "escalated": "stuck"}) is True
    assert complex_task_of(False, False, {"reason": "model already loaded"}) is False
    assert complex_task_of(False, False, agent_turn, DifficultyDecision("normal", "multi_step")) is True
    assert complex_task_of(False, False, agent_turn, DifficultyDecision("fast", "simple_question")) is False
    assert complex_task_of(True, False, {"reason": "multi-step task"}) is False   # fast effort: never
    assert complex_task_of(False, True, {}) is True                               # deep / heavy: always


def test_complex_task_mode_follows_the_request_not_the_model(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.router = SimpleNamespace(agent_model=MODEL, fast_model="other-model")   # MODEL is the "agent" model
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, UNRELATED, effort="normal")
    assert "## Complex task mode" not in json.dumps(first_request(seen, 0)["messages"])
    start = len(seen)
    other = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, other, "first collect the population figures of the regions, then compare them and finally "
                               "write a short report", effort="auto")
    assert "## Complex task mode" in json.dumps(first_request(seen, start)["messages"])


# --------------------------------------------------------------------------- #
# B3: unrecovered invalid calls only
# --------------------------------------------------------------------------- #

def test_track_unrecovered_calls():
    from engine.agents.tool_choice import tool_telemetry as T
    from engine.agents.loop.model_call import ModelCallMixin

    loop = SimpleNamespace(unrecovered_tool_calls=0)
    bad, good = {"id": "1", "name": "nope"}, {"id": "2", "name": "read_file"}
    ModelCallMixin._track_unrecovered(loop, SimpleNamespace(tool_calls=[bad]), [(T.UNKNOWN_TOOL, "nope")], set())
    assert loop.unrecovered_tool_calls == 1
    ModelCallMixin._track_unrecovered(loop, SimpleNamespace(tool_calls=[good]), [(T.NATIVE, "")], set())
    assert loop.unrecovered_tool_calls == 0                                       # the model got back on track
    ModelCallMixin._track_unrecovered(loop, SimpleNamespace(tool_calls=[bad]), [(T.SCHEMA, "missing:x")], {"1"})
    assert loop.unrecovered_tool_calls == 0                                       # fixed by the constrained recovery
    ModelCallMixin._track_unrecovered(loop, SimpleNamespace(tool_calls=[good]), [(T.UNNAMED, ""), (T.REPAIRED_ARGUMENTS, "")],
                                      set())
    assert loop.unrecovered_tool_calls == 0                                       # the unnamed one came first
    ModelCallMixin._track_unrecovered(loop, SimpleNamespace(tool_calls=[good]), [(T.NATIVE, ""), (T.UNNAMED, "")], set())
    assert loop.unrecovered_tool_calls == 1


def test_a_recovered_invalid_call_does_not_escalate(services, tmp_path):
    from engine.agents.strategy import route_outcomes as ro
    from tests.unit.agents.strategy.test_route_outcomes import AGENT, FAST, answer, play, runner_with_router, unknown_call

    runner, fake, used = runner_with_router(services, tmp_path)
    # the unknown tool's refusal is one failed call of three: below the tool-error share, the last call succeeded
    turns = [("ciao", "auto", False, [unknown_call(), call("search_code", pattern="ciao"),
                                      call("search_code", pattern="hello"), answer("Ciao!")]),
             ("what can you tell me about the weather patterns in the alps during spring", "auto", False,
              [answer("Spring in the Alps is variable.")])]
    firsts, parts, _ = play(services, runner, fake, used, turns)
    assert parts[0]["outcome"]["invalid_calls"] == 1 and parts[0]["outcome"]["unrecovered_calls"] == 0
    assert ro.failure_cause({**parts[0], "status": "finished"}) is None
    assert not parts[1]["escalated"] and firsts == [FAST, FAST] and AGENT not in firsts


# --------------------------------------------------------------------------- #
# B4: writers from the declaration
# --------------------------------------------------------------------------- #

def test_writer_plan_reads_declarations_only(services, sample, monkeypatch):
    from engine.domains.framework import dependencies, registry
    from engine.agents.delegation.writers import agent_write_kind
    from engine.tools.orchestration.delegation import plan_writers

    def forbidden(*args, **kwargs):
        raise AssertionError("no run is built and nothing is probed to plan the writers")

    monkeypatch.setattr(registry, "domain_run", forbidden)
    monkeypatch.setattr(dependencies, "check", forbidden)
    editor = registry.register(dataclasses.replace(sample, name="skyedit", tools=("read_file", "edit_file")))
    try:
        context = SimpleNamespace(services=services, restricted=False, user_id=None, computer_access=True,
                                  project_root=None, agent_label="")
        assert agent_write_kind("skywatch", context) == "" and agent_write_kind("skyedit", context) != ""
        assert plan_writers([{"agent": "skyedit", "task": "a"}, {"agent": "skyedit", "task": "b"},
                             {"agent": "skywatch", "task": "c"}], context) == ["serial", "serial", "in_place"]
        assert registry.declared_tool_names(sample) == {"read_file", "sky_chart", "sky_render"}
        services.settings.agent.domain_agents_disabled = ["skyedit"]
        assert agent_write_kind("skyedit", context) == ""                           # turned off: not a writer
    finally:
        registry.unregister(editor.name)


# --------------------------------------------------------------------------- #
# B5: delegate_task plan-safe
# --------------------------------------------------------------------------- #

def test_delegate_task_is_plan_safe_only(services):
    from engine.agents.modes.intent_enforcement import read_only_tools
    from engine.tools.framework.base import plan_mode_allows
    from engine.tools.orchestration.delegation import DelegateParallelTool, DelegateTaskTool

    assert plan_mode_allows(DelegateTaskTool()) and not DelegateTaskTool.read_only
    assert not plan_mode_allows(DelegateParallelTool())
    selected = [services.tools.get(name) for name in ("read_file", "write_file", "delegate_task")]
    assert [t.name for t in read_only_tools(services, selected, True, coding=False)] == ["read_file", "delegate_task"]

    context = SimpleNamespace(plan_mode=True, delegation_depth=0, delegation=None,
                              services=SimpleNamespace(settings=services.settings))
    result = asyncio.run(DelegateTaskTool().run({"agent": "coder", "task": "x", "isolated": True}, context))
    assert not result.ok and "read-only" in result.output


def test_read_only_turn_keeps_delegate_task(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _select_with_delegation(services)
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, UNRELATED, read_only=True)
    tools = first_request(seen, 0)["tools"]
    assert "delegate_task" in tools and "write_file" not in tools and "read_file" in tools


# --------------------------------------------------------------------------- #
# B6: a playbook and an offer never together
# --------------------------------------------------------------------------- #

def test_playbook_and_offer_never_both(services, tmp_path, monkeypatch, sample):
    from engine.domains.framework import playbooks as domain_playbooks
    from engine.agents.strategy.turn_classification import without_offers

    assert without_offers("## Method guide: x", "## Agents available") == ""
    assert without_offers("## Method guide: x", "") == "## Method guide: x"
    monkeypatch.setattr(domain_playbooks, "available", lambda python: frozenset())
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _select_with_delegation(services)
    message = "reduce this FITS image from my telescope with astropy"

    _only_sample(services)
    chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, chat, message)
    offered = json.dumps(this_turn(first_request(seen, 0)["messages"], message))
    assert "## Agents available" in offered and "## Method guide:" not in offered

    services.settings.agent.domain_agents_disabled = sorted(services.settings.agent.domain_agents_disabled + ["skywatch"])
    start = len(seen)
    other = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, other, message)
    plain = json.dumps(this_turn(first_request(seen, start)["messages"], message))
    assert "## Method guide: astrophysics" in plain and "## Agents available" not in plain


# --------------------------------------------------------------------------- #
# B7: one classification per turn
# --------------------------------------------------------------------------- #

def test_one_classification_line_and_decision_per_turn(services, tmp_path, monkeypatch, sample, caplog):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_sample(services)
    services.tool_selector.select = _select_with_delegation(services)
    chat = services.conversations.create_conversation(model=MODEL)
    with caplog.at_level(logging.INFO, logger="engine.agents.strategy.turn_classification"):
        _turn(runner, fake, chat, UNRELATED)
        _turn(runner, fake, chat, "point my telescope at Orion please")
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Turn classification:")]
    assert len(lines) == 2
    assert "offers -" in lines[0] and "offers skywatch" in lines[1] and "tools turn=5" in lines[0]
    runs = runner.task_store.runs(chat["id"])
    decisions = [e for e in runner.task_store.events(runs[-1]["id"]) if e.get("type") == "turn_classification"]
    assert len(decisions) == 1 and decisions[0]["offers"] == ["skywatch"]
    assert decisions[0]["tools"]["delegate_task"] == "turn" and decisions[0]["coding"] is False


def test_selector_records_tool_provenance(services):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    async def no_embeddings(model, texts):
        raise RuntimeError("no embedding model")

    selector = ToolSelector(services.tools, SimpleNamespace(embed=no_embeddings), "emb")
    asyncio.run(selector.select("send an email to bob", True, conversation_id="c1"))
    first = selector.provenance("c1")
    assert first["read_file"] == "base" and first["send_email"] == "keyword"
    asyncio.run(selector.select("hello there", True, conversation_id="c1"))
    second = selector.provenance("c1")
    assert second["read_file"] == "base" and second["send_email"] == "sticky"     # kept for the prompt cache
    assert selector.provenance("unknown") == {}


def test_classification_record_and_coding_rule():
    from engine.agents.strategy import turn_classification as tc

    record = tc.begin("normal", None, {"model": "m", "reason": "chosen"}, False)
    tools = [SimpleNamespace(name=n) for n in ("read_file", "delegate_task", "sky_peek")]
    tc.finish(record, packs=[SimpleNamespace(name="data-analysis")], selected={"read_file": "base", "sky_peek": "keyword"},
              tools_before_fit=tools, tools=tools[:2])
    assert record.tools == {"read_file": "base", "delegate_task": "turn"} and record.fitted_out == ["sky_peek"]
    line = record.log_line()
    assert "packs data-analysis" in line and "fitted out 1 (sky_peek)" in line and "route m (chosen)" in line
    assert tc.coding_of(SimpleNamespace(coding=True), "hi", False, True) is True
    assert tc.coding_of(None, "hi", False, False) is False                       # no tools: never coding
    assert tc.coding_of(None, "fix the bug", True, True, keyword_rules=lambda text, project_open: True) is True


# --------------------------------------------------------------------------- #
# B8: small items
# --------------------------------------------------------------------------- #

def test_builtin_specialist_mention_is_honoured(services):
    from engine.domains.framework import on_demand
    from engine.tools.orchestration.delegation import DelegateTaskTool

    request = SimpleNamespace(restricted=False, user_id=None, autonomous=False)
    original = DelegateTaskTool()
    for text, name in (("@coder fix the parser", "coder"), ("please @agent:researcher look this up", "researcher")):
        tools, note = asyncio.run(on_demand.for_turn(services, request, "c", text, [original], None))
        assert f'The user asked for the "{name}" agent' in note and "Agents available" not in note
        assert json.dumps(tools[0].schema()) == json.dumps(original.schema())
    assert on_demand.builtin_mention("mail me at coder@example.com") == ""
    tools, note = asyncio.run(on_demand.for_turn(services, request, "c", "@coder hi", [], None))
    assert note == ""                                                             # no delegation tool: nothing


def test_install_line_and_shared_memory_cap(tmp_path):
    from engine.agents.prompts import prompts

    assert prompts.SPECIALIST_INSTALL_LINE in prompts.build_specialist_prompt("Role.", tmp_path)
    without = prompts.build_specialist_prompt("Role.", tmp_path, installs=False)
    assert prompts.NO_INSTALL_LINE in without and "install_package" not in without
    assert prompts.DOMAIN_INSTALL_LINE in prompts.build_specialist_prompt("Role.", tmp_path, installs=True, domain=True)
    memory = "plan line\n" * 1000
    capped = prompts.shared_working_memory(memory, 2048)
    assert capped.startswith("plan line") and len(capped) < len(memory) and capped.endswith("left out]")
    assert prompts.shared_working_memory("short", 2048) == "short"
    assert prompts.shared_working_memory(memory, None) == memory.strip()
    assert "enable it first with find_tools" in prompts.DOMAIN_GUIDE


def test_researcher_prompt_never_names_install_package(services, tmp_path):
    from engine.agents.prompts.prompts import build_specialist_prompt
    from engine.agents.specialists.specialists import SPECIALISTS

    assert "install_package" not in SPECIALISTS["researcher"].tool_names
    tools = services.tools.select(list(SPECIALISTS["researcher"].tool_names), computer_access=True)
    prompt = build_specialist_prompt("Role.", tmp_path, installs=any(t.name == "install_package" for t in tools))
    assert "install_package" not in prompt


def test_cut_tool_list_is_logged_once(services, caplog):
    from engine.domains.framework import registry
    from engine.domains.framework.spec import DomainAgent

    agent = registry.register(DomainAgent(name="toolful", label="Toolful", description="many tools",
                                          triggers=("toolful thing",),
                                          tools=tuple(f"tool_{i}" for i in range(registry.MAX_AGENT_TOOLS + 5))))
    context = SimpleNamespace(services=services, restricted=False, user_id=None, computer_access=True)
    try:
        with caplog.at_level(logging.WARNING, logger="engine.domains.framework.registry"):
            run = registry.domain_run("toolful", context)
            registry.domain_run("toolful", context)
        assert len(run.spec.tool_names) == registry.MAX_AGENT_TOOLS
        warnings = [r.getMessage() for r in caplog.records if "toolful" in r.getMessage()]
        assert len(warnings) == 1 and "tool_44" in warnings[0]
    finally:
        registry.unregister(agent.name)
        registry._TRUNCATION_LOGGED.discard(agent.name)


def test_packs_follow_the_offer_gate_on_fast_effort(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    chat = services.conversations.create_conversation(model=MODEL)
    message = "make a histogram of the dataset"
    _turn(runner, fake, chat, message, effort="fast")
    assert "## Specialised instructions for this job: data-analysis" in json.dumps(
        this_turn(first_request(seen, 0)["messages"], message))
