"""
The trusted local confirmation (engine/tools/desktop/confirm.py, DESK-CONFIRM) and the gate on today's tools
(gated.py), offline with fakes: no display is touched.

  - a card is single-use: an approval replayed is refused; an approval after any relevant change (moved, relabelled,
    window replaced, program changed, text edited, a newer observation) is refused
  - only the local owner at the CarlEgid window approves: an MCP client, an automation, a scheduled task, a remote
    user, a delegated agent, a script and a synthetic input never do; the permission route refuses them (403)
  - silence and expiry cancel; while a card is pending the agent's input is frozen
  - with the gate on: Send / Delete / an unidentified pixel / Enter / a newline / card data ask the owner every time,
    CarlEgid's own windows and the session-ending keys are refused and never sent; with it off, nothing changes
  - a desktop session asks the owner through its confirm phase and binds the card to the target
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import confirm, control, gate, gated
from engine.tools.desktop.accessibility import AccessibleNode, TreeSnapshot, remember
from engine.tools.desktop.confirm import Approver, Broker, Identity


@pytest.fixture(autouse=True)
def fixture_desktop_tells_takeover(monkeypatch):
    """The fake desktops of these tests declare XInput2 (DESK-04's direct mode): no display is probed."""
    from engine.tools.desktop import modes

    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))


OWNER = Approver(confirm.LOCAL_OWNER, local=True, via="interface")
TARGET = Identity(pid=42, window="Mail", app="mailer", element="a7", role="push button", label="Send", point=(10, 20))


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)              # nothing here may reach an X server
    confirm.BROKER.cards.clear()
    yield
    confirm.BROKER.cards.clear()


def card(broker: Broker, **identity):
    return broker.issue(desktop="x11:1", chat_id="c", action="click", target="Send", effect="sends", risk="send",
                        identity=Identity(**{**TARGET.__dict__, **identity}), seconds=30)


# --------------------------------------------------------------------------- #
# The card
# --------------------------------------------------------------------------- #

def test_an_approval_counts_once_and_a_replay_is_refused():
    broker = Broker()
    issued = card(broker)
    assert broker.frozen("x11:1") and not broker.frozen("x11:2")
    assert broker.approve(issued.id, issued.nonce, OWNER, TARGET) == (True, "")
    assert not broker.frozen()
    ok, why = broker.approve(issued.id, issued.nonce, OWNER, TARGET)
    assert not ok and "already used" in why
    other = card(broker)
    assert broker.approve(other.id, "a guessed nonce", OWNER, TARGET) == (False, "the confirmation does not match")
    assert broker.approve(other.id, other.nonce, OWNER, TARGET)[0] is False          # spent by the wrong answer


@pytest.mark.parametrize("change, words", [
    ({"point": (11, 20)}, "moved"), ({"label": "Delete"}, "relabelled"), ({"window": "Mail (2)"}, "window"),
    ({"pid": 43}, "program"), ({"element": "a8"}, "element"), ({"text_digest": "abc"}, "edited"),
    ({"observation": 9}, "screen changed")])
def test_an_approval_after_a_relevant_change_is_refused(change, words):
    broker = Broker()
    issued = broker.issue(desktop="x11:1", chat_id="c", action="click", target="Send", effect="sends", risk="send",
                          identity=Identity(**{**TARGET.__dict__, "observation": 3}), seconds=30)
    now = Identity(**{**TARGET.__dict__, "observation": 3, **change})
    ok, why = broker.approve(issued.id, issued.nonce, OWNER, now)
    assert not ok and words in why
    assert broker.approve(issued.id, issued.nonce, OWNER, TARGET)[0] is False        # and it stays spent


def test_a_vanished_target_refuses_the_approval():
    broker = Broker()
    issued = card(broker)
    assert broker.approve(issued.id, issued.nonce, OWNER, None) == (False, "the target is gone")


@pytest.mark.parametrize("approver", [
    Approver("mcp", local=True, via="interface"), Approver("automation", local=True, via="interface"),
    Approver("scheduled", local=True, via="interface"), Approver("remote", local=False, via="interface"),
    Approver("delegated", local=True, via="interface"), Approver("script", local=True, via="api"),
    Approver(confirm.LOCAL_OWNER, local=True, via="synthetic", synthetic=True),
    Approver(confirm.LOCAL_OWNER, local=False, via="interface"), Approver(confirm.LOCAL_OWNER, local=True, via="api")])
