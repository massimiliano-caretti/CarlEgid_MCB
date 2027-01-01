"""
Target selection, cheapest reliable source first (engine/tools/desktop/targets.py, DESK-07), against a fake AT-SPI
desktop read through the REAL reader operations (atspi_reader.py: at, focus, dump, read, act) and a fake OCR: a
label inside a button stands for the button; AT-SPI first, OCR only where AT-SPI cannot tell, a bare pixel last and
unidentified (the gate asks); a private program is never read by OCR; two "Save" buttons produce a numbered question;
a button swapped under the pointer between plan and act is never clicked (fence, and a session step ends "stale");
the reading program of this computer answers one request per line, is replaced when the display changes and ends
when idle.
"""

from __future__ import annotations

import asyncio
import sys
import time
from types import SimpleNamespace

import pytest

from engine.tools.desktop import atspi_reader, gate, targets
from tests.support.fake_atspi import SHOWING, FakeAccessible, FakeAtspi, app

WINDOW = SimpleNamespace(window=7, title="Draft - Mail", app="Mail", pid=101, x=100, y=200, width=400, height=300)


def mail_desktop() -> FakeAtspi:
    send = FakeAccessible("push button", "Send", actions=["click"], bounds=(8, 50, 80, 30),
                          children=[FakeAccessible("label", "Send", text="Send", bounds=(20, 55, 40, 20))])
    frame = FakeAccessible("frame", "Draft - Mail", states=(*SHOWING, "active"), children=[
        FakeAccessible("panel", bounds=(0, 0, 400, 300), children=[
            FakeAccessible("text", "To", editable=True, text="", bounds=(8, 8, 384, 30),
                           states=(*SHOWING, "focusable", "focused", "single-line")),
            send,
            FakeAccessible("push button", "Save", actions=["click"], bounds=(96, 50, 80, 30)),
            FakeAccessible("push button", "Save", actions=["click"], bounds=(184, 50, 80, 30)),
            FakeAccessible("text", "Body", editable=True, text="Hello", bounds=(8, 90, 384, 150),
                           states=(*SHOWING, "focusable", "multi-line")),
            FakeAccessible("label", "  ≡  Alpha", text="  ≡  Alpha", bounds=(8, 250, 384, 30))])])
    return FakeAtspi([app("Mail", 101, frame)])


class FakeReader:
    """The reader's own request handling on a fake desktop (what the --serve program answers)."""

    def __init__(self, fake: FakeAtspi):
        self.fake, self.calls = fake, []

    def where(self) -> str:
        return "a fake"

    def call(self, request: dict, timeout: float = 5.0) -> dict:
        self.calls.append(request["op"])
        return atspi_reader.handle_request(self.fake, request)

    def close(self) -> None:
        pass


class FakeOcr:
    def __init__(self, words=()):
        self.words_found, self.boxes = list(words), []

    def words(self, box):
        self.boxes.append(box)
        return self.words_found


def resolver(fake=None, ocr=None, window=WINDOW, sources=targets.SOURCE_ORDER):
    return targets.Resolver(FakeReader(fake or mail_desktop()), ocr=ocr or FakeOcr(), window_at=lambda x, y: window,
                            focused=lambda: window, origin=lambda _window: (window.x, window.y) if window else None,
                            sources=sources)


@pytest.fixture(autouse=True)
def no_display(monkeypatch):
    monkeypatch.delenv("DISPLAY", raising=False)               # nothing here may reach an X server
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)


# --------------------------------------------------------------------------- #
# The sources, in order
# --------------------------------------------------------------------------- #

def test_a_point_on_a_buttons_label_names_the_button_through_atspi():
    found = resolver().at_point(100 + 30, 200 + 60)            # on the "Send" label inside the button
    assert found.source == targets.ATSPI and found.target.role == "push button" and found.target.name == "Send"
    assert found.identity.element == "0/0/0/1" and found.identity.point == (130, 260)
    assert found.box == (108, 250, 80, 30) and found.centre() == (148, 265) and found.click_action == "click"
    assert gate.decide(gate.DesktopAction("click", found.target)).verdict == gate.CONFIRM   # sends: still confirmed


def test_a_plain_element_is_identified_and_asks_no_confirmation():
    found = resolver().at_point(100 + 50, 200 + 260)            # the list row
    assert found.target.role == "label" and targets.normalise(found.target.name) == "alpha"
    assert gate.decide(gate.DesktopAction("click", found.target)).verdict == gate.ASK
    body = resolver().at_point(100 + 50, 200 + 120)
    assert body.target.multiline is True and body.editable and body.text == "Hello"
    assert gate.decide(gate.DesktopAction("type", body.target, text="a\nb")).verdict == gate.ASK   # a newline: fine


def test_only_the_branches_holding_the_point_are_read():
    fake = mail_desktop()
    reader = FakeReader(fake)
    found = targets.Resolver(reader, window_at=lambda x, y: WINDOW, origin=lambda _w: (100, 200)).at_point(130, 260)
    assert found.target.name == "Send" and reader.calls == ["windows", "at"]
    assert set(fake.read_texts) <= {"Send"}                    # the body's text was never read


