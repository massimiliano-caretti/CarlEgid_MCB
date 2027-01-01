"""
One desktop session per desktop, one writer, phases kept apart (engine/tools/desktop/session.py and
session_journal.py, DESK-02): off by default and refused while off; only the local owner of a chat whose Desktop chip
is on opens one; two concurrent requests never interleave their input (an interleaving detector on a fake desktop);
a session killed with SIGKILL mid-step replays nothing after a restart; expiry, cancel and the chip switched off end
the input within one step with the inputs released; the gate (never the model) decides; the journal keeps no typed
text and never runs a key twice.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import session as desk
from engine.tools.desktop.gate import DesktopAction, Target
from engine.tools.desktop.session_journal import Journal, read, recover


@pytest.fixture(autouse=True)
def fixture_desktop_tells_takeover(monkeypatch):
    """The fake desktops of these tests declare XInput2 (DESK-04's direct mode): no display is probed."""
    from engine.tools.desktop import modes

    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))


ROOT = Path(__file__).resolve().parents[4]
ENV = {"DISPLAY": ":97"}                                  # only names the lock: no display is touched
SCOPE = desk.SessionScope(apps=frozenset({"editor"}), kinds=frozenset({"click", "type", "key"}), minutes=5,
                          mode="direct")


def settings(tmp_path: Path, enabled: bool = True, wait: float = 0.0, minutes: int = 30):
    return SimpleNamespace(desktop_agent=SimpleNamespace(enabled=enabled, session_minutes=minutes, claim_wait_s=wait,
                                                               direct_control=True),
                           paths=SimpleNamespace(data_dir=tmp_path))


@pytest.fixture(autouse=True)
def clean_registry():
    yield
    desk.stop_all("test end")
    desk._LEASES.clear()


def owner(chat: str = "chat-1") -> desk.Requester:
    desk.set_chat(chat, True)
    return desk.Requester(desk.LOCAL_OWNER, chat)


def phases(log: list, name: str, action: DesktopAction | None = None, pause: float = 0.0, on_plan=None):
    """A step on a fake desktop: execute appends to the shared event log (the interleaving detector reads it)."""
    action = action or DesktopAction("type", Target(role="paragraph", name="Doc", app="editor", multiline=True),
                                     text="secret words typed")

    async def observe():
        return desk.Observation(version=len(log))

    async def plan(_observation):
        if on_plan:
            on_plan()
        return desk.PlannedStep(action, {"text": action.text}, summary=f"{action.kind} in {name}")

    async def execute(_step):
        log.append((name, "start"))
        await asyncio.sleep(pause)
        log.append((name, "end"))
        return desk.Execution(True, "sent")

    async def verify(_step, _execution):
        return desk.Verification(True, "read back")
    return desk.StepPhases(observe, plan, execute, verify)


# --------------------------------------------------------------------------- #
# Who may open a session
# --------------------------------------------------------------------------- #

def test_refused_while_the_switch_is_off_and_for_anyone_but_the_local_owner(tmp_path):
    with pytest.raises(desk.SessionRefused, match="off"):
        asyncio.run(desk.open_session(settings(tmp_path, enabled=False), owner(), SCOPE, env=ENV))
    for origin in ("automation", "delegated", "mcp", "remote", "channel", "scheduled"):
        with pytest.raises(desk.SessionRefused, match="local owner"):
            asyncio.run(desk.open_session(settings(tmp_path), desk.Requester(origin, "chat-1"), SCOPE, env=ENV))
    desk.set_chat("chat-2", False)
    with pytest.raises(desk.SessionRefused, match="chip"):
        asyncio.run(desk.open_session(settings(tmp_path), desk.Requester(desk.LOCAL_OWNER, "chat-2"), SCOPE, env=ENV))
    session = asyncio.run(desk.open_session(settings(tmp_path, minutes=2), owner(), SCOPE, env=ENV))
    assert session.state == desk.ACTIVE and session.scope.minutes == 2          # capped by the setting
    assert desk.chat_state("chat-1")["session"]["id"] == session.id


def test_no_one_else_acts_through_the_owners_session(tmp_path):
    session = asyncio.run(desk.open_session(settings(tmp_path), owner(), SCOPE, env=ENV))
    log: list = []
    for stranger in (desk.Requester("mcp", "chat-1", session.token), desk.Requester(desk.LOCAL_OWNER, "chat-1"),
                     desk.Requester("delegated", "chat-1", session.token)):
        with pytest.raises(desk.SessionRefused):
            asyncio.run(session.run_step(stranger, phases(log, "x")))
    assert log == []
    record = asyncio.run(session.run_step(session.owner, phases(log, "owner")))
    assert record.status == "done" and record.stages == ["observe", "plan", "permit", "execute", "verify"]


