"""
PC-2.1, the cloud step of a coding turn (engine/agents/strategy/cloud_step/step.py, outbound.py) at the step boundary
of a stand-in agent loop, with the app's real remote backend (engine/llm/backends/openai_compatible, the gate and the
watch of remote_gate.backend_hooks) in front of FAKE Anthropic and OpenAI-compatible servers (httpx MockTransport: no
network, no real cloud call):

  - the cloud is the LAST step: never while a local step is ahead, only once the local model the chain handed over to
    (or the only one, when no bigger local model was there) is stuck as well;
  - the owner approves first (the dialog shows the masked payload, the price and today's spend); then every request
    of the step leaves masked (secrets, the home folder as ~), its reported usage is counted and priced, added to
    data/cloud_spend.json, shown on a card, logged in data/expert_calls.jsonl and on the answer's badge; a request to
    any other remote model passes unchanged; a call over the budget is refused before anything is sent;
  - it hands back to the local model after cloud_max_steps, or when the budget could not pay one more call;
  - skipped, and the turn says why: never leaves this computer, no price, no budget, the budget used up, not
    approved; a network user's turn never reaches it; off, nothing at all happens.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from engine.agents.loop import remote_gate
from engine.agents.loop.remote_gate import RemoteModelRefused
from engine.agents.strategy.cloud_step import ledger
from engine.agents.strategy.cloud_step import step as cs
from engine.coding.assist.escalation import EscalationState
from engine.core.settings import RemoteModelsSettings
from engine.llm.backends.openai_compatible import attach_remote_models
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency import warm_state
from engine.tools.framework.base import ToolContext
from tests.unit.llm.backends.test_anthropic_provider import FakeAnthropic, text_answer
from tests.unit.llm.backends.test_openai_compatible import USAGE, FakeServer, delta, sse

CLAUDE, GPT = "claude-x@anthropic", "gpt-y@work"
KEY = "sk-provider-key-0123456789"
SECRET = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"
TODAY = "2026-12-09"
LOCAL = ModelInfo(name="qwen3-coder:30b", source="ollama", capabilities=["tools"])
HOME = str(Path.home())


class Loop:
    """The members of AgentLoop the cloud step uses."""

    def __init__(self, services, context, model=LOCAL):
        self._services, self._ctx = services, context
        self._config = SimpleNamespace(model=model, stream_to_user=True)
        self.attempts = SimpleNamespace(resets=0)
        self.verification = SimpleNamespace(fix_rounds=0)
        self._steps_without_progress = 0
        self.notes, self.switched, self.adopted, self.events, self.decisions = [], [], [], [], []
        self._trace = SimpleNamespace(event=lambda kind, text, problem=True: self.events.append((kind, text)))
        self.task_recorder = SimpleNamespace(decision=lambda kind, text, **fields: self.decisions.append(
            (kind, text, fields)))
        self._last_request = ([{"role": "system", "content": "You are a coding agent."},
                               {"role": "user", "content": f"Fix {HOME}/shop/app.py; the token is {SECRET}."}],
                              {"num_ctx": 32768})

    async def switch_model(self, target, reason):
        self.switched.append((target.name, reason))
        self._config.model = target

    def _adopt_model(self, target):
        self.adopted.append(target.name)
        self._config.model = target

    def add_note(self, text):
        self.notes.append(text)


def assist(services, escalated_to="", declined=(), size="medium"):
    used = []
    state = EscalationState(profile=SimpleNamespace(size_class=size), enabled=True, escalated_to=escalated_to,
                            declined=list(declined))
    return SimpleNamespace(settings=services.settings.agent, escalation=state, use_model=lambda m: used.append(m.name),
                           used=used)


@pytest.fixture()
def cloud(services, monkeypatch):
    """The cloud step switched on in front of the fake servers; the owner's answers in `cloud.answers`."""
    agent = services.settings.agent
    agent.escalation_cloud, agent.escalation_models = "on", [LOCAL.name, CLAUDE]
    agent.cloud_prices = {"claude-*@anthropic": [3, 15], "gpt-*@work": [1.25, 10]}
    agent.cloud_daily_budget = 1.0
    services.settings.remote_models = RemoteModelsSettings(enabled=True, anthropic=True, endpoints={
        "work": {"models": ["gpt-y"], "list_models": False, "context_window": 131072}})
    anthropic, openai = FakeAnthropic(), FakeServer()

    def handler(request):
        return (anthropic if "anthropic" in request.url.host else openai).handler(request)

    def credentials(name):
        return ("https://api.example.test/v1" if name == "work" else "", KEY)

    backend = attach_remote_models(services, credentials=credentials, transport=httpx.MockTransport(handler),
                                   **remote_gate.backend_hooks())
    services.remote_models = backend
    asked, answers = [], {"cloud_step": True}

    async def request(conversation_id, tool_name, arguments, summary, emit, **kwargs):
        asked.append({"tool": tool_name, "arguments": arguments, "summary": str(summary), **kwargs})
        return answers.get(tool_name, True)

    services.permissions.request = request
    tracker = SimpleNamespace(turn_extra={})
    from engine.agents.runs import activity

    monkeypatch.setattr(activity, "current", lambda: tracker)
    monkeypatch.setattr(ledger, "today", lambda: TODAY)
    chat = services.conversations.create_conversation()["id"]
    shown = []

    async def emit(event):
        shown.append(event)

    context = ToolContext(conversation_id=chat, model_name=LOCAL.name, services=services, emit=emit, language="en")
    return SimpleNamespace(services=services, backend=backend, anthropic=anthropic, openai=openai, asked=asked,
                           answers=answers, badge=tracker.turn_extra, chat=chat, context=context, shown=shown,
                           data=Path(services.settings.paths.data_dir))


