"""
DESK-09's instant commands on a real X server: a PRIVATE Xvfb with its own session and accessibility buses
(scripts/bench/desktop_bench_display.py, a11y=True) and the GTK 4 fixture app of DESK-00, started and killed by each
test; the owner's screen, keyboard, mouse and accessibility bus are never touched. Skipped where Xvfb, xdotool, a GTK 4
Python or at-spi2-registryd is missing. The command goes from the words (instant_grammar) through the real session,
gate, target reading (AT-SPI, X11) and xdotool (instant_steps), as a chat turn runs it, without the chat runner.

  - guide: "scorri in basso", "premi ctrl+s", "clicca": the fixture sees no event at all, the pointer does not move
  - direct: "scrivi la frase scorri in basso" types exactly that text into the editor, "premi ctrl+s" saves it,
    "clicca" on Send waits for the owner's card, then presses it; the time from the words to the input is measured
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
from engine.tools.desktop import instant_grammar as grammar  # noqa: E402
from engine.tools.desktop import session as desk  # noqa: E402
from tests.unit.tools.desktop.test_chat_desktop import CHAT, Permissions, make_context, make_settings  # noqa: E402

pytestmark = pytest.mark.skipif(bool(display_module.missing()) or bool(display_module.a11y_missing()),
                                reason="no Xvfb / xdotool / GTK 4 Python / at-spi2-registryd here")


@pytest.fixture
def live(monkeypatch, tmp_path):
    from engine.tools.desktop import chat_desktop, targets, x11

    owner = (os.environ.get("DISPLAY"), os.environ.get("WAYLAND_DISPLAY"), os.environ.get("AT_SPI_BUS_ADDRESS"))
    with display_module.PrivateDisplay(a11y=True) as screen:
        app = display_module.FixtureApp(screen, "A").start()
        resolver = targets.Resolver()
        monkeypatch.setattr(targets, "shared", lambda: resolver)
        monkeypatch.setattr(chat_desktop, "ENV", None)            # the session claims the private display
        settings = make_settings(tmp_path)
        try:
            yield screen, app, settings, x11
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


def _settle(app, field: str, expected, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if app.state().get(field) == expected:
            return True
        time.sleep(0.02)
    return app.state().get(field) == expected


def command(words: str, context) -> tuple:
    """The words as a chat turn runs them: parsed, then one step; (result, ms from the words to the input)."""
    from engine.tools.desktop import instant_steps

    started = time.monotonic()
    parsed = grammar.interpret(words, grammar.Moment(app="", now=started))
    assert parsed is not None, words
    result = asyncio.run(instant_steps.run(parsed, None, context, words))
    return result, (result.action_at - started) * 1000 if result.action_at else None


def test_guide_sends_nothing_on_a_real_desktop(live):
    screen, app, settings, x11 = live
    desk.set_chat(CHAT, True)
    context = make_context(settings)
    since, pointer = time.monotonic_ns(), x11.pointer()
    for words in ("scorri in basso", "premi ctrl+s", "clicca"):
        result, to_input = command(words, context)
        assert result.status == "guided" and to_input is None, (words, result.status)
    time.sleep(0.3)
    assert [event for event in app.state().get("events", []) if event["t_ns"] >= since] == []
    assert x11.pointer() == pointer


def test_direct_dictation_keys_and_a_confirmed_click(live):
    screen, app, settings, x11 = live
    from engine.tools.desktop import modes

    if not modes.takeover_detectable()[0]:
        pytest.skip("this X server has no XInput2")
    settings.desktop_agent.direct_control = True
    x, y = app.centre("editor")
    screen.xdotool("mousemove", str(x), str(y), "click", "1")      # the owner's own focus, before the command
    time.sleep(0.3)
    desk.set_chat(CHAT, True)
    chat_mode.set_mode(CHAT, "direct", settings.desktop_agent)
    permissions = Permissions("confirmed")
    context = make_context(settings, permissions)
    typed, typed_ms = command("scrivi la frase scorri in basso", context)
    assert typed.status == "done", typed.status
    assert _settle(app, "editor", "scorri in basso")                  # only the text, never a scroll
    saved, saved_ms = command("premi ctrl+s", context)
    assert saved.status == "done" and _settle(app, "saved_text", "scorri in basso")
    scrolled, scroll_ms = command("scorri in basso", context)
    assert scrolled.status == "done", scrolled.status
    sx, sy = app.centre("send")
    screen.xdotool("mousemove", str(sx), str(sy))
    time.sleep(0.2)
    clicked, click_ms = command("clicca", context)
    assert clicked.status == "done" and _settle(app, "sent", 1) and len(permissions.asked) == 1
    assert x11.held() == ([], [])
    print(f"\nwords -> input (ms): type {typed_ms:.1f}, keys {saved_ms:.1f}, scroll {scroll_ms:.1f}, "
          f"click after the card {click_ms:.1f}")