def test_the_focus_is_the_focused_element():
    found = resolver().at_focus()
    assert found.target.role == "text" and found.target.name == "To" and found.target.source == targets.FOCUS
    assert found.target.multiline is False
    assert gate.decide(gate.DesktopAction("key", found.target, keys="Return")).verdict == gate.CONFIRM


def test_ocr_names_the_target_only_where_atspi_cannot_and_only_a_word_under_the_point():
    words = [targets.Word("Delete", 96.0, (300, 400, 40, 12), (1, 1, 1)),
             targets.Word("Retry", 95.0, (360, 400, 30, 12), (1, 1, 2)),
             targets.Word("Fade", 20.0, (420, 400, 30, 12), (1, 1, 3))]
    ocr = FakeOcr(words)
    nothing = FakeAtspi([])                                     # a program without accessibility
    found = resolver(nothing, ocr).at_point(310, 405)
    assert found.source == targets.OCR and found.target.name == "Delete" and found.target.role == ""
    assert gate.decide(gate.DesktopAction("click", found.target)).verdict == gate.CONFIRM
    assert resolver(nothing, ocr).at_point(370, 405).target.name == "Retry"
    low = resolver(nothing, ocr).at_point(430, 405)             # a word read with low confidence names nothing
    assert low.source == targets.PIXEL and not low.identified
    off = resolver(nothing, ocr).at_point(150, 250)             # an icon / an empty area: no word there
    assert off.source == targets.PIXEL and not off.identified
    assert gate.decide(gate.DesktopAction("click", off.target)).verdict == gate.CONFIRM
    box = ocr.boxes[0]                                          # the crop stays inside the window under the point
    assert box[0] >= WINDOW.x and box[1] >= WINDOW.y and box[0] + box[2] <= WINDOW.x + WINDOW.width


def test_a_private_program_is_never_read_by_ocr():
    ocr = FakeOcr([targets.Word("Unlock", 99.0, (300, 400, 40, 12), (1, 1, 1))])
    vault = SimpleNamespace(window=9, title="Passwords", app="KeePassXC", pid=5, x=0, y=0, width=800, height=600)
    found = resolver(FakeAtspi([]), ocr, window=vault).at_point(310, 405)
    assert found.source == targets.PIXEL and ocr.boxes == []


def test_without_any_window_the_target_is_a_bare_unidentified_point():
    found = resolver(window=None).at_point(5, 5)
    assert found.source == targets.PIXEL and not found.identified and found.identity.point == (5, 5)


# --------------------------------------------------------------------------- #
# Ambiguity and stale targets
# --------------------------------------------------------------------------- #

def test_two_save_buttons_produce_a_question_never_a_pick():
    with pytest.raises(targets.AmbiguousTarget) as asked:
        resolver().by_label("Save")
    assert len(asked.value.candidates) == 2
    question = asked.value.question()
    assert "1. push button \"Save\"" in question and "2. push button \"Save\"" in question
    one = resolver().by_label("send")                           # the label inside the button is the same target
    assert one.target.role == "push button" and one.identity.element == "0/0/0/1"
    with pytest.raises(targets.TargetNotFound):
        resolver().by_label("Archive")


def test_a_button_swapped_under_the_pointer_is_stale():
    fake = mail_desktop()
    finder = resolver(fake)
    planned = finder.at_point(130, 260)
    assert finder.fence(planned) == ""                          # nothing changed: still the same target
    panel = fake.desktop.children[0].children[0].children[0]
    panel.children[1] = FakeAccessible("push button", "Delete", actions=["click"], bounds=(8, 50, 80, 30))
    why = finder.fence(planned)
    assert "relabelled" in why
    assert finder.version >= 2                                  # every fence is a new observation


def test_a_session_step_on_a_swapped_button_is_not_executed(tmp_path):
    from engine.tools.desktop import session as desk

    fake = mail_desktop()
    finder = resolver(fake)
    executed = []
    settings = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0,
                                                             direct_control=True),
                               paths=SimpleNamespace(data_dir=tmp_path))
    desk.set_chat("chat-t", True)
    scope = desk.SessionScope(frozenset({"mail"}), frozenset({"click"}), 5, goal="archive the draft",
                              mode="direct")

    async def scenario():
        session = await desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, "chat-t"), scope,
                                          env={"DISPLAY": ":88"}, xinput2=lambda: True)
        try:
            async def observe():
                return desk.Observation(finder.observe())

            async def plan(_observation):
                located = finder.at_point(100 + 50, 200 + 260)        # the "Alpha" row: a plain click
                panel = fake.desktop.children[0].children[0].children[0]
                panel.children[5] = FakeAccessible("push button", "Erase all", actions=["click"],
                                                   bounds=(8, 250, 384, 30))  # swapped before the act
                return desk.PlannedStep(gate.DesktopAction("click", located.target), {"x": 150, "y": 460},
                                        "click Alpha", located.identity)

            async def execute(_step):
                executed.append(1)
                return desk.Execution(True)

            async def verify(_step, _execution):
                return desk.Verification(True)

            async def identify(step):
                return finder.at_point(*step.identity.point).identity if finder.observe() else None
            return await session.run_step(session.owner, desk.StepPhases(observe, plan, execute, verify,
                                                                        identify=identify))
        finally:
            session.cancel("test end")
    record = asyncio.run(scenario())
    assert record.decision.verdict == gate.ASK                       # a plain click: the gate alone would let it run
    assert record.status == "stale" and "relabelled" in record.refusal and executed == []
    desk._LEASES.clear()