def statuses(cloud) -> list[str]:
    return [str(e.data["text"]) for e in cloud.shown if e.type == "status"]


def cards(cloud) -> list[dict]:
    return [e.data["file"] for e in cloud.shown if e.type == "attachment"]


async def boundary(loop, session):
    remote_gate.bind(loop._ctx)
    await cs.after_step(loop, session)


async def step_call(cloud, model, messages, stream=True, main=True):
    """One request of the turn as the agent loop sends it (the turn bound, a main step)."""
    remote_gate.bind(cloud.context)
    token = warm_state._conversation.set(cloud.chat)
    main_token = warm_state.enter_main_call() if main else None
    try:
        if stream:
            return [chunk async for chunk in cloud.backend.chat_stream(model, messages)]
        return await cloud.backend.chat(model, messages)
    finally:
        warm_state.exit_main_call(main_token)
        warm_state._conversation.reset(token)


# --------------------------------------------------------------------------- #
# The chain: local first, the cloud last
# --------------------------------------------------------------------------- #

def test_the_cloud_takes_over_only_after_the_local_hand_over_failed_too(cloud):
    loop, session = Loop(cloud.services, cloud.context), assist(cloud.services)
    loop.verification.fix_rounds = 5
    asyncio.run(boundary(loop, session))                        # a local step is still ahead: nothing
    assert loop.cloud_step.state == cs.IDLE and loop.switched == [] and cloud.asked == []
    session.escalation.escalated_to = LOCAL.name                # the chain handed over to the bigger local model
    asyncio.run(boundary(loop, session))                        # measured from here: the old failures do not count
    assert loop.cloud_step.state == cs.IDLE and loop.cloud_step.baseline == (0, 5)
    loop.verification.fix_rounds = 6
    asyncio.run(boundary(loop, session))
    assert loop.cloud_step.state == cs.IDLE
    loop.verification.fix_rounds = 7                            # failed twice on the local model of now
    asyncio.run(boundary(loop, session))
    step = loop.cloud_step
    assert step.state == cs.ACTIVE and loop.switched == [(CLAUDE, f"the verification failed 2 times (after "
                                                                  f"{LOCAL.name})")]
    assert loop.notes == [cs.CLOUD_NOTE] and session.used == [CLAUDE] and cloud.context._cloud_step is step
    request = cloud.asked[0]
    assert request["tool"] == cs.PERMISSION_TOOL and request["always_ask"] is True
    assert SECRET not in request["summary"] and HOME not in request["summary"] and "~/shop/app.py" in request["summary"]
    assert "3.0 / 15.0 USD per million" in request["summary"] and "today 0.00 of 1.00 USD spent" in request["summary"]
    assert request["arguments"]["model"] == CLAUDE and request["arguments"]["budget"] == 1.0
    assert statuses(cloud)[-1].startswith(f"This turn now uses the cloud model {CLAUDE}: the verification failed 2 "
                                          f"times · after the local model {LOCAL.name}.")
    badge = cloud.badge[cs.TURN_PART]
    assert badge["state"] == cs.ACTIVE and badge["why"] == {"code": "verification", "count": 2, "after": LOCAL.name}
    assert badge["local_model"] == LOCAL.name and badge["budget"] == 1.0 and badge["currency"] == "USD"
    assert loop.decisions[0][0] == "cloud_step" and loop.events[0][0] == "cloud_step"


