"""
DESK-05's overlay (engine/tools/desktop/overlay.py, overlay_window.py) on a fake desktop, through the real desktop
session (session.py): off by default and never imported while off (the session's steps exactly as before); in Guide
the ink shows where to click and what to type; in the other modes the target and the next action, the virtual pointer
on the target, then the execution speed's pause BEFORE the input (the target identified again after it); every stop
clears the ink at once, before the inputs are released; the frames' fence withdraws the ink (the X11 window and the
interface's) before a grab and only then; the overlay's windows are never a target. The X server itself:
test_overlay_live.py.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.desktop import confirm as desktop_confirm
from engine.tools.desktop import overlay
from engine.tools.desktop import session as desk
from engine.tools.desktop.gate import DesktopAction, Target

ROOT = Path(__file__).resolve().parents[4]
ENV = {"DISPLAY": ":96"}                                  # only names the lock: no display is touched


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from engine.tools.desktop import modes

    monkeypatch.setattr(modes, "takeover_detectable", lambda env=None, xinput2=None: (True, ""))
    overlay.BOARD.__init__()
    yield
    desk.stop_all("test end")
    desk._LEASES.clear()
    overlay.shutdown()
    overlay.BOARD.__init__()
    from engine.tools.desktop import stop as desktop_stop

    desktop_stop.rearm_all()


def settings(tmp_path: Path, on: bool = True, speed: str = "fast"):
    return SimpleNamespace(desktop_agent=SimpleNamespace(
        enabled=True, session_minutes=30, claim_wait_s=0.0, direct_control=True, overlay=on, overlay_window="interface",
        overlay_speed=speed, overlay_keys="clear=ctrl+alt+k", overlay_tray=False, habit_memory=False,
        note_proposals=False, limit_minutes=0, limit_steps=0, limit_tokens=0, ask_per_app=False),
        paths=SimpleNamespace(data_dir=tmp_path))


def scope(mode: str) -> desk.SessionScope:
    return desk.SessionScope(apps=frozenset({"*"}), kinds=frozenset({"click", "type", "key", "point"}), minutes=5,
                             mode=mode)


def open_session(tmp_path, mode: str, **options) -> desk.DesktopSession:
    desk.set_chat("chat-1", True)
    return asyncio.run(desk.open_session(settings(tmp_path, **options), desk.Requester(desk.LOCAL_OWNER, "chat-1"),
                                         scope(mode), env=ENV))


def phases(kind: str = "click", point=(420, 310), name: str = "Bold", summary: str = "click at (420, 310)",
           log: list | None = None, pause: float = 0.0):
    log = [] if log is None else log
    action = DesktopAction(kind, Target(role="push button", name=name, app="mailer", window="Inbox"))
    identity = desktop_confirm.Identity(app="mailer", window="Inbox", label=name, point=point)

    async def observe():
        return desk.Observation(version=1)

    async def plan(_observation):
        return desk.PlannedStep(action, {"x": point[0], "y": point[1]} if point else {}, summary, identity)

    async def execute(_step):
        log.append(("execute", time.perf_counter(), [dict(item) for item in overlay.BOARD.items]))
        await asyncio.sleep(pause)
        return desk.Execution(True, "sent")

    async def verify(_step, _execution):
        return desk.Verification(True, "read back")

    async def identify(_step):
        log.append(("identify", time.perf_counter()))
        return identity
    return desk.StepPhases(observe, plan, execute, verify, identify=identify)


# --------------------------------------------------------------------------- #
# Off
# --------------------------------------------------------------------------- #

def test_off_by_default_and_nothing_of_it_is_imported():
    from engine.core.settings.agent_tool_runs import ToolRunSettings  # noqa: F401  (the dataclass of desktop_agent)
    from engine.core.settings import agent_tool_runs

    source = Path(agent_tool_runs.__file__).read_text(encoding="utf-8")
    assert "    overlay: bool = False" in source
    assert "  overlay: false" in (ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    probe = """
import asyncio, pathlib, shutil, sys, tempfile
from types import SimpleNamespace
from engine.tools.desktop import modes, session as desk
from engine.tools.desktop.gate import DesktopAction, Target
modes.takeover_detectable = lambda env=None, xinput2=None: (True, "")
from engine.tools.desktop.platforms import choose, fakes
choose.install(fakes.PLATFORMS["linux-x11"].make())  # DESK-15: the fixture desktop's platform, as in conftest
tmp = pathlib.Path(tempfile.mkdtemp(dir="/tmp"))
section = SimpleNamespace(enabled=True, session_minutes=30, claim_wait_s=0, direct_control=True, overlay=False,
                          ask_per_app=False)