def test_nobody_but_the_local_owner_at_the_carlegid_window_approves(approver):
    broker = Broker()
    issued = card(broker)
    ok, why = broker.approve(issued.id, issued.nonce, approver, TARGET)
    assert not ok and why


def test_silence_and_expiry_cancel():
    now = [100.0]
    broker = Broker(clock=lambda: now[0])
    issued = card(broker)
    now[0] = 129.0
    assert broker.frozen()
    now[0] = 131.0
    assert not broker.frozen()                                  # expired: the input is no longer frozen
    assert broker.approve(issued.id, issued.nonce, OWNER, TARGET) == (False, "the confirmation expired")


def test_the_card_says_action_target_recipient_effect_and_its_deadline():
    broker = Broker()
    issued = broker.issue(desktop="d", chat_id="c", action="click at (10, 20)", target="push button \"Send\"",
                          recipient="Mail", effect="sends or publishes data", risk="send", identity=TARGET, seconds=45)
    lines = issued.lines()
    assert lines[:4] == ["Action: click at (10, 20)", "Target: push button \"Send\"", "Recipient: Mail",
                         "Effect: sends or publishes data"]
    assert lines[-1] == "Valid for 45 s, once"


# --------------------------------------------------------------------------- #
# The permission route's check
# --------------------------------------------------------------------------- #

def test_the_route_lets_only_the_local_owner_approve_a_desktop_card():
    issued = card(confirm.BROKER)
    issued.request_id = "req-1"
    assert "never by a script" in confirm.route_check("req-1", "confirm_destructive", "script", True, True)
    assert "on this computer" in confirm.route_check("req-1", "confirm_destructive", "user", False, True)
    assert "on this computer" in confirm.route_check("req-1", "confirm_destructive", "user", True, False)
    assert issued.approver is None
    assert confirm.route_check("req-1", "deny", "script", False, False) == ""        # a refusal is always taken
    assert confirm.route_check("other", "confirm_destructive", "script", False, False) == ""   # not a desktop card
    assert confirm.route_check("req-1", "confirm_destructive", "user", True, True) == ""
    assert issued.approver == OWNER


# --------------------------------------------------------------------------- #
# ask_owner(): today's tools through the CarlEgid confirmation dialog
# --------------------------------------------------------------------------- #

class Dialog:
    """The permission manager's confirm_destructive, scripted: emits the request, answers as told."""

    def __init__(self, outcome: str = "confirmed", approved_by_route: bool = True, delay: float = 0.0):
        self.outcome, self.approved_by_route, self.delay = outcome, approved_by_route, delay
        self.shown: list[dict] = []
        self.resolved: list[tuple] = []

    async def confirm_destructive(self, conversation_id, tool_name, arguments, summary, preview, emit):
        from engine.core import stream_events

        await emit(stream_events.permission_request("req-9", tool_name, arguments, summary))
        self.shown.append(preview)
        await asyncio.sleep(self.delay)
        if self.outcome == "confirmed" and self.approved_by_route:
            assert confirm.route_check("req-9", "confirm_destructive", "user", True, True) == ""
        return self.outcome

    def resolve(self, request_id, decision, *args):
        self.resolved.append((request_id, decision))
        return True


def context(dialog=None, **overrides):
    async def emit(_event):
        return None
    base = dict(conversation_id="chat-c", interactive=True, restricted=False, delegation_depth=0, emit=emit,
                services=SimpleNamespace(permissions=dialog, settings=SimpleNamespace(
                    desktop_agent=SimpleNamespace(gate_existing_tools=True, confirm_seconds=30))))
    base.update(overrides)
    return SimpleNamespace(**base)


def ask(ctx, current=TARGET, seconds=30):
    issued = card(confirm.BROKER)
    issued.deadline = confirm.BROKER.clock() + seconds

    async def now():
        return current
    return asyncio.run(confirm.ask_owner(ctx, "mouse_click", {}, issued, "click Send", "title", "warning", now))


def test_the_owner_approves_through_the_dialog():
    dialog = Dialog()
    assert ask(context(dialog)) == ""
    assert dialog.shown and dialog.shown[0]["items"][0]["lines"][0] == "Action: click"
    assert not confirm.BROKER.frozen()


def test_a_dialog_answer_that_did_not_pass_the_route_does_not_count():
    assert "unknown cannot approve" in ask(context(Dialog(approved_by_route=False)))


