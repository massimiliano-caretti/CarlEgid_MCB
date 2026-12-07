"""
Every answer reaches the avatar's lips (REGRESSION 17/11: "perché l'avatar, la foto animata, non vocalizza più?"), in
headless Chrome on the REAL page (index.html + main.js) against a stand-in engine (tests/support/stub_engine_web.py,
her photo avatar reachable, a fake microphone that 'speaks'); skipped without a browser.

With her window shown, whatever her speaker says, an answer must reach POST /api/avatar-photo/speech (speaker green:
the avatar's voice too, /api/speech/synthesize; grey: the lips only, no synthesis), for the four speaker / microphone
combinations, her window in the page and out of the browser, an answer to a typed message, to a spoken one (the
microphone's voice conversation) and around the composer's voice conversation button. And the three live causes:
  - her microphone turned grey while she was still thinking ended the voice conversation with voiceOutput.stop(),
    which threw away the reading of the answer under way: neither voice nor lips (the 12:18 turn);
  - a chat reopened while she was answering (the reattached turn) was never read: speechStreaming stayed false
    (the 12:20 turn, followed again at 12:20:48 and answered at 12:24);
  - a withdrawn answer (message_withdrawn) left its unread words in the reading, said with the next answer.
"""

from __future__ import annotations

import json
import time

import pytest

from tests.interface.test_composer_plus import INTERFACE
from tests.support.stub_engine_web import ANSWER, StubEngine, speech_wav

playwright = pytest.importorskip("playwright.sync_api")

ARGS = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"]
COMBOS = [(True, True), (True, False), (False, True), (False, False)]        # (speaker green, microphone green)
HEARD = "ciao CarlEgid come stai"


class Session:
    """One page of the real interface with her window shown, the switches as asked, in the page or out of it."""

    def __init__(self, p, engine: StubEngine, wav, speaker: bool, mic: bool, popout: bool) -> None:
        self.engine = engine
        args = [*ARGS, f"--use-file-for-fake-audio-capture={wav}"]
        self.browser = None
        for options in ({}, {"channel": "chrome"}):
            try:
                self.browser = p.chromium.launch(args=args, **options)
                break
            except Exception as exc:                             # no browser build installed
                reason = exc
        if self.browser is None:
            pytest.skip(f"headless Chromium not available: {reason}")
        context = self.browser.new_context(permissions=["microphone"], viewport={"width": 1300, "height": 850})
        prefs = {"companion": True, "companionSpeaker": speaker, "companionMic": mic, "voiceInterrupt": "off"}
        context.add_init_script("if (!sessionStorage.getItem('seeded')) { sessionStorage.setItem('seeded', '1');"
                                f" localStorage.setItem('carlegid.preferences', {json.dumps(json.dumps(prefs))}); }}")
        self.page = context.new_page()
        self.page.goto(f"{engine.url}/index.html")
        self.page.wait_for_selector(".companion-panel iframe.companion-photo", state="attached", timeout=15000)
        if popout:
            if not self.page.evaluate("Boolean(window.documentPictureInPicture)"):
                self.close()
                pytest.skip("this Chrome has no Document Picture-in-Picture")
            self.page.click(".companion-popout")
            self.page.wait_for_function("Boolean(window.documentPictureInPicture.window)", timeout=5000)
        self.page.wait_for_timeout(800)

    def close(self) -> None:
        self.browser.close()

    def mark(self) -> int:
        return len(self.engine.log())

    def since(self, mark: int, path: str) -> list[dict]:
        return [r for r in self.engine.log()[mark:] if r["path"] == path]

    def wait_for(self, test, seconds: float = 20.0) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if test():
                return True
            self.page.wait_for_timeout(100)
        return False

    def settle(self, mark: int, seconds: float = 30.0) -> None:
        """Until her mouth has stopped (the last lips call says active false) and nothing moved for a while."""
        def quiet():
            lips = self.since(mark, "/api/avatar-photo/speech")
            idle = not self.page.evaluate("document.title.startsWith('⏳')")      # chat_controller.setBusy
            return bool(lips) and lips[-1]["body"].get("active") is False and \
                time.monotonic() - lips[-1]["at"] > 1.2 and idle
        self.wait_for(quiet, seconds)

    def type(self, text: str = "ciao CarlEgid") -> None:
        box = self.page.locator("#composer textarea").first
        box.fill(text)
        box.press("Enter")

    def answered(self, mark: int, speaker: bool, what: str) -> None:
        """The answer after `mark` reached the avatar's lips; its voice only with the speaker green."""
        assert self.wait_for(lambda: self.since(mark, "/api/chat")), f"{what}: nothing was sent"
        reached = self.wait_for(lambda: any(r["body"].get("active") for r in self.since(mark, "/api/avatar-photo/speech")))
        assert reached, f"{what}: the answer never reached /api/avatar-photo/speech"
        self.settle(mark)
        spoken = [r["body"]["text"] for r in self.since(mark, "/api/speech/synthesize")]
        if speaker:
            assert spoken, f"{what}: speaker green but no voice"
        else:
            assert not spoken, f"{what}: speaker grey but she was read aloud: {spoken}"
        assert not any("resto" in text for text in spoken), f"{what}: the withdrawn answer's words read: {spoken}"

    def _find(self, selector: str) -> str:
        """JS for the element in the page or in her own window (out of the browser: Document Picture-in-Picture)."""
        return (f"(document.querySelector('{selector}')"
                f" || window.documentPictureInPicture?.window?.document.querySelector('{selector}'))")

    def pressed(self, selector: str) -> bool:
        return self.page.evaluate(f"{self._find(selector)}?.classList.contains('on') ?? null")

    def press(self, selector: str) -> None:
        """A click on one of her window's buttons, wherever her window is."""
        self.page.evaluate(f"{self._find(selector)}.click()")