desk.set_chat("c", True)
scope = desk.SessionScope(frozenset({"*"}), frozenset({"click"}), 5, mode="direct")
session = asyncio.run(desk.open_session(SimpleNamespace(desktop_agent=section, paths=SimpleNamespace(data_dir=tmp)),
                                        desk.Requester(desk.LOCAL_OWNER, "c"), scope, env={"DISPLAY": ":95"}))
action = DesktopAction("click", Target(role="push button", name="Bold", app="mailer"))
async def observe(): return desk.Observation(version=1)
async def plan(_o): return desk.PlannedStep(action, {"x": 1, "y": 2}, "click at (1, 2)")
async def execute(_s): return desk.Execution(True, "sent")
async def verify(_s, _e): return desk.Verification(True, "ok")
record = asyncio.run(session.run_step(session.owner, desk.StepPhases(observe, plan, execute, verify)))
print(record.status, record.stages)
print(sorted(m for m in sys.modules if "overlay" in m))
desk.stop_all("end"); shutil.rmtree(tmp)
"""
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, cwd=ROOT, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    status, modules = done.stdout.strip().splitlines()[-2:]
    assert status == "done ['observe', 'plan', 'permit', 'execute', 'verify']"
    assert modules == "[]"


# --------------------------------------------------------------------------- #
# Guide: where to click, what to type
# --------------------------------------------------------------------------- #

def test_guide_draws_where_to_click_and_chains_the_steps(tmp_path):
    session = open_session(tmp_path, "guide")
    log: list = []
    record = asyncio.run(session.run_step(session.owner, phases(kind="point", name="Send", log=log)))
    assert record.status == "guided" and log == []                 # nothing executed
    kinds = sorted(item["kind"] for item in overlay.BOARD.items)
    assert kinds == ["circle", "pointer"]
    pointer = next(item for item in overlay.BOARD.items if item["kind"] == "pointer")
    assert (pointer["x"], pointer["y"]) == (420, 310)
    assert pointer["label"] == {"key": overlay.CLICK, "params": {"name": "Send"}}
    assert overlay.BOARD.status["next"]["prefix"] == overlay.NEXT and overlay.BOARD.status["mode"] == "guide"
    second = asyncio.run(session.run_step(session.owner, phases(kind="point", point=(800, 500), name="Subject",
                                                                summary='type 5 characters: "hello"')))
    assert second.status == "guided"
    arrow = next(item for item in overlay.BOARD.items if item["kind"] == "arrow")
    assert (arrow["x"], arrow["y"], arrow["x2"], arrow["y2"]) == (420, 310, 800, 500)
    pointer = next(item for item in overlay.BOARD.items if item["kind"] == "pointer")
    assert pointer["label"] == {"key": overlay.TYPE, "params": {"text": "hello"}}
    assert len([item for item in overlay.BOARD.items if item["kind"] == "pointer"]) == 1   # one virtual pointer


def test_a_key_or_an_opening_is_a_note_and_a_secret_is_never_shown(tmp_path):
    session = open_session(tmp_path, "guide")
    asyncio.run(session.run_step(session.owner, phases(kind="point", point=None, summary="press ctrl+s")))
    [note] = overlay.BOARD.items
    assert note["kind"] == "note" and note["text"] == {"key": overlay.PRESS, "params": {"keys": "ctrl+s"}}
    asyncio.run(session.run_step(session.owner, phases(kind="point", summary='type 8 characters: "••••••"')))
    pointer = next(item for item in overlay.BOARD.items if item["kind"] == "pointer")
    assert pointer["label"]["params"]["text"] == "••••••"          # gated.describe's mask, never the secret


def test_the_end_of_the_session_takes_its_ink_away_and_keeps_the_owners(tmp_path):
    session = open_session(tmp_path, "guide")
    asyncio.run(session.run_step(session.owner, phases(kind="point", name="Bold")))
    [mine] = overlay.BOARD.put([{"kind": "note", "x": 5, "y": 6, "text": "mine"}])
    session.end(desk.ENDED, "test")
    assert [item["id"] for item in overlay.BOARD.items] == [mine]
    assert overlay.BOARD.status["next"] is None and overlay.BOARD.status["target"] is None


def test_items_are_cleared_one_by_one_or_all():
    ids = overlay.BOARD.put([{"kind": "box", "x": 1, "y": 2, "w": 3, "h": 4}, {"kind": "note", "x": 5, "y": 6,
                                                                              "text": "x"}, {"kind": "bogus"}])
    assert len(ids) == 2 and len(overlay.BOARD.items) == 2
    assert overlay.BOARD.clear(ids[0]) == 1 and [item["id"] for item in overlay.BOARD.items] == [ids[1]]
    assert overlay.BOARD.clear("missing") == 0
    assert overlay.BOARD.clear() == 1 and overlay.BOARD.items == []


# --------------------------------------------------------------------------- #
# The other modes: the target and the next action, the speed
# --------------------------------------------------------------------------- #

def test_simulation_shows_the_target_and_the_planned_action(tmp_path):
    session = open_session(tmp_path, "simulation")
    record = asyncio.run(session.run_step(session.owner, phases()))
    assert record.status == "simulated"
    assert overlay.BOARD.status["target"]["params"]["what"] == "Bold (mailer)"
    assert overlay.BOARD.status["next"]["prefix"] == overlay.PLANNED
    assert [item["kind"] for item in overlay.BOARD.items] == ["pointer"]


@pytest.mark.parametrize("speed, pause", [("fast", 0.0), ("balanced", 0.05), ("deliberate", 0.15)])
def test_the_next_action_is_shown_before_the_input_for_the_speed(tmp_path, monkeypatch, speed, pause):
    monkeypatch.setitem(overlay.SPEEDS, "balanced", 0.05)
    monkeypatch.setitem(overlay.SPEEDS, "deliberate", 0.15)
    session = open_session(tmp_path, "direct", speed=speed)
    log: list = []
    shown_at = []
    original = overlay.BOARD.changed

    def changed(push=True):
        shown_at.append(time.perf_counter())
        original(push)
    monkeypatch.setattr(overlay.BOARD, "changed", changed)
    record = asyncio.run(session.run_step(session.owner, phases(log=log)))
    assert record.status == "done"
    identify, execute = [entry for entry in log if entry[0] == "identify"], [entry for entry in log if entry[0] == "execute"]
    [(_, executed, items)] = execute
    assert any(item["kind"] == "pointer" and (item["x"], item["y"]) == (420, 310) for item in items)
    assert executed - shown_at[0] >= pause * 0.9                  # the next action in view that long before the input
    assert identify and identify[-1][1] >= shown_at[0] + pause * 0.9   # the target identified again AFTER the pause
    assert overlay.BOARD.status["last"]["prefix"] == overlay.DONE and overlay.BOARD.status["next"] is None


def test_switched_off_with_the_module_loaded_a_session_is_never_paced_nor_drawn(tmp_path):
    overlay.set_speed("deliberate")                                 # loaded and at its slowest
    session = open_session(tmp_path, "direct", on=False)
    started = time.perf_counter()
    record = asyncio.run(session.run_step(session.owner, phases()))
    assert record.status == "done" and time.perf_counter() - started < 0.5
    assert overlay.BOARD.items == [] and overlay.BOARD.status["next"] is None


def test_the_speed_is_the_owners_and_unknown_speeds_are_refused(tmp_path):
    open_session(tmp_path, "guide", speed="deliberate")
    assert overlay.BOARD.status["speed"] == "deliberate"
    assert overlay.set_speed("fast") and not overlay.set_speed("warp")
    open_session  # a later session keeps the owner's choice
    assert overlay.BOARD.status["speed"] == "fast"


# --------------------------------------------------------------------------- #
# The stop
# --------------------------------------------------------------------------- #

class FakeWindow:
    """overlay_window.Window's commands, timed (no process)."""

    def __init__(self):
        self.ready = True
        self.xids = frozenset({4194306, 6291460})
        self.calls: list = []
        self.items: list = []
        self.hidden = False

    def draw(self, items, bar):
        self.items = items
        self.calls.append(("draw", time.perf_counter(), len(items)))
        return True

    def hide(self, timeout):
        self.hidden = True
        self.calls.append(("hide", time.perf_counter()))
        return True

    def show(self):
        self.hidden = False
        self.calls.append(("show", time.perf_counter()))
        return True

    def shows(self):
        return bool(self.items) and not self.hidden

    def close(self):
        self.calls.append(("close", time.perf_counter()))