def test_a_refusal_and_a_changed_target_are_refused():
    assert "refused" in ask(context(Dialog("denied")))
    assert "relabelled" in ask(context(Dialog()), current=Identity(**{**TARGET.__dict__, "label": "Delete"}))


@pytest.mark.parametrize("overrides", [{"interactive": False}, {"restricted": True}, {"delegation_depth": 1}])
def test_where_nobody_can_answer_the_step_goes_to_the_person(overrides):
    dialog = Dialog()
    assert "do this step themselves" in ask(context(dialog, **overrides))
    assert dialog.shown == [] and not confirm.BROKER.frozen()


def test_an_unanswered_card_expires_and_its_dialog_closes():
    dialog = Dialog(delay=5.0)
    assert "expired" in ask(context(dialog), seconds=0.5)
    assert dialog.resolved == [("req-9", "deny")] and not confirm.BROKER.frozen()


# --------------------------------------------------------------------------- #
# The gate on today's tools
# --------------------------------------------------------------------------- #

def tree(chat: str, *nodes: AccessibleNode, window: str = "Mail") -> None:
    remember(chat, TreeSnapshot(window=window, nodes=list(nodes)))


def fake_xdotool(monkeypatch) -> list:
    calls = []

    async def fake(*args, timeout_s=control.XDOTOOL_TIMEOUT_S):
        calls.append(args)
        return 0, ""
    monkeypatch.setattr(control, "run_xdotool", fake)
    return calls


SEND = AccessibleNode("a1", "push button", "Send", bounds=(0, 0, 100, 40))
FIELD = AccessibleNode("a2", "entry", "Search", states=frozenset({"focused"}), bounds=(0, 50, 300, 30), editable=True)
NOTE = AccessibleNode("a3", "paragraph", "Note", bounds=(0, 100, 300, 200), editable=True)


@pytest.mark.parametrize("tool, arguments, risk", [
    ("mouse_click", {"x": 10, "y": 10}, "send"),                     # a pixel on the Send button of the tree
    ("mouse_click", {"x": 900, "y": 900}, "unknown"),                # a pixel nothing identifies
    ("mouse_click", {"ref": "a1"}, "send"),
    ("keyboard_key", {"keys": "Return"}, "submit"),                  # Enter in the focused single-line field
    ("keyboard_type", {"text": "line one\nline two"}, "submit"),     # a newline into a single-line field
    ("keyboard_type", {"text": "4111 1111 1111 1111"}, "secret"),
    ("keyboard_key", {"keys": "alt+F4"}, "close")])
def test_with_the_gate_on_these_ask_the_owner(monkeypatch, tool, arguments, risk):
    calls = fake_xdotool(monkeypatch)
    tree("chat-c", SEND, FIELD)
    dialog = Dialog("denied")
    ctx = context(dialog)
    tool_object = {"mouse_click": control.MouseClickTool, "keyboard_key": control.KeyboardKeyTool,
                   "keyboard_type": control.KeyboardTypeTool}[tool]()
    plan = tool_object.permission_plan(arguments, ctx)
    assert plan is not None and plan.confirms_itself
    result = asyncio.run(tool_object.run(arguments, ctx))
    assert not result.ok and calls == [] and len(dialog.shown) == 1
    lines = dialog.shown[0]["items"][0]["lines"]
    assert any(line.startswith("Effect: ") for line in lines)
    built = gated.resolve(tool, arguments, "chat-c")
    assert gate.decide(built[0]).risk == risk
    if risk == "secret":
        assert "4111" not in " ".join(lines)                         # card data never shown


@pytest.mark.parametrize("tool, arguments", [
    ("keyboard_key", {"keys": "ctrl+alt+Delete"}), ("keyboard_key", {"keys": "super+l"})])
def test_with_the_gate_on_session_ending_keys_are_never_sent(monkeypatch, tool, arguments):
    calls = fake_xdotool(monkeypatch)
    ctx = context(Dialog())
    assert control.KeyboardKeyTool().permission_plan(arguments, ctx).skip
    result = asyncio.run(control.KeyboardKeyTool().run(arguments, ctx))
    assert not result.ok and "REFUSED" in result.output and calls == []


