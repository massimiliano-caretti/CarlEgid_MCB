"""
DESK-12: the roles' seams on the REAL desktop path (DESK-11's planner: plan_turn.Relay -> plan_run.Runner ->
plan_desktop.DesktopDriver -> the chat's desktop session, the gate, the journal) on demo.py's in-memory fixture, and
the voice's decision (voice_control.VoiceChat). Every advisor is a plain async function: what is tested here is where
each role is asked and that its answer can only make the rules stricter; with none (the default) the plan's steps and
statuses are those of DESK-11.

  decide   the risk raised to the owner's trusted card (the scripted owner approves it); "done" vetoed
  motor    two "Send" buttons: the rules stop the plan with the question; the motor model picks the second one,
           found again by its exact identity before the input
  verify   a click nothing confirmed: the verify model denies its effect, the plan halts to re-plan; a step with its
           own -> change is never asked
  speech   a heard first word respelled into a scroll by the model, run as an instant command
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import demo, roles
from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_plan_bench  # noqa: E402


class TwoSends(demo.FixtureApp):
    """demo.py's app with a second "Send" (another panel) and a "Refresh" button that changes nothing."""

    def __init__(self):
        super().__init__()
        self.nodes.append({"path": [0, 0, 1], "role": "panel", "name": "", "bounds": [0, 200, 400, 100]})
        self.nodes.append({"path": [0, 0, 1, 0], "role": "push button", "name": "Send", "bounds": [8, 210, 80, 30],
                           "actions": ["click"]})
        self.nodes.append({"path": [0, 0, 0, 4], "role": "push button", "name": "Refresh", "bounds": [184, 50, 80, 30],
                           "actions": ["click"]})
        self.second = 0

    def node(self, path):
        return next((node for node in self.nodes if node["path"] == list(path)), None)


class Reader(demo.FixtureReader):
    def call(self, request: dict) -> dict:
        if request.get("op") == "act" and request.get("path") == [0, 0, 1, 0]:
            self.app.inputs += 1
            self.app.second += 1
            return {"ok": True}
        if request.get("op") == "act" and request.get("name") == "Refresh":
            self.app.inputs += 1
            return {"ok": True}
        return super().call(request)


@pytest.fixture
def desk_env(monkeypatch):
    from engine.tools.desktop import chat_desktop, chat_mode, targets
    from engine.tools.desktop import session as desk

    folder = Path(tempfile.mkdtemp(prefix="carlegid_roles_seams_"))
    app = TwoSends()
    reader = Reader(app)
    monkeypatch.setattr(targets, "shared", lambda: demo._resolver(reader))
    monkeypatch.setattr(chat_desktop, "ENV", {"DISPLAY": ":carlegid-roles-test"})
    chosen = {"advisors": roles.RULES_ONLY}
    monkeypatch.setattr(roles, "advisors", lambda settings: chosen["advisors"])
    cards: list[str] = []

    async def plan(lines: list[str], advisors: roles.Advisors = roles.RULES_ONLY, mode: str = "background"):
        from engine.tools.desktop import plan_run, plan_turn

        chosen["advisors"] = advisors
        context = desktop_plan_bench._context(folder, f"roles-{len(cards)}-{len(lines)}-{id(advisors)}")
        permissions = context.services.permissions
        approve = permissions.confirm_destructive

        async def counted(chat_id, tool, arguments, summary, preview, emit):
            cards.append(summary)                          # the scripted owner approves the trusted card
            return await approve(chat_id, tool, arguments, summary, preview, emit)

        permissions.confirm_destructive = counted
        desk.set_chat(context.conversation_id, True)
        chat_mode.set_mode(context.conversation_id, mode, context.services.settings.desktop_agent)
        relay = plan_turn.Relay(context, plan_run.TurnPlan())
        for line in ["```desk", *lines, "```"]:
            relay.feed(line + "\n")
        run = await relay.finish()
        desk.stop_all("test")
        desk._LEASES.clear()
        return run

    yield app, plan, cards
    shutil.rmtree(folder, ignore_errors=True)


def statuses(run) -> list[tuple[str, str]]:
    return [(result.step.words(), result.status) for result in run.results]


def test_with_no_role_model_two_targets_stop_the_plan_with_the_question(desk_env):
    app, plan, cards = desk_env
    run = asyncio.run(plan(['click "Refresh"', 'click "Send" -> "Sent: 1"', "done"]))
    assert run.halt == "replan" and "Several targets match \"Send\"" in run.reason
    assert app.sent == 0 and app.second == 0


def test_the_motor_model_picks_one_of_the_candidates_and_it_runs_through_the_gate(desk_env):
    app, plan, cards = desk_env
    asked = []

    async def target(words, goal, candidates):
        asked.append(candidates)
        return 1

    run = asyncio.run(plan(['click "Send"'], roles.Advisors(target=target)))
    assert len(asked) == 1 and len(asked[0]) == 2 and all("Send" in item for item in asked[0])
    # the second one, found again by its exact identity, after the owner's card (Send is send-like: with no witness
    # of it and no -> change its outcome stays "uncertain" for the owner, as DESK-11 decides)
    assert len(cards) == 1 and app.second == 1 and app.sent == 0 and run.results[0].status == "uncertain"


def test_the_decide_model_raises_a_plain_click_to_the_owners_card(desk_env):
    app, plan, cards = desk_env

    async def risk(action, decision, goal):
        from dataclasses import replace

        from engine.tools.desktop import gate
        return replace(decision, verdict=gate.CONFIRM, reasons=decision.reasons + ("the model: risky",))

    plain = asyncio.run(plan(['click "Refresh"']))
    assert statuses(plain) == [('click "Refresh"', "done")] and app.inputs == 1 and cards == []
    raised = asyncio.run(plan(['click "Refresh"'], roles.Advisors(risk=risk)))
    assert statuses(raised) == [('click "Refresh"', "done")] and app.inputs == 2 and len(cards) == 1