def test_a_stop_clears_the_ink_at_once_before_the_input_in_flight_ends(tmp_path):
    session = open_session(tmp_path, "direct")
    window = overlay.BOARD.window = FakeWindow()
    log: list = []

    async def run():
        task = asyncio.ensure_future(session.run_step(session.owner, phases(log=log, pause=0.5)))
        while not any(entry[0] == "execute" for entry in log):
            await asyncio.sleep(0.005)
        assert overlay.BOARD.items and window.items                 # the pointer on the target while it acts
        started = time.perf_counter()
        session.stop("button")
        cleared = time.perf_counter()
        assert overlay.BOARD.items == [] and window.items == []
        with pytest.raises(desk.SessionEnded):
            await task
        return started, cleared
    started, cleared = asyncio.run(run())
    draw_at = [at for name, at, *rest in window.calls if name == "draw" and rest == [0]][0]
    assert draw_at - started < 0.05 and cleared - started < 0.05    # instantly: not after the input's 0.5 s
    assert overlay.BOARD.last_stop_ms is not None and overlay.BOARD.last_stop_ms < 50
    assert overlay.BOARD.status["last"]["key"] == overlay.STOPPED


def test_a_stop_during_the_pause_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setitem(overlay.SPEEDS, "deliberate", 5.0)
    session = open_session(tmp_path, "direct", speed="deliberate")
    log: list = []

    async def run():
        task = asyncio.ensure_future(session.run_step(session.owner, phases(log=log)))
        while not overlay.BOARD.items:
            await asyncio.sleep(0.005)
        session.stop("double_escape")
        with pytest.raises(desk.SessionEnded):
            await asyncio.wait_for(task, 2)
    asyncio.run(run())
    assert [entry for entry in log if entry[0] == "execute"] == []
    assert overlay.BOARD.items == []


