"""
DESK-08's stable keyboard map (engine/tools/desktop/keymap.py), offline: x11 is replaced by a fake map, nothing
connects to any X server. Typing a character the keyboard lacks binds it (with its capital) BEFORE xdotool starts,
once for the whole typing, and gives the keycode back only GRACE_S after the last typing; a keycode bound on another
display is never given back on this one. The live check (a private Xvfb, task E8's text) is in
test_desktop_actions_live.py.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.tools.desktop import control, keymap, x11


class FakeMap:
    """The server's map for the keysyms bound here: {keycode: pair}."""

    def __init__(self):
        self.bound: dict[int, tuple[int, int]] = {}
        self.changes = 0
        self.unbound: list[int] = []

    def bind(self, pairs):
        on_map = {sym for pair in self.bound.values() for sym in pair}
        wanted = [pair for pair in pairs if not set(pair) & on_map]
        if not wanted:
            return {}
        self.changes += 1
        found = {}
        for pair in wanted:
            code = 255 - len(self.bound) - len(found)
            found[code] = pair
        self.bound.update(found)
        return found

    def unbind(self, bound):
        mine = [code for code, pair in bound.items() if self.bound.get(code) == pair]
        self.unbound += mine
        self.bound = {code: pair for code, pair in self.bound.items() if code not in mine}
        return mine


@pytest.fixture
def fake_map(monkeypatch):
    fake = FakeMap()
    monkeypatch.setattr(x11, "bind_keysyms", fake.bind)
    monkeypatch.setattr(x11, "unbind_keycodes", fake.unbind)
    monkeypatch.setenv("DISPLAY", ":97")                    # a name only: the fake answers
    monkeypatch.setattr(keymap, "GRACE_S", 0.05)
    keymap._BOUND.clear()
    keymap._DISPLAY[0] = ""
    keymap._USERS = 0
    yield fake
    keymap.release()


def test_the_foreign_characters_of_an_xdotool_typing():
    assert control._foreign_characters(("type", "--delay", "20", "--", "Caffè e tè, ÀÈ")) == "èèÀÈ"
    assert control._foreign_characters(("key", "--", "shift+U00C0")) == "À"
    assert control._foreign_characters(("key", "--", "Return")) == ""
    assert control._foreign_characters(("type", "--", "plain ascii")) == ""
    assert control._foreign_characters(("mousemove", "1", "2")) == ""


def test_a_character_and_its_capital_are_bound_once_and_given_back_after_the_grace(fake_map):
    import time

    assert keymap.hold("àè") == 4                           # à/À and è/È: two keycodes, four keysyms
    assert keymap.hold("à") == 0 and fake_map.changes == 1  # already bound: the map does not change again
    keymap.let_go()
    assert fake_map.unbound == []                           # another typing is still going on
    keymap.let_go()
    time.sleep(0.2)
    assert sorted(fake_map.unbound) == [254, 255] and keymap._BOUND == {}


def test_a_new_typing_within_the_grace_keeps_the_keycodes(fake_map):
    import time

    keymap.hold("ç")
    keymap.let_go()
    keymap.hold("ç")                                        # within the grace: the timer is cancelled
    time.sleep(0.2)
    assert fake_map.unbound == [] and fake_map.changes == 1
    keymap.let_go()


def test_a_keycode_bound_on_another_display_is_never_given_back_here(fake_map, monkeypatch):
    keymap.hold("ñ")
    monkeypatch.setenv("DISPLAY", ":98")                    # the display changed (the bench's next private one)
    keymap.let_go()
    keymap.release()
    assert fake_map.unbound == []


def test_an_x_server_restarted_under_the_same_name_gets_its_keys_bound_again(fake_map):
    keymap.hold("ò")
    fake_map.bound.clear()                                  # the server behind the display name is a new one
    assert keymap.hold("ò") == 2 and fake_map.changes == 2  # bound again: the map is asked every typing
    keymap.let_go()
    keymap.let_go()


def test_a_keycode_someone_else_changed_is_never_given_back(fake_map):
    keymap.hold("ù")
    code = next(iter(fake_map.bound))
    fake_map.bound[code] = (0x61, 0x41)                     # now carries another key: not ours any more
    keymap.let_go()
    keymap.release()
    assert fake_map.unbound == []


def test_no_display_binds_nothing(fake_map, monkeypatch):
    monkeypatch.delenv("DISPLAY")
    assert keymap.hold("é") == 0 and fake_map.changes == 0
    keymap.let_go()


def test_xdotool_types_after_the_binding_and_lets_go_after(fake_map, monkeypatch):
    order = []

    async def fake_run(*args, timeout_s=0):
        order.append(("xdotool", dict(keymap._BOUND)))
        return 0, ""
    monkeypatch.setattr(control, "_run_xdotool", fake_run)
    assert asyncio.run(control.run_xdotool("type", "--delay", "20", "--", "perché")) == (0, "")
    assert order and order[0][1]                            # the keysyms were on the map before xdotool ran
    assert x11.keysym_for("é") in next(iter(order[0][1].values()))
    assert keymap._USERS == 0
    asyncio.run(control.run_xdotool("type", "--", "plain"))
    assert fake_map.changes == 1                            # ASCII alone never touches the map
