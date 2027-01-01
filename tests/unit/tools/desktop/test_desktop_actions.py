"""
The full action set, verified (engine/tools/desktop/actions.py, DESK-08), on fakes: the drag is ONE program (press,
moves in steps, release) so a stop kills it and the release follows; modifiers held for an action are always
released, even when it fails; long text goes in chunks and a stop between two sends nothing more; the per-character
delay is never zero; text through an element's own interface is read back (a difference is reported, not hidden);
held inputs left by an action are released and said; windows, apps (localised names), folders, web addresses and
mail drafts (no recipient) are opened only as allowed; waits poll the state instead of sleeping a fixed time.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.desktop import actions, backends

LOCATED_FIELD = SimpleNamespace(element={"path": [0, 0, 0, 1], "title": "Notes", "role": "text", "name": "Body"},
                                editable=True, target=SimpleNamespace(app="notes", window="Notes", name="Body",
                                                                      role="text"), click_action="")


class Recorder:
    def __init__(self, answers=None):
        self.calls, self.answers = [], dict(answers or {})

    async def __call__(self, *args, timeout_s=0.0):
        self.calls.append(args)
        return self.answers.get(args[0], (0, ""))


class FakeX11:
    def __init__(self, held=((), ())):
        self._held, self.releases, self.at = held, 0, (0, 0)

    def held(self):
        return self._held

    def release_held(self):
        self.releases += 1
        held, self._held = self._held, ((), ())
        return held

    def pointer(self):
        return self.at

    def focused_window(self):
        return SimpleNamespace(title="Notes")


class TextReader:
    """A field's text through the reader's read / act requests."""

    def __init__(self, text="Hello", lose: bool = False):
        self.text, self.lose, self.calls = text, lose, []

    def call(self, request, timeout=5.0):
        self.calls.append(request["op"])
        if request["op"] == "read":
            return {"ok": True, "text": self.text, "states": ["editable", "focused"]}
        if request["op"] == "act" and request["kind"] == "insert":
            offset = len(self.text)
            if not self.lose:
                self.text += request["text"]
            return {"ok": True, "offset": offset}
        return {"ok": False, "error": "request"}


@pytest.fixture(autouse=True)
def no_display(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.setattr(backends, "input_refusal", lambda: "")


def direct(run=None, **options):
    return actions.Executor(mode="direct", run=run or Recorder(), x11=options.pop("x11", FakeX11()), **options)


def test_the_drag_is_one_program_pressing_moving_in_steps_and_releasing():
    run = Recorder()
    outcome = asyncio.run(direct(run).drag(10, 100, 10, 172))
    assert outcome.ok and outcome.inputs == 1 and len(run.calls) == 1
    argv = run.calls[0]
    assert argv[:5] == ("mousemove", "10", "100", "mousedown", "1") and argv[-2:] == ("mouseup", "1")
    moves = [argv[index + 1:index + 3] for index, word in enumerate(argv) if word == "mousemove"][1:]
    assert len(moves) == actions.DRAG_STEPS and moves[-1] == ("10", "172")
    assert [int(y) for _x, y in moves] == sorted(int(y) for _x, y in moves)              # it moves one way


def test_inputs_left_down_after_an_action_are_released_and_said():
    x11 = FakeX11(held=((37,), (1,)))
    outcome = asyncio.run(direct(x11=x11).click(5, 5))
    assert x11.releases == 1 and outcome.released == ((37,), (1,))
    assert "held inputs released afterwards: 1 keys, 1 buttons" in outcome.consequence


def test_modifiers_are_always_released_even_when_the_action_fails():
    run = Recorder()
    executor = direct(run)

    async def broken():
        raise RuntimeError("the app crashed")
    with pytest.raises(RuntimeError):
        asyncio.run(executor.with_modifiers(("ctrl", "shift"), broken))
    assert run.calls == [("keydown", "ctrl"), ("keydown", "shift"), ("keyup", "shift"), ("keyup", "ctrl")]
    assert executor.held_modifiers == []
    run.calls.clear()
    asyncio.run(executor.with_modifiers(("shift",), lambda: executor.click(3, 4)))
    assert run.calls[0] == ("keydown", "shift") and run.calls[-1] == ("keyup", "shift")


def test_long_text_goes_in_chunks_never_with_a_zero_delay():
    run = Recorder()
    text = "à" * 150 + "\nÈ"
    outcome = asyncio.run(direct(run).type_text(text, app="slowapp"))
    types = [call for call in run.calls if call[0] == "type"]
    assert [len(call[-1]) for call in types] == [64, 64, 22]
    assert ("key", "--", "Return") in run.calls and ("key", "--", "shift+U00C8") in run.calls
    assert all(call[2] == "20" for call in types) and outcome.ok
    actions.TYPE_DELAYS["fastapp"] = 0                         # a measured zero still types with 1 ms
    try:
        run.calls.clear()
        asyncio.run(direct(run).type_text("abc", app="fastapp"))
        assert run.calls[0][2] == "1"
    finally:
        actions.TYPE_DELAYS.pop("fastapp")


def test_a_stop_between_two_chunks_sends_nothing_more(monkeypatch):
    run = Recorder()
    refusals = iter(["", "", "refused: the desktop was stopped (button)"])
    monkeypatch.setattr(backends, "input_refusal", lambda: next(refusals, "refused: stopped"))
    with pytest.raises(actions.InputRefused, match="stopped"):
        asyncio.run(direct(run).type_text("x" * 200))
    assert len(run.calls) == 1                                 # the guard, the first chunk, then the stop


def test_text_through_the_elements_interface_is_read_back():
    reader = TextReader("Hello")
    executor = actions.Executor(mode="background", scope_apps=frozenset({"notes"}), run=Recorder(), reader=reader,
                                x11=FakeX11())
    outcome = asyncio.run(executor.element_type(LOCATED_FIELD, " world"))
    assert outcome.ok and outcome.verified and reader.text == "Hello world" and outcome.consequence == \
        "the text was read back"
    lost = actions.Executor(mode="background", scope_apps=frozenset({"notes"}), reader=TextReader("Hi", lose=True),
                            x11=FakeX11())
    failed = asyncio.run(lost.element_type(LOCATED_FIELD, "!"))
    assert not failed.ok and not failed.verified and "differs" in failed.consequence
    run = Recorder()
    typed = asyncio.run(direct(run, reader=TextReader("")).type_text("ciao", LOCATED_FIELD))
    assert typed.verified and run.calls == []                  # direct mode: the element's text, no key sent


def test_windows_are_found_by_their_exact_title_and_checked_after():
    run = Recorder({"search": (0, "4242\n"), "getwindowgeometry": (0, "X=10\nY=20\nWIDTH=300\nHEIGHT=200\n")})
    executor = direct(run)
    moved = asyncio.run(executor.move_window("Notes", 10, 20))
    assert moved.ok and moved.verified and ("windowmove", "--sync", "4242", "10", "20") in run.calls
    sized = asyncio.run(executor.resize_window("Notes", 300, 200))
    assert sized.verified
    focused = asyncio.run(executor.focus_window("Notes"))
    assert focused.verified and "the focus is in \"Notes\"" in focused.consequence
    two = Recorder({"search": (0, "1\n2\n")})
    with pytest.raises(LookupError, match="2 windows"):
        asyncio.run(direct(two).focus_window("Notes"))


def test_apps_folders_addresses_and_drafts_open_only_as_allowed(tmp_path):
    launched = []

    async def launch(argv):
        launched.append(argv)
        return 0, "started"
    executor = direct(launch=launch)
    assert not asyncio.run(executor.open_url("file:///etc/passwd")).ok
    assert asyncio.run(executor.open_url("https://example.org/a")).ok
    assert not asyncio.run(executor.open_folder(str(tmp_path / "missing"))).ok
    assert asyncio.run(executor.open_folder(str(tmp_path))).ok
    asyncio.run(executor.mail_draft("Report", "Hello, world"))
    assert launched[-1][1].startswith("mailto:?subject=Report&body=Hello%2C%20world")      # no recipient
    applications = tmp_path / "share" / "applications"
    applications.mkdir(parents=True)
    (applications / "org.example.Calc.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Calculator\nName[it]=Calcolatrice\nExec=calc\n", encoding="utf-8")
    (applications / "hidden.desktop").write_text("[Desktop Entry]\nType=Application\nName=Calcolatrice\n"
                                                 "NoDisplay=true\n", encoding="utf-8")
    folders = [tmp_path / "share"]
    assert actions.desktop_entry("calcolatrice", "it_IT", folders) == "org.example.Calc"
    assert actions.desktop_entry("Calculator", "", folders) == "org.example.Calc"
    assert actions.desktop_entry("Spreadsheet", "", folders) is None


def test_waits_poll_the_state_and_give_up_at_their_deadline():
    values = iter([False, False, "done"])
    outcome = asyncio.run(direct().wait_until(lambda: next(values), timeout_s=5, what="the status"))
    assert outcome.ok and outcome.verified and outcome.inputs == 0
    late = asyncio.run(direct().wait_until(lambda: False, timeout_s=0.12))
    assert not late.ok and "did not happen" in late.detail


def test_verbs_are_their_keys():
    run = Recorder()
    asyncio.run(direct(run).verb("next_tab"))
    asyncio.run(direct(run).verb("zoom_in"))
    assert run.calls == [("key", "--", "ctrl+Tab"), ("key", "--", "ctrl+plus")]
    with pytest.raises(ValueError):
        asyncio.run(direct(run).verb("format_disk"))


def test_a_pending_confirmation_or_a_stop_refuses_every_input(monkeypatch):
    run = Recorder()
    monkeypatch.setattr(backends, "input_refusal", lambda: "refused: a desktop confirmation is waiting")
    for call in (direct(run).click(1, 1), direct(run).drag(1, 1, 2, 2), direct(run).keys("a")):
        with pytest.raises(actions.InputRefused):
            asyncio.run(call)
    assert run.calls == []