# --------------------------------------------------------------------------- #
# One writer per desktop
# --------------------------------------------------------------------------- #

def test_two_concurrent_requests_never_interleave_their_input(tmp_path):
    log: list = []
    config = settings(tmp_path, wait=5.0)

    async def worker(chat: str) -> None:
        session = await desk.open_session(config, owner(chat), SCOPE, env=ENV)
        for _ in range(4):
            await session.run_step(session.owner, phases(log, chat, pause=0.01))
        session.end()

    async def both():
        await asyncio.gather(worker("chat-a"), worker("chat-b"))
    asyncio.run(both())
    owners = [name for name, _ in log]
    assert len(owners) == 16
    first = owners[0]
    assert owners == [first] * 8 + [next(n for n in owners if n != first)] * 8      # one writer at a time


def test_a_second_request_is_refused_at_once_without_a_wait(tmp_path):
    asyncio.run(desk.open_session(settings(tmp_path), owner("chat-a"), SCOPE, env=ENV))
    with pytest.raises(desk.DesktopBusy):
        asyncio.run(desk.open_session(settings(tmp_path), owner("chat-b"), SCOPE, env=ENV))
    with pytest.raises(desk.DesktopBusy, match="already"):
        asyncio.run(desk.open_session(settings(tmp_path), owner("chat-a"), SCOPE, env=ENV))
    other = asyncio.run(desk.open_session(settings(tmp_path), owner("chat-c"), SCOPE, env={"DISPLAY": ":98"}))
    assert other.desktop == "x11:98"                       # another desktop: its own claim


CHILD = """
import asyncio, json, sys, time
from pathlib import Path
from types import SimpleNamespace
from engine.tools.desktop import session as desk
from engine.tools.desktop.gate import DesktopAction, Target
from engine.tools.desktop.platforms import choose, fakes
choose.install(fakes.PLATFORMS["linux-x11"].make())          # a simulated desktop: direct offered (DESK-15)
data, counter = Path(sys.argv[1]), Path(sys.argv[2])
config = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=30, claim_wait_s=0, direct_control=True),
                         paths=SimpleNamespace(data_dir=data))
async def main():
    desk.set_chat("chat-k", True)
    session = await desk.open_session(config, desk.Requester(desk.LOCAL_OWNER, "chat-k"),
                                      desk.SessionScope(frozenset({"editor"}), frozenset({"type"}), 5, mode="direct"),
                                      env={"DISPLAY": ":97"}, xinput2=lambda: True)
    action = DesktopAction("type", Target(role="paragraph", name="Doc", app="editor", multiline=True), text="abc")
    async def observe(): return desk.Observation(1)
    async def plan(_o): return desk.PlannedStep(action, {"text": "abc"}, "type in the editor")
    async def execute(_s):
        with counter.open("a") as out:
            out.write("executed\\n")
        print("executing", flush=True)
        while True:
            time.sleep(1)                              # stuck mid-input: the parent kills it with SIGKILL
    async def verify(_s, _e): return desk.Verification(True)
    await session.run_step(session.owner, desk.StepPhases(observe, plan, execute, verify))
asyncio.run(main())
"""