# --------------------------------------------------------------------------- #
# The frames' fence
# --------------------------------------------------------------------------- #

def test_the_fence_withdraws_the_ink_before_the_grab_and_shows_it_after():
    window = overlay.BOARD.window = FakeWindow()
    seen = []

    async def grab():
        seen.append(window.hidden)
        return "frame"
    assert asyncio.run(overlay.fenced(grab())) == "frame" and seen == [False]   # nothing shown: no hide at all
    assert window.calls == []
    overlay.BOARD.put([{"kind": "pointer", "x": 10, "y": 10}])
    window.calls.clear()
    assert asyncio.run(overlay.fenced(grab())) == "frame"
    assert seen[-1] is True and [call[0] for call in window.calls] == ["hide", "show"]
    assert overlay.fenced_sync(lambda: window.hidden) is True and not window.hidden
    assert overlay.BOARD.fence == 0


def test_the_interface_hides_its_ink_before_the_grab(monkeypatch):
    overlay.browser_view(True, 0)                                  # the interface draws ink
    acks = []

    def interface():                                              # it answers the fence after 30 ms
        while overlay.BOARD.fence == 0:
            time.sleep(0.002)
        time.sleep(0.03)
        acks.append(time.perf_counter())
        overlay.browser_view(True, overlay.BOARD.fence)
    threading.Thread(target=interface, daemon=True).start()
    grabbed = []
    overlay.fenced_sync(lambda: grabbed.append(time.perf_counter()))
    assert acks and grabbed[0] >= acks[0]                          # grabbed only once the ink was hidden
    overlay.browser_view(True, 0)
    started = time.perf_counter()
    overlay.fenced_sync(lambda: None)                              # an interface that never answers: 0.2 s at most
    assert time.perf_counter() - started < overlay.BROWSER_FENCE_S + 0.1
    overlay.browser_view(False, 0)
    started = time.perf_counter()
    overlay.fenced_sync(lambda: None)                              # nothing shown: no wait
    assert time.perf_counter() - started < 0.02


def test_the_overlays_windows_are_never_a_target(monkeypatch):
    from engine.tools.desktop import x11

    overlay.BOARD.window = FakeWindow()
    assert x11._attributes(None, 4194306) is None and x11._attributes(None, 6291460) is None


def test_the_x11_window_runs_only_where_its_frames_can_be_fenced():
    from engine.tools.desktop import overlay_window as ow

    section = SimpleNamespace(overlay_window="auto")
    assert ow.where(section, {}) == "no X display here"
    assert "Wayland" in ow.where(section, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"})
    assert "interface" in ow.where(SimpleNamespace(overlay_window="interface"), {"DISPLAY": ":0"})
    assert ow.where(SimpleNamespace(overlay_window="xwayland"), {"DISPLAY": ":0", "WAYLAND_DISPLAY": "w"}) in ("",
                                                                                                         ow.where(section, {"DISPLAY": ":0"}))
    assert ow.keys_of("clear=Ctrl+Alt+K bar=ctrl+alt+b bogus=x stop") == {"clear": "ctrl+alt+k", "bar": "ctrl+alt+b"}


def test_the_bar_is_in_the_interfaces_language():
    overlay.BOARD.language = "it"
    overlay.BOARD.set_status(mode="guide", next={"key": overlay.CLICK, "params": {"name": "Invia"},
                                                 "prefix": overlay.NEXT})
    bar = overlay.BOARD.bar()
    assert bar["lines"][0].startswith("Guida")
    assert bar["lines"][1] == "Prossima azione: Clicca “Invia”"
    assert bar["labels"]["stop"]
