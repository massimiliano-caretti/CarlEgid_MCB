"""
CarlEgid's companion window for VS Code (a click on its icon in the editor's chat opens its animated sphere with its
voice), in headless Chrome on the real page (interface/companion.html) against a small stand-in engine; skipped without
a browser:
  - the page shows the sphere (a canvas) and the name CarlEgid, and listens to the editor (GET /api/companion-feed/stream);
  - a relayed answer (start, text, flush, end) is read aloud sentence by sentence with its own voice (synthesize with
    speaker "carlegid"), the sphere moving while each clip plays;
  - its speaker grey: no synthesis, the sphere still moves on the words; the choice is remembered;
  - the float button, and only it (never a click elsewhere), moves the same window into ONE Document Picture-in-Picture
    window and back; opened by the extension's own on-top window (?ontop=1) there is no float button at all;
  - its microphone: a click listens, the words transcribed go to POST /api/companion-feed/ask (its chat in VS Code);
  - anybody but the owner (GET /api/config: owner false) gets a notice and nothing listens.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from tests.interface.test_composer_plus import INTERFACE
from tests.support.stub_engine_web import tone_wav

playwright = pytest.importorskip("playwright.sync_api")

ARGS = ["--autoplay-policy=no-user-gesture-required"]
HEARD = "please run the failing test again"
# counts the movements the voice gives the sphere
WATCH = """() => { const avatar = window.carlegidCompanion.avatar, move = avatar.setVoice.bind(avatar); window.moved = 0;
  avatar.setVoice = (level) => { if (level > 0) window.moved += 1; move(level); }; }"""
ANSWER = "Good morning, the tests are green and the branch is ready. I will wait for your review now."


class Engine:
    """Interface files + the few engine routes the page calls, every /api request recorded."""

    def __init__(self, owner: bool = True) -> None:
        self.owner = owner
        self.requests: list[dict] = []
        self.batches: queue.Queue = queue.Queue()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> "Engine":
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.batches.put(None)
        self.server.shutdown()

    def say(self, *events: dict) -> None:
        self.batches.put(list(events))

    def calls(self, path: str) -> list[dict]:
        return [entry for entry in list(self.requests) if entry["path"] == path]

    def _handler(self):
        engine = self

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(INTERFACE), **kwargs)

            def log_message(self, *args):
                pass

            def _send(self, data: bytes, kind: str = "application/json", code: int = 200) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _record(self) -> tuple[str, dict]:
                parts = urlsplit(self.path)
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw or b"{}")
                except ValueError:                               # a recording (multipart)
                    body = {"bytes": len(raw)}
                if parts.path.startswith("/api/"):
                    engine.requests.append({"path": parts.path, "query": parts.query, "body": body})
                return parts.path, body

            def do_GET(self):
                path, _ = self._record()
                if path == "/runtime-config.json":
                    return self._send(json.dumps({"engine_url": engine.url}).encode())
                if path == "/api/config":
                    return self._send(json.dumps({"owner": engine.owner}).encode())
                if path == "/api/companion-feed/stream":
                    return self._stream()
                if not path.startswith("/api/"):
                    return super().do_GET()
                return self._send(b"{}")

            def _stream(self) -> None:
                if not engine.owner:
                    return self._send(b'{"detail": "owner only"}', code=403)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b": open\n\n")
                self.wfile.flush()
                while True:
                    try:
                        batch = engine.batches.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if batch is None:
                        return
                    self.wfile.write(f"data: {json.dumps({'events': batch})}\n\n".encode())
                    self.wfile.flush()

            def do_POST(self):
                path, _ = self._record()
                if path == "/api/speech/synthesize":
                    return self._send(tone_wav(0.3), "audio/wav")
                if path == "/api/speech/transcribe":
                    return self._send(json.dumps({"text": HEARD}).encode())
                if path == "/api/companion-feed/ask":
                    return self._send(b'{"delivered": true}')
                return self._send(b'{"sent": true}')

        return Handler


def _browser(p, args=()):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(args=[*ARGS, *args], **options)
        except Exception as exc:                                 # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _wait(check, timeout: float = 8.0):
    end = time.time() + timeout
    while time.time() < end:
        found = check()
        if found:
            return found
        time.sleep(0.1)
    return check()


def _answer(engine: Engine) -> None:
    engine.say({"kind": "start"})
    engine.say({"kind": "text", "text": ANSWER[:40]}, {"kind": "text", "text": ANSWER[40:]})
    engine.say({"kind": "flush"}, {"kind": "end"})


def test_the_window_reads_the_editor_answers_with_its_voice_and_moves():
    with Engine() as engine, playwright.sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_page(viewport={"width": 320, "height": 420})
        page.goto(f"{engine.url}/companion.html?lang=en")
        page.wait_for_selector(".companion-panel canvas.companion-canvas", timeout=15000)
        assert page.text_content(".companion-name") == "CarlEgid"
        assert page.title() == "CarlEgid"
        assert _wait(lambda: engine.calls("/api/companion-feed/stream"))
        assert page.get_attribute(".companion-speaker", "aria-pressed") == "true"
        for control in (".companion-popout", ".companion-speaker", ".companion-mic"):
            assert page.is_visible(control), control                # every control shown
        page.evaluate(WATCH)

        _answer(engine)
        spoken = _wait(lambda: len(engine.calls("/api/speech/synthesize")) >= 2 and engine.calls("/api/speech/synthesize"))
        assert spoken, "the answer was not read aloud"
        assert all(call["body"].get("speaker") == "carlegid" for call in spoken)
        # the sentences are synthesised at once, in parallel: they reach the engine in any order
        assert sorted(" ".join(call["body"]["text"] for call in spoken).split()) == sorted(ANSWER.split())
        assert _wait(lambda: page.evaluate("window.moved > 3")), "the sphere did not follow the voice"

        page.click(".companion-speaker")                          # grey: the sphere only
        assert page.get_attribute(".companion-speaker", "aria-pressed") == "false"
        before = len(engine.calls("/api/speech/synthesize"))
        _wait(lambda: not page.evaluate("window.carlegidCompanion.voiceOutput.speaking"))
        page.evaluate("window.moved = 0")
        _answer(engine)
        assert _wait(lambda: page.evaluate("window.moved > 3")), "the sphere did not move on the words"
        time.sleep(0.5)
        assert len(engine.calls("/api/speech/synthesize")) == before, "its speaker is grey: no voice"
        page.reload()
        page.wait_for_selector(".companion-speaker")
        assert page.get_attribute(".companion-speaker", "aria-pressed") == "false", "the choice is remembered"
        browser.close()


def test_the_window_floats_over_every_window_and_comes_back():
    with Engine() as engine, playwright.sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_page(viewport={"width": 320, "height": 420})
        page.goto(f"{engine.url}/companion.html?lang=en")
        page.wait_for_selector(".companion-panel canvas.companion-canvas", timeout=15000)
        if not page.evaluate("Boolean(window.documentPictureInPicture)"):
            browser.close()
            pytest.skip("this Chrome has no Document Picture-in-Picture")
        page.mouse.click(160, 200)                                   # a click elsewhere: no window opens
        time.sleep(0.5)
        assert not page.evaluate("window.carlegidCompanion.popout.open")
        page.click(".companion-popout")
        out = _wait(lambda: page.evaluate("window.carlegidCompanion.popout.open"))
        assert out, "the float button did not open the floating window"
        assert len(page.context.pages) == 2, "one floating window"
        state = page.evaluate("""() => { const c = window.carlegidCompanion; const doc = c.panel.ownerDocument;
          return { away: doc !== document, title: doc.title, popped: c.panel.classList.contains('popped-out'),
                   pressed: c.popButton.getAttribute('aria-pressed') }; }""")
        assert state == {"away": True, "title": "CarlEgid", "popped": True, "pressed": "true"}
        page.evaluate("window.carlegidCompanion.toggleFloat()")
        back = _wait(lambda: page.evaluate("document.contains(window.carlegidCompanion.panel)"))
        assert back
        assert _wait(lambda: len(page.context.pages) == 1), "the floating window closed when it came back"
        browser.close()


def test_only_the_owner_gets_the_window():
    with Engine(owner=False) as engine, playwright.sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_page()
        page.goto(f"{engine.url}/companion.html?lang=en")
        page.wait_for_selector(".companion-page-notice", timeout=15000)
        assert "owner" in page.text_content(".companion-page-notice")
        time.sleep(0.5)
        assert not engine.calls("/api/companion-feed/stream"), "nothing listens for somebody else"
        assert not page.query_selector(".companion-panel")
        browser.close()


def test_opened_on_top_by_the_extension_one_window_and_no_float_button():
    with Engine() as engine, playwright.sync_playwright() as p:
        browser = _browser(p)
        page = browser.new_page(viewport={"width": 320, "height": 440})
        page.goto(f"{engine.url}/companion.html?lang=en&ontop=1")
        page.wait_for_selector(".companion-panel canvas.companion-canvas", timeout=15000)
        assert not page.query_selector(".companion-popout")
        page.mouse.click(160, 200)
        time.sleep(0.5)
        assert len(page.context.pages) == 1
        for control in (".companion-speaker", ".companion-mic"):
            assert page.is_visible(control), control
        browser.close()


def test_its_microphone_sends_the_words_to_its_vscode_chat(tmp_path):
    from tests.support.stub_engine_web import speech_wav

    wav = speech_wav(tmp_path / "voice.wav")
    args = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={wav}"]
    with Engine() as engine, playwright.sync_playwright() as p:
        browser = _browser(p, args)
        context = browser.new_context(permissions=["microphone"], viewport={"width": 320, "height": 440})
        page = context.new_page()
        page.goto(f"{engine.url}/companion.html?lang=en&ontop=1")
        page.wait_for_selector(".companion-mic", timeout=15000)
        page.click(".companion-mic")
        assert _wait(lambda: page.get_attribute(".companion-mic", "aria-pressed") == "true", 5)
        asked = _wait(lambda: engine.calls("/api/companion-feed/ask"), 20)
        assert asked and asked[0]["body"] == {"text": HEARD}
        assert engine.calls("/api/speech/transcribe")
        assert _wait(lambda: HEARD in (page.text_content(".companion-float-hint") or ""), 5)
        assert page.get_attribute(".companion-mic", "aria-pressed") == "false"
        browser.close()