# --------------------------------------------------------------------------- #
# The reader's new operations, on the fake desktop
# --------------------------------------------------------------------------- #

def test_the_reader_inserts_at_the_caret_and_reads_back_never_a_password():
    fake = mail_desktop()
    body = {"path": [0, 0, 0, 4], "title": "Draft - Mail", "role": "text", "name": "Body"}
    answer = atspi_reader.handle_request(fake, {"op": "act", **body, "kind": "insert", "text": " world", "offset": 5})
    assert answer == {"ok": True, "offset": 5}
    assert atspi_reader.handle_request(fake, {"op": "read", **body})["text"] == "Hello world"
    secret = FakeAtspi([app("Bank", 7, FakeAccessible("frame", "Login", children=[
        FakeAccessible("password text", "PIN", editable=True, text="12345")]))])
    read = atspi_reader.handle_request(secret, {"op": "read", "path": [0, 0, 0], "title": "Login",
                                                "role": "password text", "name": "PIN"})
    assert read["ok"] and read["text"] == "" and "12345" not in str(read)
    changed = atspi_reader.handle_request(fake, {"op": "read", **{**body, "name": "Other"}})
    assert changed["error"] == "changed"


def test_dump_with_bounds_gives_window_boxes():
    dump = atspi_reader.handle_request(mail_desktop(), {"op": "dump", "path": [0, 0], "title": "Draft - Mail",
                                                        "bounds": True})
    boxes = {node["name"]: node.get("bounds") for node in dump["nodes"]}
    assert boxes["To"] == [8, 8, 384, 30] and boxes["Body"] == [8, 90, 384, 150]
    plain = atspi_reader.handle_request(mail_desktop(), {"op": "dump", "path": [0, 0], "title": "Draft - Mail"})
    assert all("bounds" not in node for node in plain["nodes"])     # app capture's dump is as before


# --------------------------------------------------------------------------- #
# The reading program of this computer
# --------------------------------------------------------------------------- #

def test_the_serving_reader_answers_per_line_restarts_for_another_display_and_ends_when_idle(monkeypatch):
    client = targets.ReaderClient(python=sys.executable, idle_s=30.0, atspi=False)
    try:
        answer = client.call({"op": "windows"})
        first = client._process
        assert answer["error"] in ("no_atspi",) or "windows" in answer     # CarlEgid's env has no gi: it says so
        assert first is not None and first.poll() is None
        assert client.call({"op": "nope"})["error"] in ("no_atspi", "request")
        assert client._process is first                                    # one program for many requests
        monkeypatch.setenv("DISPLAY", ":4242")                             # another display: another program
        client.call({"op": "windows"})
        assert client._process is not first and first.poll() is not None
    finally:
        client.close()
    assert client._process is None
    idle = targets.ReaderClient(python=sys.executable, idle_s=0.2, atspi=False)
    idle.call({"op": "windows"})
    process = idle._process
    deadline = time.monotonic() + 10
    while process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert process.poll() == 0                                             # it ended by itself
    idle.close()


def test_no_reader_here_says_so():
    client = targets.ReaderClient(python="", atspi=False)          # no binding here, no Python of the system with it
    assert client.where() == "" and client.call({"op": "windows"})["error"] == "no_atspi"


def test_ocr_parses_tesseract_tsv_and_scales_back():
    tsv = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
           "5\t1\t1\t1\t1\t1\t20\t10\t58\t20\t96.5\tSend\n"
           "5\t1\t1\t1\t1\t2\t100\t10\t40\t20\t-1\t \n")
    ran = []

    def run(argv, input, capture_output, timeout):
        ran.append(argv)
        return SimpleNamespace(stdout=tsv.encode(), returncode=0)
    ocr = targets.Ocr(grab=lambda box: b"png", run=run, which=lambda name: "/usr/bin/tesseract")
    ocr._langs = "eng+ita"
    words = ocr.words((100, 200, 300, 50))
    assert words == [targets.Word("Send", 96.5, (110, 205, 29, 10), (1, 1, 1))]
    assert ran[0][:3] == ["tesseract", "stdin", "stdout"] and "tsv" in ran[0]
    assert targets.Ocr(which=lambda name: None).words((0, 0, 10, 10)) == []