def test_without_a_bigger_local_model_the_stuck_model_goes_straight_to_the_cloud(cloud):
    loop, session = Loop(cloud.services, cloud.context), assist(cloud.services, declined=["no model fits"])
    loop._steps_without_progress = 3
    asyncio.run(boundary(loop, session))
    assert loop.cloud_step.state == cs.IDLE
    loop._steps_without_progress = 4
    asyncio.run(boundary(loop, session))
    assert loop.cloud_step.state == cs.ACTIVE and loop.cloud_step.why == {"code": "stalled", "count": 4}
    large = Loop(cloud.services, cloud.context)
    large.attempts.resets = 1                                    # a large model never escalates locally
    asyncio.run(boundary(large, assist(cloud.services, size="large")))
    assert large.cloud_step.state == cs.ACTIVE
    assert large.cloud_step.reason == "a strategy reset did not solve the problem"


def test_off_or_without_a_remote_last_entry_nothing_happens(cloud):
    agent = cloud.services.settings.agent
    for escalation_cloud, chain in (("off", [LOCAL.name, CLAUDE]), ("on", [CLAUDE, LOCAL.name]), ("on", [])):
        agent.escalation_cloud, agent.escalation_models = escalation_cloud, chain
        loop = Loop(cloud.services, cloud.context)
        loop.attempts.resets = 3
        asyncio.run(boundary(loop, assist(cloud.services, declined=["none"])))
        assert not hasattr(loop, "cloud_step") and loop.switched == []
    agent.escalation_cloud, agent.escalation_models = "on", [LOCAL.name, CLAUDE]
    agent.escalation = "off"
    loop = Loop(cloud.services, cloud.context)
    loop.attempts.resets = 3
    asyncio.run(boundary(loop, assist(cloud.services, declined=["none"])))
    assert loop.cloud_step.state == cs.IDLE and loop.switched == []
    sub_agent = Loop(cloud.services, cloud.context)
    sub_agent._config.stream_to_user = False
    asyncio.run(boundary(sub_agent, assist(cloud.services, declined=["none"])))
    assert not hasattr(sub_agent, "cloud_step")
    assert cloud.anthropic.bodies() == [] and not (cloud.data / ledger.FILE).exists()


# --------------------------------------------------------------------------- #
# The calls of the step
# --------------------------------------------------------------------------- #

def active_step(cloud, model=CLAUDE):
    cloud.services.settings.agent.escalation_models = [LOCAL.name, model]
    loop, session = Loop(cloud.services, cloud.context), assist(cloud.services, declined=["none"])
    loop.attempts.resets = 1
    asyncio.run(boundary(loop, session))
    assert loop.cloud_step.state == cs.ACTIVE
    return loop, session


