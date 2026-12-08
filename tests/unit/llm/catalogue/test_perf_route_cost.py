"""
Cost-aware routing and escalation (engine/llm/catalogue/route_cost.py, strategy_budget.TurnBudget.escalation).

  1. the judgement matrix (gain, cost ratio, unknowns change nothing);
  2. keep_resident: only for soft reasons, only when the fast model is loaded and the agent model cannot stay beside
     it, from the measured success and speeds; off = the router's choice;
  3. the escalation gate: the bigger model's predicted rest of the turn against the time left; off / unmeasured =
     as before; the loop hook records why.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from engine.agents.strategy import strategy_budget as S
from engine.llm.catalogue import model_tasks, route_cost

FAST, AGENT, MACHINE = "qwen3.5:4b", "qwen3-coder:30b", "test-machine"


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def isolated_stores(monkeypatch):
    monkeypatch.setattr("engine.llm.speeds.machine._MACHINE", [MACHINE])
    S.forget_stores()
    model_tasks.forget_stores()
    yield
    S.forget_stores()
    model_tasks.forget_stores()


def seed_speeds(services, model, prefill, gen, load_s=0.0):
    store = S.store_for(services)
    for _ in range(3):
        store.record_call(model, MACHINE, 4000, 4000 / prefill, 300, 300 / gen, new_prompt_tokens=4000, load_s=load_s)


def seed_tasks(services, model, ok, failed):
    store = model_tasks.store_for(services)
    for index in range(ok + failed):
        store.record(model, MACHINE, "coding", index < ok)


class Residency:
    def __init__(self, resident=FAST, coexist=False):
        self.resident, self.coexist = resident, coexist

    async def resident_model(self):
        return SimpleNamespace(name=self.resident) if self.resident else None

    async def is_resident(self, name):
        return name == self.resident

    async def can_coexist(self, names):
        return self.coexist


def services_for(tmp_path, **performance):
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path),
                               performance=SimpleNamespace(**{"cost_aware_routing": True, "route_min_success_gain": 0.10,
                                                              "route_max_cost_ratio": 4.0, "cold_prefill_stats": True,
                                                              "cost_aware_escalation": True, **performance}))
    return SimpleNamespace(settings=settings, residency=Residency())


# --------------------------------------------------------------------------- #
# 1. Judgement
# --------------------------------------------------------------------------- #

def test_judge_matrix():
    assert route_cost.judge(0.02, None, 0.10, 4.0) is True            # small gain: stay
    assert route_cost.judge(0.30, 2.0, 0.10, 4.0) is False             # clear gain, cost acceptable: switch
    assert route_cost.judge(None, 6.0, 0.10, 4.0) is True              # much slower, gain unknown: stay
    assert route_cost.judge(0.15, 6.0, 0.10, 4.0) is True              # much slower needs twice the gain
    assert route_cost.judge(0.25, 6.0, 0.10, 4.0) is False
    assert route_cost.judge(None, None, 0.10, 4.0) is False            # nothing measured: the router's choice
    assert route_cost.judge(None, 9.0, 0.10, 0.0) is False             # ratio check off


def test_success_rate_counts_only_measured_kinds():
    table = {"kinds": {"coding": {"measured": True, "ok": 6, "failed": 2},
                       "chat": {"measured": False, "ok": 1, "failed": 0}}}
    assert route_cost.success_rate(table) == 0.75
    assert route_cost.success_rate({"kinds": {}}) is None


# --------------------------------------------------------------------------- #
# 2. keep_resident
# --------------------------------------------------------------------------- #

def test_a_slow_agent_model_with_no_better_success_keeps_the_loaded_fast_model(tmp_path):
    services = services_for(tmp_path)
    # 4B ~300 tok/s reading, 30 writing; the agent model 200 reading, 2 writing, 12 s load: ~5x slower per turn
    seed_speeds(services, FAST, 300, 30)
    seed_speeds(services, AGENT, 200, 2, load_s=12)
    kept = run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT))
    assert kept is not None and kept.stay and kept.gain is None and kept.cost_ratio > 4
    # The traced speeds (30B: 4.3 tokens/s) are ~3x slower per turn: not enough alone, the measured gain decides
    S.forget_stores()
    seed_speeds(services, FAST, 300, 30)
    seed_speeds(services, AGENT, 200, 4.3, load_s=12)
    assert run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT)) is None
    seed_tasks(services, FAST, 38, 4)
    seed_tasks(services, AGENT, 7, 2)                                  # 0.78 vs 0.90: no gain
    assert run(route_cost.keep_resident(services, "detailed request", AGENT, FAST, AGENT)).gain < 0


def test_a_clear_gain_still_switches_and_other_reasons_are_untouched(tmp_path):
    services = services_for(tmp_path)
    seed_speeds(services, FAST, 300, 30)
    seed_speeds(services, AGENT, 280, 25, load_s=5)                    # about as fast
    seed_tasks(services, FAST, 4, 6)
    seed_tasks(services, AGENT, 9, 1)
    assert run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT)) is None
    for reason in ("attached files to process", "follow-up of a task in progress", "simple request"):
        assert run(route_cost.keep_resident(services, reason, AGENT, FAST, AGENT)) is None


def test_no_switch_cost_or_setting_off_changes_nothing(tmp_path):
    services = services_for(tmp_path)
    seed_speeds(services, FAST, 300, 30)
    seed_speeds(services, AGENT, 200, 4, load_s=12)
    services.residency = Residency(coexist=True)                      # both fit: no reload, nothing to weigh
    assert run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT)) is None
    services.residency = Residency(resident=AGENT)                    # the agent model is the loaded one
    assert run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT)) is None
    services.residency = Residency()
    services.settings.performance.cost_aware_routing = False
    assert run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT)) is None
    services.settings.performance.cost_aware_routing = True
    services.residency = None
    assert run(route_cost.keep_resident(services, "multi-step task", AGENT, FAST, AGENT)) is None


# --------------------------------------------------------------------------- #
# 3. Escalation
# --------------------------------------------------------------------------- #

def budget_for(services, budget_s=3600, elapsed=0.0):
    store = S.store_for(services)
    now = time.monotonic()
    return S.TurnBudget(store=store, model=FAST, machine=MACHINE, mode="auto", budget_s=budget_s,
                        budget_source="soft", started=now - elapsed, cold_prefill=True)


def test_escalation_skipped_when_the_bigger_model_cannot_finish_in_time(tmp_path):
    services = services_for(tmp_path)
    seed_speeds(services, AGENT, 200, 4.3, load_s=12)
    budget = budget_for(services, elapsed=2400)                        # 1200 s left
    reason = budget.escalation(AGENT, 16000, 20)
    assert reason.startswith(f"escalation to {AGENT} skipped") and budget.decisions[-1]["action"] == "skipped"
    assert budget_for(services, elapsed=0).escalation(AGENT, 2000, 2) == ""      # a short rest fits
    assert budget_for(services).escalation("unmeasured:70b", 16000, 20) == ""      # unknown: as before
    assert budget_for(services, budget_s=0).escalation(AGENT, 16000, 20) == ""      # no budget: as before


def test_the_loop_hook_asks_the_budget_and_respects_the_setting(tmp_path):
    from engine.coding.assist.loop_hooks import _worth_its_cost

    services = services_for(tmp_path)
    seed_speeds(services, AGENT, 200, 4.3, load_s=12)
    events = []
    loop = SimpleNamespace(_services=services, strategy_budget=budget_for(services, elapsed=3000),
                           _last_request=([{"role": "user", "content": "x " * 20000}], {}), _tools_tokens=lambda: 3000,
                           _config=SimpleNamespace(max_steps=30), steps=10,
                           _trace=SimpleNamespace(event=lambda kind, text, **k: events.append(kind)))
    target = SimpleNamespace(name=AGENT)
    assert _worth_its_cost(loop, target) is False and events == ["escalation_cost"]
    services.settings.performance.cost_aware_escalation = False
    assert _worth_its_cost(loop, target) is True
    services.settings.performance.cost_aware_escalation = True
    loop.strategy_budget = None
    assert _worth_its_cost(loop, target) is True


# --------------------------------------------------------------------------- #
# 4. ChatRunner routing glue
# --------------------------------------------------------------------------- #

def test_chat_runner_route_keeps_the_loaded_model_when_the_switch_is_not_worth_it(services, monkeypatch):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.llm.catalogue.model_router import RoutingDecision

    class Router:
        fast_model, agent_model = FAST, AGENT

        async def choose(self, *args):
            return RoutingDecision(AGENT, "multi-step task")

    async def get(name):
        return ModelInfo(name=name)

    async def list_models():
        return [ModelInfo(name=FAST), ModelInfo(name=AGENT)]

    services.models.get = get
    services.models.list_models = list_models
    services.router = Router()
    services.residency = Residency()
    seed_speeds(services, FAST, 300, 30)
    seed_speeds(services, AGENT, 200, 2, load_s=12)
    runner = ChatRunner(services)
    monkeypatch.setattr(runner, "_turn_profile", lambda request: SimpleNamespace(model=""))
    cid = services.conversations.create_conversation()["id"]

    def route():
        request = ChatTurnRequest(conversation_id=cid, message="write a script", model="auto")
        chosen, _, part = asyncio.run(runner._route(request, cid, "write a script"))
        return chosen, part

    chosen, part = route()
    assert chosen == FAST and "switching costs more" in str(part.get("reason"))
    services.settings.performance.cost_aware_routing = False
    assert route()[0] == AGENT                                         # off: the router's choice


def test_coding_turns_go_to_the_agent_model_from_the_first_step(services, monkeypatch):
    """router.coding_to_agent_model: a coding request skips the keyword / classifier routing (cost check still applies)."""
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.llm.catalogue.model_router import RoutingDecision

    class Router:
        fast_model, agent_model = FAST, AGENT

        async def choose(self, *args):
            return RoutingDecision(FAST, "simple request")

    async def get(name):
        return ModelInfo(name=name)

    async def list_models():
        return [ModelInfo(name=FAST), ModelInfo(name=AGENT)]

    services.models.get = get
    services.models.list_models = list_models
    services.router = Router()
    services.residency = Residency(coexist=True)               # no reload: nothing for the cost check to weigh
    # the owner's settings.local.yaml may name the fast model as the conversation model (the reason then reads
    # "simple request"): the test sets its own
    monkeypatch.setattr(services.settings.router, "conversation_model", "")
    runner = ChatRunner(services)
    monkeypatch.setattr(runner, "_turn_profile", lambda request: SimpleNamespace(model=""))
    cid = services.conversations.create_conversation()["id"]

    def route(text, project_open=False, model="auto"):
        request = ChatTurnRequest(conversation_id=cid, message=text, model=model)
        chosen, _, part = asyncio.run(runner._route(request, cid, text, project_open=project_open))
        return chosen, str(part.get("reason"))

    assert services.settings.router.coding_to_agent_model is True
    assert route("rename the variable", project_open=True) == (AGENT, "coding task")
    assert route("fix the bug in `parse()` of parser.py") == (AGENT, "coding task")
    talk = services.settings.router.conversation_model                         # a conversation: its own model
    assert route("what time is it?") == ((talk, "personal conversation") if talk else (FAST, "simple request"))
    assert route("fix parser.py", project_open=True, model=FAST)[0] == FAST    # a model pinned by the user wins
    services.residency = Residency()                                            # agent model cannot stay beside
    seed_speeds(services, FAST, 300, 30)
    seed_speeds(services, AGENT, 200, 2, load_s=12)
    chosen, reason = route("fix parser.py", project_open=True)
    assert chosen == FAST and "switching costs more" in reason                  # cost-aware routing still applies
    services.residency = Residency(coexist=True)
    services.settings.router.coding_to_agent_model = False
    assert route("fix parser.py", project_open=True) == (FAST, "simple request")   # off: as before