def _session(speaker, mic, popout, tmp_path, check):
    wav = speech_wav(tmp_path / "speech.wav")
    with StubEngine(INTERFACE) as engine, playwright.sync_playwright() as p:
        session = Session(p, engine, wav, speaker, mic, popout)
        try:
            check(session, engine)
        finally:
            session.close()


@pytest.mark.parametrize("popout", [False, True], ids=["in_page", "popped_out"])
@pytest.mark.parametrize("speaker,mic", COMBOS, ids=["speaker_mic", "speaker_only", "mic_only", "neither"])
def test_every_answer_reaches_her_lips(speaker, mic, popout, tmp_path):
    def check(session: Session, engine: StubEngine):
        mark = session.mark()                                     # a typed message
        session.type()
        session.answered(mark, speaker, "typed")
        if mic:                                                   # a spoken one: her voice conversation listens
            mark = session.mark()
            engine.set(heard=HEARD)
            session.answered(mark, speaker, "spoken")
        # the composer's voice conversation button: on = both her switches green; off (her window open) = both grey
        mark = session.mark()
        session.page.click(".voice-mode-button")
        now_on = session.page.evaluate("document.querySelector('.voice-mode-button').classList.contains('active')")
        assert now_on is (not mic)
        assert session.pressed(".companion-speaker") is now_on and session.pressed(".companion-mic") is now_on
        if now_on:
            engine.set(heard=HEARD)
        else:
            session.type()
        session.answered(mark, now_on, "voice conversation button")

    _session(speaker, mic, popout, tmp_path, check)


@pytest.mark.parametrize("popout", [False, True], ids=["in_page", "popped_out"])
@pytest.mark.parametrize("speaker", [True, False], ids=["speaker", "no_speaker"])
def test_her_microphone_turned_off_while_she_thinks_keeps_the_answer(speaker, popout, tmp_path):
    def check(session: Session, engine: StubEngine):
        engine.set(prefill=3.0, heard=HEARD)
        mark = session.mark()
        assert session.wait_for(lambda: session.since(mark, "/api/chat"))
        session.page.wait_for_timeout(500)
        session.press(".companion-mic")                          # grey while she still thinks (12:18, 17/11)
        assert session.pressed(".companion-mic") is False
        session.answered(mark, speaker, "microphone off mid-turn")

    _session(speaker, True, popout, tmp_path, check)


@pytest.mark.parametrize("speaker", [True, False], ids=["speaker", "no_speaker"])
def test_a_chat_reopened_while_she_answers_is_read(speaker, tmp_path):
    def check(session: Session, engine: StubEngine):
        engine.set(prefill=2.5)
        mark = session.mark()
        session.type()
        assert session.wait_for(lambda: session.since(mark, "/api/chat"))
        session.page.wait_for_timeout(400)
        session.page.evaluate("location.hash = '#/c/elsewhere'")  # another chat: the turn goes on, unwatched
        session.page.wait_for_timeout(400)
        mark = session.mark()
        session.page.evaluate("location.hash = '#/c/c1'")         # back while she still answers (12:20:48, 17/11)
        assert session.wait_for(lambda: session.since(mark, "/api/chat/c1/stream"))
        reached = session.wait_for(lambda: any(r["body"].get("active") for r in session.since(mark, "/api/avatar-photo/speech")))
        assert reached, "the reattached answer never reached the avatar's lips"
        session.settle(mark)
        spoken = " ".join(r["body"]["text"] for r in session.since(mark, "/api/speech/synthesize"))
        assert (ANSWER.split(".")[0] in spoken) is speaker

    _session(speaker, False, False, tmp_path, check)