def test_every_call_is_masked_counted_priced_shown_and_logged(cloud):
    loop, session = active_step(cloud)
    messages = [{"role": "system", "content": "You are a coding agent."},
                {"role": "user", "content": f"Fix {HOME}/shop/app.py; the token is {SECRET}."}]
    chunks = asyncio.run(step_call(cloud, CLAUDE, messages))
    sent = json.dumps(cloud.anthropic.bodies()[0])
    assert SECRET not in sent and HOME not in sent and "~/shop/app.py" in sent
    final = chunks[-1]
    assert final["remote"] is True and final["cloud_step"] is True and final["cloud_currency"] == "USD"
    assert final["cloud_cost"] == pytest.approx(120 * 3 / 1e6 + 7 * 15 / 1e6)      # the provider's usage x the price
    day = ledger.day(cloud.data)
    assert (day["calls"], day["turns"], day["input_tokens"], day["output_tokens"]) == (1, 1, 120, 7)
    assert day["spent"] == pytest.approx(0.000465) and day["estimated_calls"] == 0
    card = cards(cloud)[-1]
    assert card["role"] == "cloud_step" and card["model"] == CLAUDE and card["whole_request"] is True
    assert card["cost"] == pytest.approx(0.000465) and card["input_tokens"] == 120 and card["main_step"] is True
    assert SECRET not in json.dumps(card) and card["secrets_masked"] >= 1
    follow = messages + [{"role": "assistant", "content": "Reading it."}, {"role": "user", "content": "Go on."}]
    asyncio.run(step_call(cloud, CLAUDE, follow))
    second = cards(cloud)[-1]
    assert second["whole_request"] is False and [m["content"] for m in second["messages"]] == ["Reading it.", "Go on."]
    logged = [json.loads(line) for line in (cloud.data / "expert_calls.jsonl").read_text().splitlines()]
    assert [row["role"] for row in logged] == ["cloud_step", "cloud_step"]
    assert all(row["conversation_id"] == cloud.chat for row in logged) and SECRET not in json.dumps(logged)
    badge = cloud.badge[cs.TURN_PART]
    assert (badge["calls"], badge["steps"], badge["input_tokens"], badge["output_tokens"]) == (2, 2, 240, 14)
    assert badge["cost"] == pytest.approx(0.00093) and badge["spent_today"] == pytest.approx(0.00093)
    assert badge["estimated"] is False
    # another remote model of the same turn (not the step's): unchanged, not counted, still marked remote
    other = asyncio.run(step_call(cloud, "claude-other@anthropic", messages))
    assert SECRET in json.dumps(cloud.anthropic.bodies()[-1]) and "cloud_cost" not in other[-1]
    assert other[-1]["remote"] is True and ledger.day(cloud.data)["calls"] == 2


def test_an_openai_compatible_step_streamed_and_whole(cloud):
    cloud.openai.responses = [sse(delta("Looking."), delta(finish="stop"), USAGE),
                              httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}],
                                                        "usage": {"prompt_tokens": 300, "completion_tokens": 20}}),
                              sse(delta("No usage reported."), delta(finish="stop"))]
    active_step(cloud, GPT)
    messages = [{"role": "user", "content": f"token {SECRET}"}]
    final = asyncio.run(step_call(cloud, GPT, messages))[-1]
    assert final["remote"] and final["cloud_cost"] == pytest.approx(812 * 1.25 / 1e6 + 34 * 10 / 1e6)
    assert SECRET not in json.dumps(cloud.openai.bodies()[0])
    message = asyncio.run(step_call(cloud, GPT, messages, stream=False, main=False))
    assert message["content"] == "ok"
    whole = cards(cloud)[-1]
    assert whole["main_step"] is False and whole["input_tokens"] == 300 and whole["output_tokens"] == 20
    asyncio.run(step_call(cloud, GPT, messages))
    guessed = cards(cloud)[-1]                                   # no usage reported: the most it could have cost
    assert guessed["estimated"] is True and guessed["output_tokens"] == 4096
    assert guessed["cost"] >= 4096 * 10 / 1e6 and cloud.badge[cs.TURN_PART]["estimated"] is True
    assert ledger.day(cloud.data)["estimated_calls"] == 1


