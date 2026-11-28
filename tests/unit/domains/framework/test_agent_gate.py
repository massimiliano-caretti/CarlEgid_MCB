"""
The Agent Gate (engine/domains/framework/agent_gate.py, gate_moves.py, gate_learning.py): ONE deterministic decision
per turn about the agents, the model never a router.

  - tiers: an explicit request naming one agent, a file owned by one agent, an owned result on a strong trigger are
    certain (A); several candidates, a similarity-only match, an explanation are probable (B); nothing offered is C;
  - guards keep a certain match at B: a short request, a simple read of the agent's main-loop tool, plan mode, an
    autonomous turn, fixed tools, a remote channel, a network user, the harness off, a missing required dependency,
    a false positive the user taught;
  - with agent.gate_auto_delegate CarlEgid delegates a tier-A agent as the FIRST move of the turn (ChatRunner,
    scripted model): the model's only request already carries the call and its report; off = the offers alone,
    byte-identical, the record still logged in the turn's classification line;
  - the loop-time consumers read the gate: the claim check and the harness (a second claim raises the record);
  - sub-agents: a run's helper decision (depth at most 2, never the caller, a budget of helper calls per run);
  - learning per user: a miss adds a candidate (never above B), a false positive demotes A to B, the marks go with
    the account; the optional tie-break asks the model one name only when its measured speed allows it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import pytest

from engine.domains.framework import agent_gate as gate
from engine.domains.framework import gate_learning, gate_moves, on_demand
from engine.domains.framework.on_demand import Candidate, Decision, Offer
from engine.domains.framework.spec import PROGRAM, Dependency, DomainAgent
from tests.unit.agents.loop import test_loop_agent_claim as claim_tests
from tests.unit.agents.loop import test_loop_harness_delegation as harness_tests
from tests.unit.agents.loop.test_loop_agent_claim import PLAIN, REQUEST, _answers, _turn, answer
from tests.unit.domains.framework.test_framework_domain_agents import sample  # noqa: F401  (the skywatch fixture)
from tests.unit.domains.framework.test_framework_on_demand import _requests

EXPLICIT = "usa l'agente di matematica per gli autovalori della matrice [[2,1],[1,2]]"
TWO_AGENTS = ("usa un agente: calcola il pH di una soluzione 0,1 M di acido acetico e poi gli autovalori della "
              "matrice [[2,1],[1,2]]")
UNRELATED = "grazie, va bene così"
FROM_RESULT, REPORT = harness_tests.FROM_RESULT, harness_tests.REPORT


def _settings(**agent):
    # gate_auto_certainty 0: every tier-A match moves (the tiers and the first move; the threshold: test_gate_certainty)
    values = {"gate_auto_delegate": True, "gate_auto_certainty": 0.0, "harness_delegation": "auto", "gate_learning": True,
              "gate_helper_budget": 3, "python_executable": "python3"}
    values.update(agent)
    return SimpleNamespace(agent=SimpleNamespace(**values))


def _request(**fields):
    values = {"plan_mode": False, "autonomous": False, "fixed_tools": None, "channel": None, "restricted": False}
    values.update(fields)
    return SimpleNamespace(**values)


def _offer(name, reason, detail="x", strength=0):
    return Offer(name, "domain", reason, detail, strength=strength)


def _classify(offers, text, candidates=(), explicit=False, action="answer", request=None, settings=None, names=()):
    record = gate.GateRecord()
    return gate.classify(record, Decision(list(offers)), list(candidates), text, list(names), explicit, action,
                         request or _request(), settings or _settings())


# --------------------------------------------------------------------------- #
# Tiers and guards (no services)
# --------------------------------------------------------------------------- #

def test_explicit_request_naming_one_agent_is_certain():
    record = _classify([_offer("mathematics", on_demand.R_NAMED)], EXPLICIT, explicit=True)
    assert (record.tier, record.chosen, record.auto) == ("A", "mathematics", True)
    assert record.reasons == ["explicit request"] and record.summary() == "A mathematics auto (explicit request)"
    one = _classify([_offer("physics", on_demand.R_TRIGGER)], "usa un agente per la caduta di un sasso da 20 m",
                    explicit=True)
    assert (one.tier, one.chosen) == ("A", "physics") and one.reasons == ["explicit request, one agent fits"]
    two = _classify([_offer("chemistry", on_demand.R_NAMED), _offer("biology", on_demand.R_NAMED)],
                    "usa gli agenti di chimica e biologia per questo", explicit=True)
    assert (two.tier, two.chosen) == ("B", "") and two.reasons == ["several candidates: named"]


def test_file_owned_by_one_agent_is_certain_a_shared_format_is_not():
    sky = Candidate("skywatch", "", "domain", files=(".skyw",))
    other = Candidate("other", "", "domain", files=(".skyw", ".csv"))
    offer = _offer("skywatch", on_demand.R_FILE, "night.skyw")
    alone = _classify([offer], "compute the visible constellations in night.skyw", [sky], names=["night.skyw"])
    assert (alone.tier, alone.chosen) == ("A", "skywatch") and alone.reasons == ["file night.skyw owned by one agent"]
    shared = _classify([offer], "compute the visible constellations in night.skyw", [sky, other],
                       names=["night.skyw"])
    assert (shared.tier, shared.chosen) == ("B", "")
    explain = _classify([offer], "explain what night.skyw contains", [sky], explicit=False, action="explain",
                        names=["night.skyw"])
    assert explain.tier == "B"


def test_owned_result_on_a_strong_trigger_is_certain(sample):
    strong = _offer("skywatch", on_demand.R_TRIGGER, "telescope", strength=2)
    record = _classify([strong], "compute the star chart of Orion for my telescope tonight", [], action="create")
    assert (record.tier, record.chosen) == ("A", "skywatch") and record.reasons == ["owned result (trigger telescope)"]
    phrase = _offer("skywatch", on_demand.R_TRIGGER, "star chart", strength=1)
    assert _classify([phrase], "draw the star chart of Orion for tonight please").tier == "A"
    weak = _offer("skywatch", on_demand.R_TRIGGER, "telescope", strength=1)
    assert _classify([weak], "quanto costa un buon telescopio per iniziare a guardare").tier == "B"
    explain = _classify([strong], "explain how a telescope and a constellation chart work", action="explain")
    assert explain.tier == "B" and explain.reasons == ["trigger only"]
    custom = _offer("reviewer", on_demand.R_TRIGGER, "code review", strength=2)       # not a producing agent
    assert _classify([custom], "do a code review of the parser and fix the bugs you find").tier == "B"


def test_probable_and_nothing():
    similar = _classify([_offer("astro", on_demand.R_SIMILARITY, "0.71 vs 0.60")], "which stars can I see tonight")
    assert similar.tier == "B" and similar.reasons == ["similarity only"] and similar.summary() == "B (similarity only)"
    # a similarity tail next to a strong trigger does not block the certain match; a second trigger does
    strong = _offer("mathematics", on_demand.R_TRIGGER, "autovalori", strength=2)
    tail = _offer("chemistry", on_demand.R_SIMILARITY, "0.52 vs 0.50")
    assert _classify([strong, tail], "calcola gli autovalori della matrice [[2,1],[1,2]]").tier == "A"
    second = _offer("physics", on_demand.R_TRIGGER, "momento", strength=1)
    assert _classify([strong, second], "calcola gli autovalori e il momento della trave").tier == "B"
    learned = _classify([_offer("physics", gate.R_LEARNED)], "la caduta del sasso di ieri, ricalcola tutto")
    assert learned.tier == "B"                                                  # a miss never decides alone
    nothing = _classify([], UNRELATED)
    assert nothing.tier == "C" and nothing.summary() == "C" and nothing.to_dict()["tier"] == "C"


@pytest.mark.parametrize("request_fields, text, guard", [
    ({}, "@mathematics rifallo", "short request"),
    ({"plan_mode": True}, EXPLICIT, "plan mode"),
    ({"autonomous": True}, EXPLICIT, "autonomous turn"),
    ({"fixed_tools": []}, EXPLICIT, "fixed tools"),
    ({"channel": "telegram"}, EXPLICIT, "remote channel"),
])
def test_guards_keep_a_certain_match_probable(request_fields, text, guard):
    record = _classify([_offer("mathematics", on_demand.R_NAMED)], text, explicit=True,
                       request=_request(**request_fields))
    assert record.tier == "B" and record.chosen == "" and not record.auto
    assert guard in record.guards and record.reasons == ["explicit request", "held: " + ", ".join(record.guards)]


def test_guards_network_user_harness_off_main_loop_read_dependency_and_false_positive(sample):
    guards = gate.turn_guards(_request(restricted=True), _settings(), "coder", "@coder fix the failing test now",
                              builtin=True, demoted=[])
    assert guards == ["network user"]
    assert gate.turn_guards(_request(), _settings(harness_delegation="off"), "mathematics", EXPLICIT, False, []) == \
        ["harness delegation off"]
    assert gate.turn_guards(_request(), _settings(), "skywatch", "which is the brightest star of Orion tonight?",
                            False, []) == ["simple read of the main loop"]
    assert gate.turn_guards(_request(), _settings(), "mathematics", EXPLICIT, False, ["mathematics"]) == \
        ["user's false positive"]
    from engine.domains.framework import registry

    needy = registry.register(DomainAgent(
        name="tneedy", label="Needy", description="needs a program", triggers=("zzneedyzz",),
        dependencies=(Dependency("prog", "Prog", PROGRAM, "carlegid-prog-not-installed-anywhere", "x", "MIT",
                                 {"any": "install prog"}, optional=False),)))
    try:
        assert not gate.usable_now("tneedy", _settings())
        assert gate.turn_guards(_request(), _settings(), "tneedy", "usa l'agente tneedy per calcolare questo valore",
                                False, []) == ["missing dependency"]
    finally:
        registry.unregister(needy.name)
    assert gate.usable_now("mathematics", _settings()) and gate.usable_now("nobody", _settings())


def test_model_hint_is_the_catalogue_answer_and_none_without_measurements(services):
    assert gate.model_hint("mathematics", services, "m") is None             # off / nothing measured: today's choice
    assert gate.model_hint("mathematics", None, "m") is None


def test_record_listed_and_escalation():
    record = gate.GateRecord(builtin="coder", candidates=[_offer("coder", on_demand.R_MENTION)])
    assert record.listed() == [] and record.listed(include_builtin=True) == ["coder"]
    plain = gate.GateRecord(candidates=[_offer("mathematics", on_demand.R_TRIGGER)], tier="B")
    assert plain.listed() == ["mathematics"] and plain.sources == {"mathematics": "trigger"}
    loop = SimpleNamespace(_ctx=SimpleNamespace(delegation=SimpleNamespace(gate=plain), delegation_depth=0))
    assert gate.record_of(loop) is plain and gate.offers_of(loop) == ["mathematics"]
    gate.escalate(loop, "physics", "the model claimed an agent twice without calling it")
    assert (plain.tier, plain.chosen) == ("A", "physics") and plain.sources["physics"] == gate.R_CLAIM
    deeper = SimpleNamespace(_ctx=SimpleNamespace(delegation=SimpleNamespace(gate=plain), delegation_depth=1))
    assert gate.record_of(deeper) is None                                      # a run never reads the turn's record
    no_record = SimpleNamespace(_ctx=SimpleNamespace(delegation=SimpleNamespace(offers=[_offer("x", "trigger")]),
                                                     delegation_depth=0))
    assert gate.offers_of(no_record) == ["x"]


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model)
# --------------------------------------------------------------------------- #

def _chat(services, tmp_path, monkeypatch, auto=True, **settings):
    runner, fake, seen, chat = harness_tests._chat(services, tmp_path, monkeypatch)
    services.settings.agent.gate_auto_delegate = auto
    for name, value in settings.items():
        setattr(services.settings.agent, name, value)
    return runner, fake, seen, chat


def _gate_decisions(runner, chat):
    runs = runner.task_store.runs(chat["id"])
    return [e for e in runner.task_store.events(runs[-1]["id"]) if e.get("type") == gate.DECISION]


def _harness_decisions(runner, chat):
    runs = runner.task_store.runs(chat["id"])
    return [e for e in runner.task_store.events(runs[-1]["id"]) if e.get("type") == "harness_delegation"]


def test_tier_a_explicit_request_is_delegated_as_the_first_move(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    events = _turn(runner, fake, chat, EXPLICIT, [answer(FROM_RESULT)])
    assert [agent for agent, _ in ran] == ["mathematics"] and EXPLICIT in ran[0][1]
    requests = _requests(seen, start)
    assert len(requests) == 1                                        # the model answered once, from the report
    messages = requests[0]["messages"]
    assert messages[-3]["role"] == "assistant" and "delegate_task" in json.dumps(messages[-3]["tool_calls"])
    assert messages[-2]["role"] == "tool" and REPORT in messages[-2]["content"]
    assert messages[-1]["role"] == "user" and "CarlEgid delegated this request" in messages[-1]["content"]
    assert len(harness_tests._statuses(events)) == 1 and not [e for e in events if e["type"] == "message_withdrawn"]
    assert _answers(services, chat)[-1] == FROM_RESULT
    decision = _gate_decisions(runner, chat)[0]
    assert (decision["tier"], decision["chosen"], decision["auto"]) == ("A", "mathematics", True)
    assert decision["reasons"] == ["explicit request"] and decision["candidates"][0]["reason"] == "named"
    assert "agent gate tier A: explicit request" in _harness_decisions(runner, chat)[0]["text"]


def test_tier_a_owned_result_on_a_strong_trigger(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, REQUEST, [answer(FROM_RESULT)])          # "risolvere ... autovalori e autovettori"
    assert [agent for agent, _ in ran] == ["mathematics"] and len(_requests(seen, start)) == 1
    decision = _gate_decisions(runner, chat)[0]
    assert decision["tier"] == "A" and decision["reasons"][0].startswith("owned result (trigger ")


def test_tier_a_file_owned_by_one_agent(services, tmp_path, monkeypatch, sample):
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.domains.framework.test_framework_on_demand import _only_test_agents, _select_with_delegation

    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_test_agents(services)
    services.tool_selector.select = _select_with_delegation(services)
    services.settings.agent.harness_delegation = "auto"
    services.settings.agent.gate_auto_delegate = True
    chat = services.conversations.create_conversation(model=claim_tests.MODEL)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, "compute the visible constellations of the night in observations_sky.csv please",
          [answer("The skywatch agent found 7 constellations.")], language="en")
    assert [agent for agent, _ in ran] == ["skywatch"] and len(_requests(seen, start)) == 1
    decision = _gate_decisions(runner, chat)[0]
    assert decision["tier"] == "A" and decision["reasons"] == ["file observations_sky.csv owned by one agent"]


def test_auto_off_is_the_offers_alone_and_the_record_is_logged(services, tmp_path, monkeypatch, caplog):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch, auto=False)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    with caplog.at_level(logging.INFO, logger="engine.agents.strategy.turn_classification"):
        events = _turn(runner, fake, chat, EXPLICIT, [answer("Gli autovalori sono 1 e 3."), answer(FROM_RESULT)])
    requests = _requests(seen, start)
    first = json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert all(m.get("role") != "tool" for m in requests[0]["messages"])    # no first move: the model goes first
    assert 'call delegate_task with agent=\\"mathematics\\"' in first         # the directive note, as before
    assert [agent for agent, _ in ran] == ["mathematics"]                     # the harness fallback, as before
    assert [e for e in events if e["type"] == "message_withdrawn"]
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Turn classification:")]
    assert len(lines) == 1 and "gate A mathematics (explicit request)" in lines[0] and " auto" not in lines[0]
    decision = _gate_decisions(runner, chat)[0]
    assert decision["tier"] == "A" and decision["auto"] is False
    # The gate's bookkeeping (learning on) changes nothing in the prompt: the same turn with the learning off
    other_runner, other_fake, other_seen, other = _chat(services, tmp_path / "plain", monkeypatch, auto=False,
                                                        gate_learning=False)
    harness_tests._spy(monkeypatch)
    start = len(other_seen)
    _turn(other_runner, other_fake, other, EXPLICIT, [answer("Gli autovalori sono 1 e 3."), answer(FROM_RESULT)])
    plain = _requests(other_seen, start)
    assert claim_tests._stable(plain[0]).replace(other["id"], "<c>") == claim_tests._stable(requests[0]).replace(chat["id"], "<c>")
    assert plain[0]["schemas"] == requests[0]["schemas"]


def test_tier_b_two_candidates_keeps_the_directive_and_no_first_move(services, tmp_path, monkeypatch, caplog):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    with caplog.at_level(logging.INFO, logger="engine.agents.strategy.turn_classification"):
        _turn(runner, fake, chat, TWO_AGENTS, [answer("pH 2,88; autovalori 1 e 3."), answer(FROM_RESULT)])
    requests = _requests(seen, start)
    assert all(m.get("role") != "tool" for m in requests[0]["messages"])    # the model goes first
    note = json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert "The user asked for an agent: call delegate_task with agent=" in note
    decision = _gate_decisions(runner, chat)[0]
    assert decision["tier"] == "B" and {"chemistry", "mathematics"} <= {o["name"] for o in decision["candidates"]}
    assert decision["reasons"][0].startswith("several candidates: ")
    assert len(ran) == 1                                                        # the harness fallback, as before
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("Turn classification:"))
    assert "gate B (several candidates: " in line


def test_tier_c_nothing_offered_is_recorded(services, tmp_path, monkeypatch, caplog):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    with caplog.at_level(logging.INFO, logger="engine.agents.strategy.turn_classification"):
        _turn(runner, fake, chat, UNRELATED, [answer("Prego!")])
    text = json.dumps(_requests(seen, start)[0]["messages"], ensure_ascii=False)
    assert "Agents available" not in text and ran == []
    assert _gate_decisions(runner, chat)[0]["tier"] == "C"
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("Turn classification:"))
    assert "gate C" in line and "offers -" in line


def test_guards_through_the_chat_short_request_autonomous_and_network_user(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    ran = harness_tests._spy(monkeypatch)
    start = len(seen)
    _turn(runner, fake, chat, "@mathematics rifallo", [answer("Gli autovalori sono 1 e 3."), answer(FROM_RESULT)])
    requests = _requests(seen, start)
    assert all(m.get("role") != "tool" for m in requests[0]["messages"])    # no first move (short request)...
    assert [agent for agent, _ in ran] == ["mathematics"]                     # ...the harness fallback as before
    decision = _gate_decisions(runner, chat)[0]
    assert decision["tier"] == "B" and decision["guards"] == ["short request"]

    ran.clear()
    fake.scripts = [answer("Gli autovalori sono 1 e 3.")]
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=chat["id"], message=EXPLICIT, model=claim_tests.MODEL, language="it", verification="light",
        autonomous=True))))
    assert ran == [] and _gate_decisions(runner, chat)[0]["guards"] == ["autonomous turn"]

    ran.clear()
    guest = services.conversations.create_conversation(model=claim_tests.MODEL, user_id="guest")
    fake.scripts = [answer("I cannot run tests here."), answer("Done by the coder.")]
    start = len(seen)
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=guest["id"], message="@coder please fix the failing test in calc.py right now",
        model=claim_tests.MODEL, language="en", verification="light", restricted=True, user_id="guest"))))
    assert all(m.get("role") != "tool" for m in _requests(seen, start)[0]["messages"])   # no first move
    assert _gate_decisions(runner, guest)[0]["guards"] == ["network user"]


# --------------------------------------------------------------------------- #
# Sub-agents: the helper decision of a delegated run
# --------------------------------------------------------------------------- #

def _agent(name, **fields):
    return DomainAgent(name=name, label=name.title(), description=f"{name} test agent", triggers=(f"zz{name}zz",),
                       **fields)


@pytest.fixture()
def helper_agents():
    from engine.domains.framework import registry

    caller = registry.register(_agent("tcaller", can_call=("thelper",)))
    helper = registry.register(_agent("thelper", can_call=("tcaller",)))
    yield caller, helper
    registry.unregister("tcaller")
    registry.unregister("thelper")


def test_helper_rules_never_the_caller_depth_and_budget(services, helper_agents):
    from engine.agents.delegation.helpers import helpers_for

    caller, helper = helper_agents
    main = SimpleNamespace(services=services, delegation_depth=0, restricted=False, user_id=None, agent_label=None)
    assert helpers_for(caller, main) == ["thelper"]
    from_caller = SimpleNamespace(services=services, delegation_depth=0, restricted=False, user_id=None,
                                  agent_label="tcaller")
    assert helpers_for(helper, from_caller) == []                              # never back to the caller
    context = SimpleNamespace(services=services, delegation_depth=1, agent_label="tcaller", helper_calls=0)
    assert [gate_moves.helper_refusal(context, "thelper") for _ in range(3)] == ["", "", ""]
    assert "helper call(s)" in gate_moves.helper_refusal(context, "thelper") and context.helper_calls == 3
    assert "itself" in gate_moves.helper_refusal(SimpleNamespace(services=services, delegation_depth=1,
                                                                   agent_label="tcaller"), "tcaller")
    assert "never delegates further" in gate_moves.helper_refusal(SimpleNamespace(delegation_depth=2), "thelper")
    assert gate_moves.helper_refusal(SimpleNamespace(delegation_depth=0), "anything") == ""
    services.settings.agent.gate_helper_budget = 0
    free = SimpleNamespace(services=services, delegation_depth=1, agent_label="tcaller", helper_calls=50)
    assert gate_moves.helper_refusal(free, "thelper") == ""                   # 0 = no cap


def test_helper_budget_refuses_the_call_in_the_tool(services, tmp_path, monkeypatch, helper_agents):
    from engine.tools.orchestration.delegation import DelegateTaskTool
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.delegation.test_delegation import _context

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services, project)
    context.delegation_depth, context.delegation_helpers, context.agent_label = 1, ("thelper",), "tcaller"
    context.helper_calls = 3
    result = asyncio.run(DelegateTaskTool().run({"agent": "thelper", "task": "x"}, context))
    assert not result.ok and "helper call(s)" in result.output


def test_sub_agent_first_move_to_its_helper(services, tmp_path, monkeypatch, helper_agents):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.delegation.test_delegation import _context, _turn_state

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("delegate_task", "auto")
    services.settings.agent.gate_auto_delegate = True
    services.settings.agent.harness_delegation = "auto"
    turn = _turn_state(request_text="compute it with the helper")
    task = "ask the thelper agent to compute 6*7 and report the number"
    fake.scripts = [{"message": {"content": "42"}, "done": True},
                    {"message": {"content": "The helper computed 42."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("tcaller", task, _context(services, project, turn), accept=True))
    helper_first, caller_first = seen[start], seen[start + 1]
    assert "delegate_task" not in helper_first["tools"]                       # the helper ran first (depth 2)
    caller_messages = json.dumps(caller_first["messages"], ensure_ascii=False)
    assert "Report of the thelper agent" in caller_messages and "belongs to your helper agent thelper" in caller_messages
    assert outcome.report == "The helper computed 42." and outcome.status == "finished"
    helper_outcome = next(o for o in turn.outcomes if o["agent"] == "thelper")
    assert helper_outcome["helper_of"] == "tcaller"


def test_sub_agent_record_without_a_certain_helper_changes_nothing(services, tmp_path, monkeypatch, helper_agents):
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.delegation.test_delegation import _context, _turn_state

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.gate_auto_delegate = True
    services.settings.agent.harness_delegation = "auto"
    fake.scripts = [{"message": {"content": "6*7 = 42, done by myself."}, "done": True}]
    start = len(seen)
    outcome = asyncio.run(run_specialist_outcome("tcaller", "compute 6*7", _context(services, project, _turn_state()),
                                                 accept=True))
    assert outcome.report == "6*7 = 42, done by myself." and len(seen) == start + 1
    assert "delegate_task" in seen[start]["tools"]                            # the helper enum stays as it is


# --------------------------------------------------------------------------- #
# Learning from use, per user
# --------------------------------------------------------------------------- #

def test_strong_terms_and_matching():
    terms = gate_learning.strong_terms("Calcola gli autovalori della matrice simmetrica [[1,0,2],[0,3,0]] e già fatto")
    assert terms == ["calcola", "autovalori", "matrice", "simmetrica"]            # "fatto", "già": stop words
    assert gate_learning.applies(terms, gate_learning.strong_terms("autovalori e autovettori di una matrice 3x3"))
    assert not gate_learning.applies(terms, gate_learning.strong_terms("che tempo fa domani a Bologna?"))
    assert not gate_learning.applies([], ["x"])


def test_marks_store_learned_candidates_and_demotions(services):
    store = gate_learning.GateMarks(services.database)
    assert not store.add("u1", "r0", gate_learning.MISS, "physics", ["solo"])          # too few terms
    assert store.add("u1", "r1", gate_learning.MISS, "physics", ["caduta", "sasso", "metri"])
    assert store.add("u1", "r2", gate_learning.FALSE_POSITIVE, "mathematics", ["autovalori", "matrice"])
    assert store.add("u2", "r3", gate_learning.MISS, "chemistry", ["acido", "acetico"])
    assert [m["agent"] for m in store.marks("u1")] == ["mathematics", "physics"]
    services.agent_gate_marks = store
    assert gate_learning.learned(services, "u1", "la caduta di un sasso da venti metri") == (["physics"], [])
    assert gate_learning.learned(services, "u1", "autovalori della matrice [[2,1],[1,2]]") == ([], ["mathematics"])
    assert gate_learning.learned(services, "u2", "la caduta di un sasso da venti metri") == ([], [])
    store.remove("u1", "r2", gate_learning.FALSE_POSITIVE)
    assert gate_learning.learned(services, "u1", "autovalori della matrice [[2,1],[1,2]]") == ([], [])
    decision = Decision([_offer("mathematics", on_demand.R_TRIGGER, "autovalori", 1)])
    candidates = [Candidate("mathematics", "", "domain"), Candidate("physics", "", "domain")]
    assert gate.add_learned(decision, candidates, ["physics", "ghost"]) == ["physics"]
    assert decision.offered[1].reason == gate.R_LEARNED and len(decision.offered) == 2
    services.settings.agent.gate_learning = False
    assert not gate.learning_enabled(services.settings)


def test_a_miss_is_learnt_from_the_chat_and_adds_the_candidate(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch, auto=False)
    harness_tests._spy(monkeypatch)
    sasso = "un sasso cade da 20 metri: quanto dura la caduta e con che velocità arriva a terra?"
    _turn(runner, fake, chat, sasso, [answer("Circa 2 secondi e 20 m/s.")])           # no delegation
    _turn(runner, fake, chat, "adesso chiedi all'agente di fisica di rifarlo", [answer("Ok."), answer(FROM_RESULT)])
    marks = gate_learning.store_for(services).marks(None)
    assert [(m["kind"], m["agent"]) for m in marks] == [(gate_learning.MISS, "physics")]
    assert "sasso" in marks[0]["terms"] and "caduta" in marks[0]["terms"]
    other = services.conversations.create_conversation(model=claim_tests.MODEL)
    _turn(runner, fake, other, "il sasso di prima cade da 35 metri: quanto dura?", [answer("2,7 s.")])
    decision = _gate_decisions(runner, other)[0]
    learnt = [c for c in decision["candidates"] if c["reason"] == gate.R_LEARNED]
    assert [c["name"] for c in learnt] == ["physics"] and decision["learned"] == ["physics"]
    assert decision["tier"] == "B" and decision["chosen"] == ""                # a miss never raises the tier itself


def test_a_false_positive_demotes_the_agent_and_the_rating_undoes_it(services, tmp_path, monkeypatch):
    runner, fake, seen, chat = _chat(services, tmp_path, monkeypatch)
    harness_tests._spy(monkeypatch)
    _turn(runner, fake, chat, EXPLICIT, [answer(FROM_RESULT)])            # the first move (tier A, auto)
    message = next(m for m in reversed(services.conversations.list_messages(chat["id"]))
                   if m["role"] == "assistant" and m.get("content") == FROM_RESULT)
    gate_moves.on_feedback(services, None, message, "down")
    marks = gate_learning.store_for(services).marks(None)
    assert [(m["kind"], m["agent"]) for m in marks] == [(gate_learning.FALSE_POSITIVE, "mathematics")]
    other = services.conversations.create_conversation(model=claim_tests.MODEL)
    start = len(seen)
    _turn(runner, fake, other, EXPLICIT, [answer("Gli autovalori sono 1 e 3."), answer(FROM_RESULT)])
    assert all(m.get("role") != "tool" for m in _requests(seen, start)[0]["messages"])   # no first move now
    decision = _gate_decisions(runner, other)[0]
    assert decision["tier"] == "B" and decision["guards"] == ["user's false positive"]
    assert decision["demoted"] == ["mathematics"]
    gate_moves.on_feedback(services, None, message, None)                     # the rating is removed
    assert gate_learning.store_for(services).marks(None) == []


def test_marks_go_with_the_account(services):
    from engine.security.auth.account_cleanup import delete_account_and_data

    store = gate_learning.GateMarks(services.database)
    store.add("u1", "r1", gate_learning.MISS, "physics", ["caduta", "sasso"])
    store.add("u2", "r2", gate_learning.MISS, "physics", ["caduta", "sasso"])

    async def nothing(*args, **kwargs):
        return None

    stub = SimpleNamespace(settings=services.settings, database=services.database,
                           kernels=SimpleNamespace(reset=nothing), knowledge=SimpleNamespace(list_sources=lambda u: []),
                           files=services.files, conversations=services.conversations, checkpoints=None,
                           users=SimpleNamespace(delete=lambda u: True), personas=None, output_styles=None,
                           saved_prompts=None, artifacts=None)
    asyncio.run(delete_account_and_data(stub, SimpleNamespace(stop_and_wait=nothing), "u1"))
    assert store.marks("u1") == [] and [m["agent"] for m in store.marks("u2")] == ["physics"]


# --------------------------------------------------------------------------- #
# The optional tie-break
# --------------------------------------------------------------------------- #

def _fake_loop(services, model_name="m", answer_text="mathematics"):
    calls = []

    async def chat(model, messages, tools=None, think=None, options=None, **kwargs):
        calls.append({"model": model, "messages": messages, "tools": tools, "options": options})
        return {"content": answer_text}

    async def prompt_parts():
        return SimpleNamespace(stable="sys", dynamic="note")

    async def step_messages(parts, note):
        return {"num_ctx": 4096}, [{"role": "system", "content": "sys"}, {"role": "user", "content": "req"}]

    services.ollama.chat = chat
    record = gate.GateRecord(candidates=[_offer("mathematics", on_demand.R_TRIGGER), _offer("physics", "trigger")],
                             tier="B")
    ctx = SimpleNamespace(delegation=SimpleNamespace(gate=record, recorder=None), delegation_depth=0, plan_mode=False,
                          interactive=True, restricted=False, user_updates=None, conversation_id="c")
    loop = SimpleNamespace(_services=services, _config=SimpleNamespace(model=SimpleNamespace(name=model_name),
                                                                       stream_to_user=True),
                           _ctx=ctx, _tools={"delegate_task": object()}, harness_call=None, _harness_delegated=False,
                           intent_autonomous=False, echo_request="req", _prompt_parts=prompt_parts,
                           _step_messages=step_messages, _turn_note_for=lambda parts: parts.dynamic,
                           _trace=SimpleNamespace(event=lambda *a, **k: None))
    return loop, record, calls


def test_tie_break_only_when_on_fast_and_two_or_three_candidates(services, monkeypatch):
    services.settings.agent.gate_tie_break = "on"
    services.settings.agent.harness_delegation = "auto"
    services.settings.agent.gate_auto_delegate = False
    loop, record, calls = _fake_loop(services)
    asyncio.run(gate.open_turn(loop))                                          # unmeasured model: not fast
    assert calls == [] and loop.harness_call is None and "tie-break: model not fast" in record.guards

    async def fast(services_, name):
        return True
    monkeypatch.setattr(gate_moves, "model_is_fast", fast)
    loop, record, calls = _fake_loop(services)
    asyncio.run(gate.open_turn(loop))
    assert len(calls) == 1 and calls[0]["tools"] is None and calls[0]["options"]["num_predict"] == gate_moves.TIE_BREAK_TOKENS
    assert calls[0]["messages"][:2] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "req"}]
    assert "exact name only" in calls[0]["messages"][-1]["content"]
    assert loop.harness_call["arguments"]["agent"] == "mathematics" and record.tier == "A"
    loop, record, calls = _fake_loop(services, answer_text="none of them")
    asyncio.run(gate.open_turn(loop))
    assert loop.harness_call is None and record.tier == "B"
    services.settings.agent.gate_tie_break = "off"
    loop, record, calls = _fake_loop(services)
    asyncio.run(gate.open_turn(loop))
    assert calls == [] and loop.harness_call is None                           # off (the default): never
    assert gate.tie_break_mode(SimpleNamespace(agent=SimpleNamespace(gate_tie_break=True))) == "on"
    assert gate.tie_break_mode(SimpleNamespace(agent=SimpleNamespace())) == "off"
