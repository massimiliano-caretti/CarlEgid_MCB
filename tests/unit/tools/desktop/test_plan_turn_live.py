"""
DESK-11's streaming planner on a real X server: a PRIVATE Xvfb with its own session and accessibility buses
(scripts/bench/desktop_bench_display.py, a11y=True) and the GTK 4 fixture app of DESK-00, started and killed by each
test; the owner's screen, keyboard, mouse and accessibility bus are never touched. Skipped where Xvfb, xdotool, a GTK 4
Python or at-spi2-registryd is missing. A fake model writes the plan line by line; the real relay, runner, driver,
session, gate, AT-SPI reader and the fixture's own buttons run it.

  - In background: "Slow" pressed and its change awaited, then "Send" after the owner's card; Send shows nothing on
    screen, so its outcome is uncertain and is checked against the fixture's own sent counter (the witness) before
    anything else: sent once, never again; the expect line changed since the plan began: done, verified. The first
    input happens before the plan's last line is written
  - Guida: the same plan, no event at all reaches the fixture
"""

from __future__ import annotations

import asyncio
import os
import time

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench_display as display_module  # noqa: E402
from engine.tools.desktop import chat_mode  # noqa: E402
from engine.tools.desktop import session as desk  # noqa: E402
from tests.unit.tools.desktop.test_chat_desktop import CHAT, Permissions, make_context, make_settings  # noqa: E402

pytestmark = pytest.mark.skipif(bool(display_module.missing()) or bool(display_module.a11y_missing()),
                                reason="no Xvfb / xdotool / GTK 4 Python / at-spi2-registryd here")

PLAN = ["```desk", 'click "Slow" -> "Done / Fatto"', 'click "Send"', 'expect "Done / Fatto"', "done", "```"]


class Allowing(Permissions):
    """The ordinary permission of each acting step (the tool framework's dialog) granted, and counted."""

    def __init__(self):
        super().__init__("confirmed")
        self.ordinary: list[str] = []

    async def request(self, _chat, tool, _arguments, summary, _emit, **_options):
        self.ordinary.append(f"{tool}: {summary}")
        return True


class AnyApp(dict):
    """The fixture's own sent counter is the witness of whichever program name AT-SPI gives it."""

    def __init__(self, witness):
        super().__init__()
        self.witness = witness

    def get(self, _key, _default=None):
        return self.witness


@pytest.fixture
def live(monkeypatch, tmp_path):
    from engine.tools.desktop import chat_desktop, plan_desktop, targets

    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"), os.environ.get("AT_SPI_BUS_ADDRESS"))
    with display_module.PrivateDisplay(a11y=True) as screen:
        app = display_module.FixtureApp(screen, "A").start()
        resolver = targets.Resolver()
        monkeypatch.setattr(targets, "shared", lambda: resolver)
        monkeypatch.setattr(chat_desktop, "ENV", None)            # the session claims the private display
        monkeypatch.setattr(plan_desktop, "chat_desktop", chat_desktop)

        async def sent() -> str:
            return str(app.state().get("sent", 0))
        monkeypatch.setattr(plan_desktop, "WITNESSES", AnyApp(sent))
        settings = make_settings(tmp_path)
        settings.desktop_agent.streaming_planner = True
        try:
            yield screen, app, settings
        finally:
            desk.stop_all("test end")
            desk._LEASES.clear()
            chat_mode.forget_all()
            chat_desktop.forget(CHAT)
            resolver.reader.close()
            app.stop()
    assert (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"),
            os.environ.get("AT_SPI_BUS_ADDRESS")) == owner
    assert not screen.folder.exists()


def write(context, lines: list[str], gap: float = 0.15):
    from engine.tools.desktop import plan_run, plan_turn

    marks: list[float] = []

    async def go():
        relay = plan_turn.Relay(context, plan_run.TurnPlan())
        for line in lines:
            await asyncio.sleep(gap)
            marks.append(time.monotonic())
            relay.feed(line + "\n")
        return await relay.finish()
    return asyncio.run(go()), marks


def test_background_plan_runs_as_written_and_an_uncertain_send_is_checked_once(live):
    from engine.tools.desktop import plan_run

    screen, app, settings = live
    desk.set_chat(CHAT, True)
    chat_mode.set_mode(CHAT, "background", settings.desktop_agent)
    permissions = Allowing()
    run, marks = write(make_context(settings, permissions, goal="premi Slow e poi invia"), PLAN)
    state = app.state()
    assert state.get("slow_done") == 1 and state.get("sent") == 1, state
    assert len(permissions.asked) == 1                               # Send: the owner's card, once
    assert len(permissions.ordinary) == 1                            # Slow: the tool's ordinary permission
    send = run.results[1]
    assert send.status == plan_run.SENT and "witness went from 0 to 1" in send.detail, send
    assert run.end == plan_run.DONE and "changed since the plan began" in run.evidence, (run.end, run.evidence)
    assert run.first_input_at < marks[-1]                            # before the last line was written
    print(f"\nlive plan: {[(r.step.words(), r.status, r.ms) for r in run.results]}, first input "
          f"{plan_run.overlap_ms(run)} ms before the reply's end")


def test_guide_plan_sends_nothing_on_a_real_desktop(live):
    from engine.tools.desktop import plan_run

    screen, app, settings = live
    desk.set_chat(CHAT, True)
    since = time.monotonic_ns()
    run, _ = write(make_context(settings), PLAN, gap=0.02)
    time.sleep(0.3)
    assert [event for event in app.state().get("events", []) if event["t_ns"] >= since] == []
    assert run.end == plan_run.REPLAN or run.end == plan_run.GUIDED, (run.end, run.reason)
    assert app.state().get("sent", 0) == 0 and app.state().get("slow_clicks", 0) == 0