def test_a_call_that_could_go_over_the_budget_is_never_sent(cloud):
    loop, session = active_step(cloud)
    cloud.services.settings.agent.cloud_daily_budget = 0.05
    loop.cloud_step.budget = 0.05
    ledger.add(cloud.data, model=CLAUDE, currency="USD", input_tokens=1, output_tokens=1, cost=0.0)
    big = [{"role": "user", "content": "x " * 40000}]            # ~0.06 USD of input alone at 3 USD per million
    with pytest.raises(RemoteModelRefused) as refused:
        asyncio.run(step_call(cloud, CLAUDE, big))
    assert "could go over today's budget (0.00 of 0.05 USD used)" in str(refused.value)
    assert cloud.anthropic.bodies() == [] and ledger.day(cloud.data)["calls"] == 1


def test_a_failed_call_is_counted_with_its_estimated_input(cloud):
    active_step(cloud)
    cloud.anthropic.answers = [httpx.Response(500, json={"error": {"message": "overloaded"}})]
    with pytest.raises(Exception):
        asyncio.run(step_call(cloud, CLAUDE, [{"role": "user", "content": "Fix it."}]))
    card = cards(cloud)[-1]
    assert card["error"] and card["estimated"] is True and card["output_tokens"] == 0 and card["input_tokens"] > 0
    assert ledger.day(cloud.data)["calls"] == 1


# --------------------------------------------------------------------------- #
# Back to the local model
# --------------------------------------------------------------------------- #

def test_it_hands_back_after_its_steps_or_before_the_budget_runs_out(cloud):
    cloud.services.settings.agent.cloud_max_steps = 2
    loop, session = active_step(cloud)
    for _ in range(2):
        asyncio.run(step_call(cloud, CLAUDE, [{"role": "user", "content": "Fix it."}]))
        asyncio.run(boundary(loop, session))
    step = loop.cloud_step
    assert step.state == cs.ENDED and step.outcome == cs.MAX_STEPS and loop.adopted == [LOCAL.name]
    assert session.used[-1] == LOCAL.name and loop.notes[-1].startswith(f"[The cloud model {CLAUDE} stopped here")
    assert statuses(cloud)[-1] == f"The cloud step used its 2 steps: the local model {LOCAL.name} goes on."
    assert cloud.badge[cs.TURN_PART]["state"] == cs.ENDED and cloud.badge[cs.TURN_PART]["outcome"] == cs.MAX_STEPS
    asyncio.run(boundary(loop, session))                         # once ended, the turn stays local
    assert loop.adopted == [LOCAL.name] and len(loop.switched) == 1
    unchanged = asyncio.run(step_call(cloud, CLAUDE, [{"role": "user", "content": SECRET}]))
    assert "cloud_cost" not in unchanged[-1]                     # the step's model is not watched any more

    cloud.services.settings.agent.cloud_max_steps = 12
    ledger.path_of(cloud.data).unlink()
    loop, session = active_step(cloud)
    asyncio.run(step_call(cloud, CLAUDE, [{"role": "user", "content": "Fix it."}]))
    ledger.add(cloud.data, model=CLAUDE, currency="USD", input_tokens=1, output_tokens=1, cost=0.99)
    asyncio.run(boundary(loop, session))
    assert loop.cloud_step.state == cs.ENDED and loop.cloud_step.outcome == cs.BUDGET
    assert statuses(cloud)[-1].startswith("Today's cloud budget is used up (0.99 of 1.00 USD)")


# --------------------------------------------------------------------------- #
# Skipped, and the turn says why
# --------------------------------------------------------------------------- #

def skipped(cloud, **agent_values):
    for name, value in agent_values.items():
        setattr(cloud.services.settings.agent, name, value)
    loop = Loop(cloud.services, cloud.context)
    loop.attempts.resets = 1
    asyncio.run(boundary(loop, assist(cloud.services, declined=["none"])))
    return loop