def test_the_decide_model_may_veto_done_but_never_make_it(desk_env):
    _app, plan, _cards = desk_env
    lines = ['type "fattura" into "Search"', 'expect "Search" = "fattura"', "done"]
    assert asyncio.run(plan(lines)).end == "done"

    async def veto(goal, evidence, texts):
        return False, "the model: not done"

    vetoed = asyncio.run(plan(lines, roles.Advisors(done=veto)))
    assert vetoed.end == "unverified" and vetoed.evidence.startswith("the model: not done")

    async def agree(goal, evidence, texts):
        raise AssertionError("never asked without the rules' evidence")

    assert asyncio.run(plan(['type "x" into "Search"', "done"], roles.Advisors(done=agree))).end == "unverified"


def test_the_verify_model_may_deny_an_unconfirmed_effect_and_the_plan_halts(desk_env):
    app, plan, cards = desk_env
    asked = []

    async def deny(words, appeared, went):
        asked.append(words)
        return False, "the verify role's model saw no effect (nothing changed)"

    run = asyncio.run(plan(['click "Refresh"', 'type "x" into "Search"'], roles.Advisors(step=deny)))
    assert asked == ['click "Refresh"'] and run.halt == "replan"
    assert statuses(run)[0] == ('click "Refresh"', "failed") and app.search == ""          # nothing after it ran


def test_a_step_with_its_own_change_or_a_verified_typing_never_asks_the_verify_model(desk_env):
    _app, plan, _cards = desk_env
    asked = []

    async def deny(words, appeared, went):
        asked.append(words)
        return False, "no"

    run = asyncio.run(plan(['type "x" into "Search"', 'click "Refresh" -> "x"'], roles.Advisors(step=deny)))
    assert asked == [] and [status for _w, status in statuses(run)] == ["done", "done"]


def test_guide_and_simulation_never_ask_the_models_to_act(desk_env):
    app, plan, cards = desk_env
    asked = []

    async def deny(words, appeared, went):
        asked.append(words)
        return False, "no"

    for mode in ("guide", "simulation"):
        run = asyncio.run(plan(['click "Refresh"'], roles.Advisors(step=deny), mode=mode))
        assert run.results[0].status in ("guided", "simulated")
    assert asked == [] and app.inputs == 0


def test_the_voice_asks_the_speech_model_and_runs_its_respelling_as_an_instant_command(monkeypatch):
    from engine.tools.desktop import voice_control

    async def respell(first, rest):
        return "scorri"

    async def emit(_event):
        return None

    section = SimpleNamespace(enabled=True, voice=True, role_models=False)
    chat = voice_control.VoiceChat(SimpleNamespace(desktop_agent=section), None, "roles-voice", emit)
    assert chat.advisors is roles.RULES_ONLY
    plain = asyncio.run(chat.decide("corri in basso"))
    assert (plain.kind, plain.instant) == ("goal", False)
    chat.advisors = roles.Advisors(speech=respell)
    spoken = asyncio.run(chat.decide("corri in basso"))
    assert (spoken.kind, spoken.text, spoken.instant) == ("goal", "scorri in basso", True)
    assert asyncio.run(chat.decide("fermati")).kind == "stop"                   # the stop word is never asked


def test_an_instant_command_never_asks_a_role_model(tmp_path):
    """DESK-09's promise (no model call) holds with role models on: its steps say role_models=False."""
    from engine.tools.desktop import actions, modes
    from engine.tools.desktop import session as desk
    from engine.tools.desktop.gate import DesktopAction

    app = TwoSends()
    reader = Reader(app)
    resolver = demo._resolver(reader)
    asked = []

    async def risk(action, decision, goal):
        asked.append(action.kind)
        return decision

    async def one(session, executor, instant: bool):
        located = resolver.by_label("Refresh")

        async def observe():
            return desk.Observation(version=resolver.observe())

        async def plan(_observation):
            return desk.PlannedStep(DesktopAction("click", located.target), {"via": modes.VIA_ELEMENT},
                                    "click Refresh", located.identity)

        async def execute(_step):
            outcome = await executor.element_click(located)
            return desk.Execution(outcome.ok, outcome.consequence)

        async def verify(_step, execution):
            return desk.Verification(execution.ok, execution.detail)

        async def identify(_step):
            return resolver.again(located).identity

        phases = desk.StepPhases(observe, plan, execute, verify, identify=identify, role_models=not instant)
        return await session.run_step(session.owner, phases)

    async def scenario():
        settings = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0,
                                                                 confirm_seconds=30, watchdog_s=0, double_escape=False,
                                                                 direct_control=False),
                                   paths=SimpleNamespace(data_dir=tmp_path))
        desk.set_chat("roles-instant", True)
        scope = desk.SessionScope(frozenset({demo.APP}), frozenset({"click"}), 5, goal="refresh", mode="background")
        session = await desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, "roles-instant"), scope,
                                          env={"DISPLAY": ":carlegid-roles-instant"})
        session.advisors = roles.Advisors(risk=risk)
        executor = actions.Executor(mode="background", scope_apps=frozenset({demo.APP}), reader=reader,
                                    resolver=resolver)
        try:
            first = await one(session, executor, instant=True)
            second = await one(session, executor, instant=False)
        finally:
            session.end(desk.ENDED, "test")
            desk.set_chat("roles-instant", False)
        return first, second

    first, second = asyncio.run(scenario())
    assert (first.status, second.status) == ("done", "done") and asked == ["click"]          # only the model's step
