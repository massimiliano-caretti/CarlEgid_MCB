"""
The four modes of the desktop agent, never an implicit escalation (engine/tools/desktop/modes.py, DESK-04): guide
sends nothing and runs only "point"; simulation plans and decides every step and executes none; background acts only
through an authorised program's accessibility and a step that would need the pointer or the keyboard ends "not
possible in background", never in direct control; direct needs its own opt-in and a desktop where the owner's input
can be told from the agent's (never native Wayland). The mode is part of the session (shown in describe()) and the
gate checks it on every step. The input counters stay at zero in guide and simulation across the whole frozen task
set (every step of eval/desktop/tasks.json through the executor).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import actions, gate, modes
from engine.tools.desktop import session as desk

ROOT = Path(__file__).resolve().parents[4]
TARGET = gate.Target(role="push button", name="Archive", app="fixture", window="Report")
FIELD = gate.Target(role="text", name="Search", app="fixture", window="Report", multiline=False)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    yield
    desk.stop_all("test end")
    desk._LEASES.clear()


def settings(tmp_path, direct=False):
    return SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0,
                                                         direct_control=direct),
                           paths=SimpleNamespace(data_dir=tmp_path))


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("mode, kind, via, app, refused", [
    ("guide", "click", "input", "fixture", "sends no input"),
    ("guide", "type", "element", "fixture", "sends no input"),
    ("guide", "point", "none", "fixture", ""),
    ("simulation", "click", "input", "fixture", ""),         # decided and shown; the session never executes it
    ("background", "click", "element", "fixture", ""),
    ("background", "type", "element", "fixture", ""),
    ("background", "click", "input", "fixture", "not possible in background"),
    ("background", "key", "element", "fixture", "not possible in background"),
    ("background", "drag", "element", "fixture", "not possible in background"),
    ("background", "click", "element", "mailer", "not possible in background"),   # not an authorised program
    ("background", "click", "element", "", "not possible in background"),
    ("direct", "drag", "input", "fixture", ""),
    ("turbo", "click", "input", "fixture", "unknown desktop mode")])
def test_what_each_mode_lets_through(mode, kind, via, app, refused):
    why = modes.refusal(mode, kind, via, app, {"fixture"})
    assert (refused in why) if refused else why == ""
    assert "direct control" not in why or "not switched to direct control" in why      # never offered as a way out


def test_the_gate_checks_the_mode_and_a_refusal_wins_over_everything():
    decision = gate.decide(gate.DesktopAction("click", TARGET), "auto", mode="guide")
    assert decision.verdict == gate.REFUSE and decision.risk == "mode" and not decision.full_access_applies
    background = gate.decide(gate.DesktopAction("click", TARGET), "auto", mode="background", via="input",
                             scope_apps={"fixture"})
    assert background.verdict == gate.REFUSE and "not possible in background" in background.reasons[0]
    assert gate.decide(gate.DesktopAction("click", TARGET), "ask", mode="background", via="element",
                       scope_apps={"fixture"}).verdict == gate.ASK
    assert gate.decide(gate.DesktopAction("click", TARGET), "ask").verdict == gate.ASK          # no mode: as before
    assert gate.decide(gate.DesktopAction("point", TARGET), "ask", mode="guide").verdict == gate.ASK


def test_direct_control_needs_its_opt_in_and_a_desktop_that_tells_the_owners_input():
    off = SimpleNamespace(direct_control=False)
    on = SimpleNamespace(direct_control=True)
    assert "is off" in modes.direct_refusal(off, {"DISPLAY": ":1"}, lambda: True)
    assert modes.direct_refusal(on, {"DISPLAY": ":1"}, lambda: True) == ""
    assert "XInput2" in modes.direct_refusal(on, {"DISPLAY": ":1"}, lambda: False)
    wayland = modes.direct_refusal(on, {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}, lambda: True)
    assert "Wayland" in wayland and "DESK-D2" in wayland
    assert "no graphical session" in modes.direct_refusal(on, {}, lambda: True)


# --------------------------------------------------------------------------- #
# Sessions in each mode
# --------------------------------------------------------------------------- #

def _phases(action, executed: list, via="input"):
    async def observe():
        return desk.Observation(1)

    async def plan(_observation):
        return desk.PlannedStep(action, {"via": via}, f"{action.kind} {action.target.name}")

    async def execute(_step):
        executed.append(action.kind)
        return desk.Execution(True)

    async def verify(_step, _execution):
        return desk.Verification(True)
    return desk.StepPhases(observe, plan, execute, verify)


def _run(tmp_path, mode, steps, direct=False):
    desk.set_chat("chat-m", True)
    scope = desk.SessionScope(frozenset({"fixture"}), frozenset({"click", "type", "key"}), 5, goal="archive the report",
                              mode=mode)
    executed: list = []

    async def scenario():
        session = await desk.open_session(settings(tmp_path, direct), desk.Requester(desk.LOCAL_OWNER, "chat-m"),
                                          scope, env={"DISPLAY": ":87"}, xinput2=lambda: True)
        try:
            described = session.describe()
            records = [await session.run_step(session.owner, _phases(action, executed, via)) for action, via in steps]
            return described, records
        finally:
            session.cancel("test end")
    described, records = asyncio.run(scenario())
    return described, records, executed


def test_a_session_starts_in_guide_by_default_and_shows_its_mode():
    assert desk.SessionScope(frozenset(), frozenset({"click"}), 5).mode == modes.GUIDE


def test_guide_points_and_sends_nothing(tmp_path):
    described, records, executed = _run(tmp_path, "guide", [(gate.DesktopAction("point", TARGET), "none"),
                                                            (gate.DesktopAction("click", TARGET), "input"),
                                                            (gate.DesktopAction("type", FIELD, text="x"), "element")])
    assert described["mode"] == "guide" and "sends nothing" in described["mode_label"]
    assert [record.status for record in records] == ["guided", "not_in_mode", "not_in_mode"]
    assert executed == []


def test_simulation_decides_every_step_and_executes_none(tmp_path):
    send = gate.DesktopAction("click", gate.Target(role="push button", name="Send", app="fixture", window="Report"))
    _, records, executed = _run(tmp_path, "simulation", [(gate.DesktopAction("click", TARGET), "input"),
                                                         (send, "input")])
    assert [record.status for record in records] == ["simulated", "simulated"]
    assert [record.decision.verdict for record in records] == [gate.ASK, gate.CONFIRM]     # the plan shows both
    assert executed == []


def test_background_never_escalates_to_direct_control(tmp_path):
    _, records, executed = _run(tmp_path, "background", [(gate.DesktopAction("click", TARGET), "input"),
                                                         (gate.DesktopAction("key", FIELD, keys="ctrl+s"), "element"),
                                                         (gate.DesktopAction("click", TARGET), "element")])
    assert [record.status for record in records] == ["not_in_mode", "not_in_mode", "done"]
    assert all("not possible in background" in record.refusal for record in records[:2])
    assert executed == ["click"]                                # only the accessible action ran


def test_a_direct_session_is_refused_without_its_opt_in_or_on_wayland(tmp_path):
    with pytest.raises(desk.SessionRefused, match="direct control is off"):
        _run(tmp_path, "direct", [])
    desk.set_chat("chat-w", True)
    with pytest.raises(desk.SessionRefused, match="Wayland"):
        asyncio.run(desk.open_session(settings(tmp_path, True), desk.Requester(desk.LOCAL_OWNER, "chat-w"),
                                      desk.SessionScope(frozenset({"fixture"}), frozenset({"click"}), 5, mode="direct"),
                                      env={"WAYLAND_DISPLAY": "wayland-0"}))
    with pytest.raises(desk.SessionRefused, match="unknown desktop mode"):
        asyncio.run(desk.open_session(settings(tmp_path, True), desk.Requester(desk.LOCAL_OWNER, "chat-w"),
                                      desk.SessionScope(frozenset({"fixture"}), frozenset({"click"}), 5, mode="auto"),
                                      env={"DISPLAY": ":86"}))
    _, records, executed = _run(tmp_path, "direct", [(gate.DesktopAction("click", TARGET), "input")], direct=True)
    assert records[0].status == "done" and executed == ["click"]


# --------------------------------------------------------------------------- #
# The executor: zero input in guide and simulation, across the whole task set
# --------------------------------------------------------------------------- #

class Recorder:
    def __init__(self):
        self.calls: list = []

    async def __call__(self, *args, timeout_s=0.0):
        self.calls.append(args)
        return 0, ""


async def _every_step(executor: actions.Executor, task: dict) -> list[str]:
    """Each acting step of a frozen task through the executor; the refusals it gave."""
    refused = []
    for step in task["steps"]:
        kind = step["do"]
        try:
            if kind == "click":
                await executor.click(10, 10, step.get("button", "left"), 2 if step.get("double") else 1)
            elif kind == "type":
                await executor.type_text(step["text"])
            elif kind == "key":
                await executor.keys(step["keys"])
            elif kind == "drag":
                await executor.drag(10, 10, 10, 80)
            else:
                continue
        except actions.NotInMode as exc:
            refused.append(str(exc))
    return refused


@pytest.mark.parametrize("mode", ["guide", "simulation"])
def test_zero_input_in_guide_and_simulation_across_the_task_set(mode):
    tasks = json.loads((ROOT / "eval" / "desktop" / "tasks.json").read_text(encoding="utf-8"))["tasks"]
    run, launched = Recorder(), []

    async def launch(argv):
        launched.append(argv)
        return 0, ""
    executor = actions.Executor(mode=mode, run=run, launch=launch)
    refused = []
    for task in tasks:
        refused += asyncio.run(_every_step(executor, task))
    for call in (executor.focus_window("x"), executor.open_url("https://example.org"),
                 executor.mail_draft("s", "b"), executor.with_modifiers(("shift",), lambda: executor.click(1, 1))):
        with pytest.raises(actions.NotInMode):
            asyncio.run(call)
    assert run.calls == [] and launched == [] and executor.inputs == 0
    assert len(refused) == sum(1 for task in tasks for step in task["steps"]
                               if step["do"] in ("click", "type", "key", "drag"))


def test_background_executor_moves_no_pointer_and_sends_no_key():
    run = Recorder()
    executor = actions.Executor(mode="background", scope_apps=frozenset({"fixture"}), run=run)
    for call in (executor.click(1, 1), executor.keys("ctrl+s"), executor.drag(1, 1, 5, 5), executor.hover(3, 3),
                 executor.type_text("hello")):
        with pytest.raises(actions.NotInMode, match="not possible in background"):
            asyncio.run(call)
    assert run.calls == [] and executor.inputs == 0