def test_kill_9_mid_step_then_restart_replays_nothing(tmp_path):
    counter = tmp_path / "executions.txt"
    child = subprocess.Popen([sys.executable, "-c", CHILD, str(tmp_path), str(counter)], cwd=ROOT,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "executing", child.stderr.read() if child.poll() else ""
        with pytest.raises(desk.DesktopBusy):              # the other process holds the desktop (lock file)
            asyncio.run(desk.open_session(settings(tmp_path), owner("chat-p"), SCOPE, env=ENV))
    finally:
        os.kill(child.pid, signal.SIGKILL)
        child.wait(timeout=10)
    journal = tmp_path / "desktop_agent" / "journal"
    assert recover(journal, "x11:96") == []               # another desktop's journals are never touched
    marked = recover(journal, "x11:97")
    assert [step["status"] for step in marked] == ["cancelled_not_run"] and marked[0]["kind"] == "type"
    assert recover(journal) == []                         # recovery is idempotent
    session = asyncio.run(desk.open_session(settings(tmp_path), owner("chat-p"), SCOPE, env=ENV))   # the lock is free
    assert session.state == desk.ACTIVE
    assert counter.read_text().splitlines() == ["executed"]                                       # zero replays
    records = [record for path in journal.glob("*.jsonl") for record in read(path)]
    assert "abc" not in json.dumps(records)


# --------------------------------------------------------------------------- #
# Expiry, cancel, the chip switched off
# --------------------------------------------------------------------------- #

def test_expiry_ends_the_input_within_one_step(tmp_path):
    now = [100.0]
    session = asyncio.run(desk.open_session(settings(tmp_path), owner(), desk.SessionScope(
        frozenset({"editor"}), frozenset({"type"}), minutes=1, mode="direct"), env=ENV, clock=lambda: now[0]))
    released = []
    session.release_hooks.append(lambda: released.append("keys up"))
    log: list = []
    step = phases(log, "late")

    async def slow_observe():
        now[0] += 61                                      # the session's minute passes while it looks
        return desk.Observation(1)
    step.observe = slow_observe
    with pytest.raises(desk.SessionEnded, match="expired"):
        asyncio.run(session.run_step(session.owner, step))
    assert log == [] and released == ["keys up"] and session.state == desk.EXPIRED


def test_cancel_and_the_chip_switched_off_stop_at_once(tmp_path):
    session = asyncio.run(desk.open_session(settings(tmp_path), owner(), SCOPE, env=ENV))
    released = []
    session.release_hooks.append(lambda: released.append("buttons up"))
    log: list = []
    with pytest.raises(desk.SessionEnded, match="switched off"):
        asyncio.run(session.run_step(session.owner, phases(log, "x", on_plan=lambda: desk.set_chat("chat-1", False))))
    assert log == [] and released == ["buttons up"] and session.state == desk.CANCELLED
    assert desk.chat_state("chat-1") == {"chat_id": "chat-1", "on": False, "session": None}
    with pytest.raises(desk.SessionRefused):
        asyncio.run(desk.open_session(settings(tmp_path), desk.Requester(desk.LOCAL_OWNER, "chat-1"), SCOPE, env=ENV))
    again = asyncio.run(desk.open_session(settings(tmp_path), owner("chat-2"), SCOPE, env=ENV))   # the claim was freed
    again.cancel()
    assert again.state == desk.CANCELLED and not desk._LEASES


# --------------------------------------------------------------------------- #
# The gate decides; the journal
# --------------------------------------------------------------------------- #

def test_the_gate_decides_and_nothing_sensitive_runs_from_a_step(tmp_path):
    session = asyncio.run(desk.open_session(settings(tmp_path), owner(), SCOPE, env=ENV))
    log: list = []
    send = DesktopAction("click", Target(role="push button", name="Invia", app="editor"))
    record = asyncio.run(session.run_step(session.owner, phases(log, "send", action=send)))
    assert record.status == "needs_confirmation" and record.decision.risk == "send"
    card = DesktopAction("click", Target(role="push button", name="Confirm", app="editor", window="CarlEgid"))
    record = asyncio.run(session.run_step(session.owner, phases(log, "card", action=card)))
    assert record.status == "not_permitted" and record.decision.risk == "carlegid"
    outside = DesktopAction("drag", Target(role="push button", name="Next", app="editor"))
    assert asyncio.run(session.run_step(session.owner, phases(log, "drag", action=outside))).status == "out_of_scope"
    elsewhere = DesktopAction("click", Target(role="push button", name="Next", app="mail"))
    assert asyncio.run(session.run_step(session.owner, phases(log, "mail", action=elsewhere))).status == "out_of_scope"
    assert log == [] and not any(read(session.journal.path)[i]["status"] == "intent"
                                 for i in range(len(read(session.journal.path))))


def test_the_journal_keeps_no_text_and_never_sends_a_key_twice(tmp_path):
    session = asyncio.run(desk.open_session(settings(tmp_path), owner(), SCOPE, env=ENV))
    log: list = []
    record = asyncio.run(session.run_step(session.owner, phases(log, "w")))
    assert record.key and session.journal.known(record.key) == "done"
    text = session.journal.path.read_text()
    assert "secret words typed" not in text and oct(session.journal.path.stat().st_mode)[-3:] == "600"
    with pytest.raises(ValueError, match="never sent twice"):
        session.journal.intent(record.key, 0, "type", "again", {})
    reopened = Journal(session.journal.path.parent, session.id)
    assert reopened.known(record.key) == "done"


def test_a_failing_execution_is_written_down_and_not_retried(tmp_path):
    session = asyncio.run(desk.open_session(settings(tmp_path), owner(), SCOPE, env=ENV))
    step = phases([], "boom")

    async def broken(_step):
        raise RuntimeError("xdotool died")
    step.execute = broken
    with pytest.raises(RuntimeError):
        asyncio.run(session.run_step(session.owner, step))
    statuses = [record["status"] for record in read(session.journal.path)]
    assert statuses[-2:] == ["intent", "failed"]


def test_nothing_of_the_agent_is_imported_at_start_up():
    """The modules of the desktop agent are imported only on use (the routes import session.py inside a request)."""
    agent = {"engine.tools.desktop.session", "engine.tools.desktop.session_journal", "engine.tools.desktop.gate",
             "engine.tools.desktop.session_types",
             "engine.tools.desktop.timing",
             # DESK-03 / DESK-CONFIRM / DESK-PRIV / DESK-UNTRUST and the gate on today's tools: on use only too
             "engine.tools.desktop.stop", "engine.tools.desktop.confirm", "engine.tools.desktop.gated",
             "engine.tools.desktop.privacy", "engine.tools.desktop.untrusted", "engine.tools.desktop.x11",
             # DESK-01 / DESK-04 / DESK-07 / DESK-08: on use only too
             "engine.tools.desktop.capabilities", "engine.tools.desktop.demo", "engine.tools.desktop.modes",
             "engine.tools.desktop.targets", "engine.tools.desktop.target_reading", "engine.tools.desktop.actions",
             "engine.tools.desktop.keymap",
             # DESK-06: the continuous capture, its portal backend, the frame encoder, take_screenshot's helper path
             "engine.tools.desktop.capture_stream", "engine.tools.desktop.capture_backends",
             "engine.tools.desktop.screen_portal", "engine.tools.desktop.frame_encode",
             "engine.tools.desktop.deskd_screenshot", "engine.tools.desktop.x11_screen",
             # the chat's Desktop chip and mode picker driving the desktop tools (DESK chat): on use only too
             "engine.tools.desktop.chat_desktop", "engine.tools.desktop.chat_screen", "engine.tools.desktop.chat_mode",
             # DESK-15: the platform backends and their capability matrix
             "engine.tools.desktop.platforms", "engine.tools.desktop.platforms.matrix",
             "engine.tools.desktop.platforms.choose", "engine.tools.desktop.platforms.host",
             "engine.tools.desktop.platforms.linux", "engine.tools.desktop.platforms.wayland",
             "engine.tools.desktop.platforms.windows", "engine.tools.desktop.platforms.macos",
             "engine.tools.desktop.platforms.fakes", "engine.tools.desktop.platforms.__main__",
             # the chips kept across restarts, the per-app grants, the claim (DESK chat): on use only too
             "engine.tools.desktop.chat_store", "engine.tools.desktop.app_grants", "engine.tools.desktop.session_claim",
             # DESK-09's instant commands: imported by the turn's prepare phase only with desktop_agent.enabled on
             "engine.tools.desktop.instant", "engine.tools.desktop.instant_grammar",
             "engine.tools.desktop.instant_steps", "engine.tools.desktop.instant_replies",
             "engine.tools.desktop.desk_turn", "engine.tools.desktop.app_lookup",     # DESK-TURN, with instant.py
             # DESK-11's streaming planner: imported by the model call / the turn only with both switches on
             "engine.tools.desktop.plan_turn", "engine.tools.desktop.plan_run", "engine.tools.desktop.plan_steps",
             "engine.tools.desktop.plan_desktop",
             # DESK-10's voice: imported by its routes on use only (the session looks for voice_hold in sys.modules)
             "engine.tools.desktop.voice_control", "engine.tools.desktop.voice_stream",
             "engine.tools.desktop.voice_endpoint", "engine.tools.desktop.voice_hold", "engine.tools.desktop.voice_words",
             # DESK-16's visual handoff: imported by the coding verification only with desktop_agent.visual_handoff on
             "engine.tools.desktop.sides", "engine.tools.desktop.visual_check", "engine.tools.desktop.visual_run",
             "engine.tools.desktop.x11_image", "engine.coding.verification.visual_handoff",
             # DESK-14's surfaces (the CLI's route, the external clients' interface, the headless simulation):
             # imported inside a request with the switches on only (test_desktop_surface_routes.py: off = none)
             "engine.tools.desktop.surface", "engine.tools.desktop.surface_steps",
             "engine.tools.desktop.surface_clients", "engine.tools.desktop.surface_sim",
             # DESK-05's overlay: imported by the session and the overlay routes only with desktop_agent.overlay on (the
             # stop, the capture paths and x11.py look it up in sys.modules)
             "engine.tools.desktop.overlay", "engine.tools.desktop.overlay_window", "engine.tools.desktop.overlay_x11",
             "engine.tools.desktop.overlay_gnome"}
    found = []
    for path in (ROOT / "engine").rglob("*.py"):
        name = ".".join(path.relative_to(ROOT).with_suffix("").parts)
        if name in agent:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.startswith(("import ", "from ")):
                continue                                  # a top-level import only (indented ones run on use)
            if any(module in line or f"from {module.rsplit('.', 1)[0]} import {module.rsplit('.', 1)[1]}" in line
                   for module in agent):
                found.append(f"{name}: {line}")
    assert found == []