def test_never_leaves_wins_over_everything_and_the_turn_says_why(cloud):
    project = cloud.services.projects.create(None, "Clinic")
    cloud.services.projects.update(project["id"], never_leaves=True)
    chat = cloud.services.conversations.create_conversation(project_id=project["id"])["id"]
    cloud.context.conversation_id = chat
    loop = skipped(cloud, cloud_approval="auto")
    step = loop.cloud_step
    assert step.state == cs.SKIPPED and step.outcome == cs.NEVER_LEAVES and step.where == "Clinic"
    assert statuses(cloud)[-1] == "Cloud step skipped: this chat never leaves this computer (set by Clinic)."
    badge = cloud.badge[cs.TURN_PART]
    assert badge["state"] == cs.SKIPPED and badge["outcome"] == "never_leaves" and badge["where"] == "Clinic"
    assert loop.switched == [] and cloud.asked == [] and cloud.anthropic.bodies() == []
    logged = json.loads((cloud.data / "expert_calls.jsonl").read_text().splitlines()[-1])
    assert logged["refused"] == "never_leaves" and logged["chars_sent"] == 0 and logged["where"] == "Clinic"
    asyncio.run(boundary(loop, assist(cloud.services, declined=["none"])))
    assert len(statuses(cloud)) == 1                             # said once: the step stays skipped for the turn


@pytest.mark.parametrize("values, code, text", [
    ({"cloud_prices": {}}, cs.NO_PRICE, f"Cloud step skipped: no price is declared for {CLAUDE}"),
    ({"cloud_daily_budget": 0}, cs.NO_BUDGET, "Cloud step skipped: no daily cloud budget is set"),
    ({"cloud_daily_budget": 0.0001}, cs.BUDGET, "Cloud step skipped: what is left of today's cloud budget (0.00 USD)"),
    ({"escalation_models": [LOCAL.name, "claude-x@nowhere"]}, cs.NOT_SET_UP, "Cloud step skipped: claude-x@nowhere"),
])
def test_without_a_price_a_budget_or_a_setup_the_step_is_skipped(cloud, values, code, text):
    loop = skipped(cloud, **values)
    assert loop.cloud_step.outcome == code and loop.switched == [] and cloud.asked == []
    assert statuses(cloud)[-1].startswith(text)


def test_a_used_up_budget_or_a_denial_keeps_the_turn_local(cloud):
    ledger.add(cloud.data, model=CLAUDE, currency="USD", input_tokens=1, output_tokens=1, cost=1.0)
    loop = skipped(cloud)
    assert loop.cloud_step.outcome == cs.BUDGET
    assert statuses(cloud)[-1] == "Cloud step skipped: today's cloud budget is used up (1.00 of 1.00 USD)."
    ledger.path_of(cloud.data).unlink()
    cloud.answers["cloud_step"] = False
    loop = skipped(cloud)
    assert loop.cloud_step.outcome == cs.NOT_APPROVED and loop.switched == [] and len(cloud.asked) == 1
    assert statuses(cloud)[-1] == "Cloud step not approved: the turn goes on with the local model."
    assert cloud.anthropic.bodies() == []


def test_a_network_users_turn_never_reaches_the_cloud(cloud):
    user = cloud.services.users.register("net_user_c", "a long password 1", role="user")
    cloud.context.user_id = user["id"]
    loop = skipped(cloud)
    assert loop.cloud_step.outcome == cs.NOT_OWNER and loop.switched == [] and cloud.asked == []
    assert statuses(cloud) == [] and cs.TURN_PART not in cloud.badge     # nothing told or shown to that user


def test_a_confidential_chat_always_asks_and_the_approval_covers_the_gate(cloud):
    from engine.security.privacy.sensitive import LEGAL, mark_sensitive

    mark_sensitive(cloud.context, LEGAL)
    loop = skipped(cloud, cloud_approval="auto")
    assert loop.cloud_step.state == cs.ACTIVE and len(cloud.asked) == 1      # auto, but confidential: asked
    assert cloud.asked[0]["arguments"]["sensitive"] == [LEGAL] and cloud.asked[0]["warning"]
    asyncio.run(step_call(cloud, CLAUDE, [{"role": "user", "content": "Mr John Smith, born 1970-01-02, IBAN x."}]))
    assert len(cloud.asked) == 1 and len(cloud.anthropic.bodies()) == 1     # the gate did not ask again