def test_with_the_gate_on_carlegids_own_window_is_refused(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    tree("chat-c", AccessibleNode("a1", "push button", "Confirm", bounds=(0, 0, 100, 40)), window="CarlEgid")
    for arguments in ({"x": 10, "y": 10}, {"ref": "a1"}):
        result = asyncio.run(control.MouseClickTool().run(arguments, context(Dialog())))
        assert not result.ok and "REFUSED" in result.output
    assert calls == []


def test_with_the_gate_on_plain_steps_keep_the_ordinary_permission(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    tree("chat-c", SEND, FIELD, NOTE)
    ctx = context(Dialog())
    assert control.KeyboardTypeTool().permission_plan({"text": "hello"}, ctx) is None
    assert asyncio.run(control.KeyboardTypeTool().run({"text": "hello"}, ctx)).ok
    assert asyncio.run(control.KeyboardKeyTool().run({"keys": "ctrl+s"}, ctx)).ok
    assert calls == [("type", "--delay", "20", "--", "hello"), ("key", "--", "ctrl+s")]
    assert ctx.services.permissions.shown == []


def test_with_the_gate_on_an_approved_click_runs_once(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    tree("chat-c", SEND)
    dialog = Dialog("confirmed")
    result = asyncio.run(control.MouseClickTool().run({"x": 10, "y": 10}, context(dialog)))
    assert result.ok and calls == [("mousemove", "10", "10", "click", "--repeat", "1", "1")]


def test_while_a_card_is_pending_every_input_is_frozen(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    from engine.tools.desktop import backends

    card(confirm.BROKER)
    assert "confirmation is waiting" in asyncio.run(backends.click(1, 1, "1", False, 5.0))[1]
    assert asyncio.run(backends.type_text("x", 5.0))[0] == 1 and asyncio.run(backends.press_keys("a", 5.0))[0] == 1
    assert calls == []


def test_with_the_gate_off_the_tools_are_exactly_as_before(monkeypatch):
    calls = fake_xdotool(monkeypatch)
    tree("chat-c", SEND)
    ctx = context(Dialog())
    ctx.services.settings.desktop_agent.gate_existing_tools = False
    assert control.MouseClickTool().permission_plan({"x": 10, "y": 10}, ctx) is None
    assert asyncio.run(control.MouseClickTool().run({"x": 10, "y": 10}, ctx)).ok
    assert asyncio.run(control.KeyboardKeyTool().run({"keys": "Return"}, ctx)).ok
    assert calls == [("mousemove", "10", "10", "click", "--repeat", "1", "1"), ("key", "--", "Return")]
    assert ctx.services.permissions.shown == []


# --------------------------------------------------------------------------- #
# A desktop session asks through its confirm phase
# --------------------------------------------------------------------------- #

def _session_phases(answer, identity_now, executed: list):
    from engine.tools.desktop import session as desk

    action = gate.DesktopAction("click", gate.Target(role="push button", name="Send", app="mailer", window="Mail"))

    async def observe():
        return desk.Observation(3)

    async def plan(_observation):
        return desk.PlannedStep(action, {"ref": "a7"}, summary="click Send", identity=TARGET)

    async def ask_card(issued):
        return answer(issued)

    async def identify(_step):
        return identity_now

    async def execute(_step):
        executed.append(1)
        return desk.Execution(True)

    async def verify(_step, _execution):
        return desk.Verification(True)
    return desk.StepPhases(observe, plan, execute, verify, confirm=ask_card, identify=identify)


@pytest.mark.parametrize("answer, now, status", [
    (lambda issued: (OWNER, issued.nonce), TARGET, "done"),
    (lambda issued: (Approver("mcp", local=True, via="interface"), issued.nonce), TARGET, "not_confirmed"),
    (lambda issued: (OWNER, issued.nonce), Identity(**{**TARGET.__dict__, "label": "Delete"}), "not_confirmed"),
    (lambda issued: None, TARGET, "not_confirmed")])
def test_a_session_step_runs_only_after_the_owners_approval(tmp_path, answer, now, status):
    from engine.tools.desktop import session as desk

    settings = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0,
                                                               direct_control=True),
                               paths=SimpleNamespace(data_dir=Path(tmp_path)))
    desk.set_chat("chat-s", True)
    scope = desk.SessionScope(frozenset({"mailer"}), frozenset({"click"}), 5, goal="send the mail", mode="direct")
    executed: list = []

    async def scenario():
        session = await desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, "chat-s"), scope,
                                          env={"DISPLAY": ":91"})
        try:
            return await session.run_step(session.owner, _session_phases(answer, now, executed))
        finally:
            session.cancel("test end")
    record = asyncio.run(scenario())
    assert record.status == status and record.card_id
    assert executed == ([1] if status == "done" else [])
    assert not confirm.BROKER.frozen()
    desk._LEASES.clear()
