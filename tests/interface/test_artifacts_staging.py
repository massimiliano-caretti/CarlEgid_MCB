"""
ART-E..M on a staging copy (tests/interface/staging_app.py), in headless Chromium: what the owner's browser check
asked for, except how it looks and sounds (docs/research/2026-12-01-artifacts_media-staging-checks.md).

  - every kind (page, document, slides, dashboard, design, react, mermaid, svg, code, spreadsheet, whiteboard, voice,
    tracker) published through the API opens in the viewer's frame on the artifacts origin and shows its content,
    with no console error, no page exception, no failed request and NO request leaving this computer (every outside
    address is blocked in the browser; the engine runs offline);
  - React: compiled at publish (the version carries _build/app.<hash>.js; no Babel in the page) with the vendored
    libraries only;
  - the office kinds through LibreOffice and back: a spreadsheet to .xlsx / .ods and imported again (values and the
    formula's result kept), a document to .docx / .odt and back, a deck to .pptx / .odp and back; a whiteboard to
    .svg / .png / .json and the .json published again (it has no office format);
  - the home page: the three tabs, the create tiles (one makes a blank and opens it), "+" with its entries; the
    composer's "+" > Artifact kinds and its tools menu;
  - the artifacts origin's cache: a React artifact opened again, and another one with the same libraries, download
    only a few kilobytes (Chrome DevTools Protocol byte counts).

Slow (a throwaway engine, about two minutes): pytest --run-slow tests/interface/test_artifacts_staging.py.
CARLEGID_STAGING_REPORT=<file.json> writes the numbers the research note quotes.
"""

from __future__ import annotations

import base64
import dataclasses
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.interface.staging_app import call, staging  # noqa: E402
from tests.interface.test_app_shell import _browser  # noqa: E402

pytestmark = [
    pytest.mark.slow,
    pytest.mark.ui_smoke,
    pytest.mark.skipif(sys.platform != "linux", reason="the throwaway engine is started as on Linux"),
]

TOKEN_KEY = "carlegid.sessionToken"
PREFERENCES_KEY = "carlegid.preferences"
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
LOCAL = re.compile(r"^(https?|wss?)://(127\.0\.0\.1|localhost)(:\d+)?/")
REPORT: dict = {}

REACT_APP = """import { Sun } from "lucide-react";
import { LineChart, Line, XAxis } from "recharts";
import sum from "lodash/sum";

export default function App() {
  const data = [{ m: "Jan", v: 3 }, { m: "Feb", v: 7 }];
  return (
    <div className="p-4 text-lg font-semibold">
      <Sun size={20} /> MARK-react {sum([1, 2, 3])}
      <LineChart width={240} height={120} data={data}><XAxis dataKey="m" /><Line dataKey="v" /></LineChart>
    </div>
  );
}
"""
SOURCES = {
    "page": {"index.html": "<!doctype html><title>p</title><h1>MARK-page</h1><p id='x'></p>"
                           "<script>document.getElementById('x').textContent = 'script ran';</script>"},
    "document": {"index.md": "# MARK-document\n\nA paragraph with **bold** text.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"},
    "slides": {"slides.md": "# MARK-slides\n\nThe first slide\n\n---\n\n# Second slide\n\n- one\n- two\n"},
    "dashboard": {"data.csv": "month,revenue\nJan,10\nFeb,14\nMar,9\n",
                  "dashboard.txt": "chart: line x=month y=revenue title=MARK-dashboard\n"},
    "design": {"design.json": json.dumps({"width": 800, "height": 400, "background": "#ffffff", "shapes": [
        {"type": "rect", "x": 20, "y": 20, "w": 200, "h": 100, "fill": "#2a78d6"},
        {"type": "text", "x": 40, "y": 160, "w": 300, "h": 40, "text": "MARK-design", "size": 24}]})},
    "react": {"App.jsx": REACT_APP},
    "mermaid": {"diagram.mmd": "graph TD\n  A[MARK-mermaid] --> B[Done]\n"},
    "svg": {"image.svg": "<svg xmlns='http://www.w3.org/2000/svg' width='200' height='80'>"
                         "<rect width='200' height='80' fill='#eee'/><text x='10' y='40'>MARK-svg</text></svg>"},
    "code": {"snippet.py": "def greet():\n    return 'MARK-code'\n"},
    "spreadsheet": {"sheet.csv": "item,qty,price,total\nMARK-sheet,2,3.5,=B2*C2\nbolts,4,1,=B3*C3\n"},
    "whiteboard": {"board.txt": "title: MARK-whiteboard\nnote: first idea\nbox: a step\narrow: first idea -> a step\n"},
    "voice": {"script.txt": "MARK-voice: this text is read aloud by the voice studio.\n"},
    "tracker": {"tracker.md": "# MARK-tracker\n\nThe things left.\n\n## Part one\n\n1. ⬜ A1 — open item\n"
                              "2. ✅ A2 — done item\n3. ⚠️ A3 — item to verify\n"},
}
# What shows that a kind drew itself: its marker in the page's text (or in an SVG it drew)
MARKER = {kind: f"MARK-{'sheet' if kind == 'spreadsheet' else kind}" for kind in SOURCES}


# --------------------------------------------------------------------------- #
# The staging copy, the browser, the watch on each page
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    with staging(tmp_path_factory, "artifacts") as started:
        started.install_chat_model()
        yield started
    if os.environ.get("CARLEGID_STAGING_REPORT"):
        Path(os.environ["CARLEGID_STAGING_REPORT"]).write_text(json.dumps(REPORT, indent=1), encoding="utf-8")


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        launched = _browser(p)
        yield launched
        launched.close()


def _context(browser, app, offline: bool = True):
    """A browser profile signed in as the owner; offline: every address outside this computer is refused (and
    noted), which also turns Chromium's HTTP cache off, so the cache test uses a profile without it."""
    context = browser.new_context(viewport={"width": 1400, "height": 900}, locale="en-US")
    context.add_init_script(f"""
      try {{
        if (!localStorage.getItem({json.dumps(TOKEN_KEY)})) localStorage.setItem({json.dumps(TOKEN_KEY)}, {json.dumps(app.token)});
        const stored = JSON.parse(localStorage.getItem({json.dumps(PREFERENCES_KEY)}) || "{{}}");
        localStorage.setItem({json.dumps(PREFERENCES_KEY)}, JSON.stringify({{ ...stored, ...{json.dumps(SEEN)} }}));
      }} catch (_) {{}}
    """)
    context.outside = []
    if offline:
        def route(handle):
            url = handle.request.url
            if LOCAL.match(url) or not re.match(r"^(https?|wss?)://", url):
                handle.continue_()
            else:
                context.outside.append(url)
                handle.abort()
        context.route("**/*", route)
    return context


@pytest.fixture(scope="module")
def context(browser, app):
    profile = _context(browser, app)
    yield profile
    profile.close()


class Watch:
    """JavaScript errors and page exceptions of the page and its frames, failed GETs, any 5xx, outside requests."""

    def __init__(self, page):
        self.problems: list[str] = []
        page.on("console", lambda message: message.type == "error" and self.problems.append(f"console: {message.text}"))
        page.on("pageerror", lambda error: self.problems.append(f"page error: {error}"))
        page.on("request", lambda request: None if LOCAL.match(request.url) or not request.url.startswith("http")
                else self.problems.append(f"outside request: {request.url}"))

        def response(answer) -> None:
            if answer.status >= 500 or (answer.status >= 400 and answer.request.method == "GET"):
                self.problems.append(f"HTTP {answer.status} {answer.request.method} {answer.url}")
        page.on("response", response)

    def assert_clean(self) -> None:
        assert not self.problems, "\n".join(self.problems)


def _open(context, app, hash_part: str = ""):
    page = context.new_page()
    watch = Watch(page)
    page.goto(app.base_url + hash_part)
    page.wait_for_selector("#account-area :text('@smoke.owner')", timeout=30000)
    return page, watch


def _create(app, kind: str, title: str, files: dict[str, str] | None = None) -> dict:
    status, made = call(app, app.token, "POST", "/api/artifacts", {
        "title": title, "kind": kind, "files": [{"path": path, "content": text} for path, text in (files or {}).items()]})
    assert status == 200, (kind, status, made)
    return made


FRAME_STATE = """() => ({
  text: (document.body ? document.body.innerText : "") + " " +
    [...document.querySelectorAll("textarea, input[type=text]")].map((node) => node.value).join(" "),
  svg: [...document.querySelectorAll("svg")].map((node) => node.textContent).join(" "),
  error: document.querySelector(".carlegid-error, .error-box, #error")?.textContent || "",
})"""


def _frame(page, artifact_id: str):
    handle = page.wait_for_selector(f"iframe.artifact-frame[src*='{artifact_id}']", timeout=30000)
    frame = handle.content_frame()
    assert frame is not None
    return handle, frame


def _shown(frame, marker: str, timeout_s: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout_s
    state: dict = {}
    while time.monotonic() < deadline:
        try:
            state = frame.evaluate(FRAME_STATE)
        except playwright.Error:              # navigating: the frame's document is being replaced
            state = {}
        if marker in state.get("text", "") or marker in state.get("svg", ""):
            return state
        time.sleep(0.2)
    raise AssertionError(f"{marker} never shown: {json.dumps(state)[:800]}")


def _upload(app, name: str, data: bytes, kind: str | None = None) -> tuple[int, dict]:
    """POST /api/artifacts/import with one file (multipart, as the page's Import a file sends it)."""
    import urllib.error
    import urllib.request

    boundary = uuid.uuid4().hex
    parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
             f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n"]
    if kind:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"kind\"\r\n\r\n{kind}\r\n".encode())
    body = b"".join(parts) + f"--{boundary}--\r\n".encode()
    request = urllib.request.Request(f"{app.base_url.rstrip('/')}/api/artifacts/import", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {app.token}",
                                              "Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(request, timeout=180) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def _export(app, artifact_id: str, fmt: str) -> bytes:
    status, found = call(app, app.token, "GET", f"/api/artifacts/{artifact_id}/export?format={fmt}")
    assert status == 200 and found.get("ok"), (fmt, status, {k: v for k, v in found.items() if k != "base64"})
    data = base64.b64decode(found["base64"])
    assert data, fmt
    return data


def _source(app, artifact_id: str) -> str:
    status, found = call(app, app.token, "GET", f"/api/artifacts/{artifact_id}/source")
    assert status == 200, found
    return found.get("content") or found.get("text") or ""


# --------------------------------------------------------------------------- #
# Every kind in the viewer, offline
# --------------------------------------------------------------------------- #

def test_every_kind_renders_in_the_viewer_offline(app, context):
    status, kinds = call(app, app.token, "GET", "/api/artifacts/kinds")
    assert status == 200 and set(kinds["kinds"]) >= set(SOURCES), kinds
    timings, frames = {}, {}
    for kind, files in SOURCES.items():
        made = _create(app, kind, f"Staging {kind}", files)
        page, watch = _open(context, app, f"#/artifacts/{made['id']}")
        started = time.monotonic()
        handle, frame = _frame(page, made["id"])
        state = _shown(frame, MARKER[kind])
        timings[kind] = round((time.monotonic() - started) * 1000)
        frames[kind] = handle.get_attribute("src").split("/a/")[0]
        assert not state.get("error"), (kind, state["error"])
        page.wait_for_timeout(600)               # late errors of the page's own script
        watch.assert_clean()
        page.close()
    assert not context.outside, context.outside
    origin = f"http://127.0.0.1:{app.ports['artifacts_port']}"
    assert set(frames.values()) == {origin}, frames            # every page framed on the artifacts origin
    REPORT["render_ms"] = timings


def test_react_compiled_at_publish_with_vendored_libraries(app):
    made = _create(app, "react", "Staging react compiled", SOURCES["react"])
    status, files = call(app, app.token, "GET", f"/api/artifacts/{made['id']}/files")
    assert status == 200
    paths = [entry["path"] for entry in files["files"]]
    assert any(re.match(r"_build/app\.[0-9a-f]+\.js$", path) for path in paths), paths
    vendored = sorted(path for path in paths if path.startswith("_vendor/"))
    assert any("recharts" in path for path in vendored), vendored
    # the icons imported by name ride in their own small file, not the whole lucide-react bundle (react_icons.py)
    assert any(re.match(r"_build/lucide\.[0-9a-f]+\.js$", path) for path in paths), paths
    assert not any("lucide-react" in path for path in vendored), vendored
    assert not any("babel" in path.lower() for path in paths), paths        # compiled by Node.js, not in the page
    status, broken = call(app, app.token, "POST", "/api/artifacts", {"title": "broken", "kind": "react", "files": [
        {"path": "App.jsx", "content": "export default function App() { return <div>; }\n"}]})
    assert status == 400 and re.search(r"line \d", json.dumps(broken)), (status, broken)   # refused with its line
    REPORT["react_files"] = {"build": [p for p in paths if p.startswith("_build/")], "vendor": vendored}


# --------------------------------------------------------------------------- #
# Office kinds through LibreOffice and back
# --------------------------------------------------------------------------- #

def _cells(sheet_source: str) -> dict:
    book = json.loads(sheet_source)
    return book["sheets"][0]["cells"]


def test_office_kinds_export_and_import_through_libreoffice(app):
    report: dict = {}
    sheet = _create(app, "spreadsheet", "Staging sheet", SOURCES["spreadsheet"])
    for fmt in ("xlsx", "ods"):
        started = time.monotonic()
        data = _export(app, sheet["id"], fmt)
        status, back = _upload(app, f"roundtrip.{fmt}", data)
        assert status == 200 and back["kind"] == "spreadsheet", (fmt, status, back)
        cells = _cells(_source(app, back["id"]))
        assert cells["A2"].get("v") == "MARK-sheet", (fmt, cells.get("A2"))
        assert str(cells["D2"].get("f", "")).upper().lstrip("=") == "B2*C2", (fmt, cells.get("D2"))
        # a sheet made through the API was never computed by its page: the .xlsx carries the formula without a
        # cached value (Excel and the page compute it on opening); LibreOffice computes it on the way to .ods
        if fmt == "ods":
            assert float(cells["D2"].get("v")) == 7.0, (fmt, cells.get("D2"))
        report[f"spreadsheet.{fmt}.D2"] = cells["D2"]
        report[f"spreadsheet.{fmt}"] = {"bytes": len(data), "seconds": round(time.monotonic() - started, 2)}
    report["spreadsheet.pdf"] = {"bytes": len(_export(app, sheet["id"], "pdf"))}

    document = _create(app, "document", "Staging document", SOURCES["document"])
    for fmt in ("docx", "odt", "rtf"):
        started = time.monotonic()
        data = _export(app, document["id"], fmt)
        status, back = _upload(app, f"roundtrip.{fmt}", data)
        assert status == 200 and back["kind"] == "document", (fmt, status, back)
        text = _source(app, back["id"])
        assert "MARK-document" in text and "bold" in text, (fmt, text[:400])
        report[f"document.{fmt}"] = {"bytes": len(data), "seconds": round(time.monotonic() - started, 2)}

    deck = _create(app, "slides", "Staging deck", SOURCES["slides"])
    for fmt in ("pptx", "odp"):
        started = time.monotonic()
        data = _export(app, deck["id"], fmt)
        status, back = _upload(app, f"roundtrip.{fmt}", data)
        assert status == 200 and back["kind"] == "slides", (fmt, status, back)
        text = _source(app, back["id"])
        assert "MARK-slides" in text and "Second slide" in text, (fmt, text[:400])
        report[f"slides.{fmt}"] = {"bytes": len(data), "seconds": round(time.monotonic() - started, 2)}

    board = _create(app, "whiteboard", "Staging board", SOURCES["whiteboard"])
    svg = _export(app, board["id"], "svg")
    assert b"<svg" in svg and b"MARK-whiteboard" in svg
    png = _export(app, board["id"], "png")
    assert png.startswith(b"\x89PNG")
    saved = _export(app, board["id"], "json").decode("utf-8")
    again = _create(app, "whiteboard", "Staging board again", {"board.json": saved})
    assert json.loads(_source(app, again["id"]))["items"] == json.loads(saved)["items"]
    report["whiteboard"] = {"svg": len(svg), "png": len(png), "json": len(saved)}
    REPORT["office"] = report


# --------------------------------------------------------------------------- #
# The home page and the composer's menus
# --------------------------------------------------------------------------- #

def _menu_items(page) -> list[str]:
    return page.eval_on_selector_all(".artifact-menu [role='menuitem']",
                                     "(nodes) => nodes.map((node) => node.textContent.trim())")


def test_home_page_tabs_tiles_and_menus(app, context):
    page, watch = _open(context, app, "#/artifacts")
    page.wait_for_selector(".artifacts-create-tiles .artifacts-create-tile", timeout=20000)
    tabs = page.eval_on_selector_all(".artifacts-tab", "(nodes) => nodes.map((node) => node.textContent.trim())")
    assert tabs == ["All", "Yours", "Shared with you"], tabs
    tiles = page.eval_on_selector_all(".artifacts-create-tile", "(nodes) => nodes.map((node) => [node.dataset.kind, "
                                      "node.classList.contains('unavailable')])")
    assert [kind for kind, _ in tiles] == ["document", "slides", "spreadsheet", "design", "dashboard", "notebook", "whiteboard",
                                           "voice", "conceptmap", "timeline", "form", "board", "projectmap",
                                           "audiosummary", "explainer", "quiz", "infographic", "tracker", "page", "react",
                                           "mermaid", "code", "svg"], tiles
    assert not any(dim for _, dim in tiles), tiles                       # every kind is stored by this engine
    for tab in ("Yours", "Shared with you", "All"):
        with page.expect_response(lambda answer: "/api/artifacts?" in answer.url) as listed:
            page.click(f".artifacts-tab:text-is('{tab}')")
        assert listed.value.ok
    page.click(".artifacts-icon-button.plus-toggle")                      # "+"
    page.wait_for_timeout(300)
    plus = _menu_items(page)
    for entry in ("Documents", "Page (HTML)", "React", "Diagram", "Code", "List", "From an example", "Import a file",
                  "Ask CarlEgid in a chat", "Open a shared link", "Connect a connector", "What is left in CarlEgid"):
        assert any(item.startswith(entry) for item in plus), (entry, plus)
    page.keyboard.press("Escape")
    with page.expect_response(lambda answer: answer.url.endswith("/api/artifacts") and
                              answer.request.method == "POST") as made:
        page.click(".artifacts-create-tile[data-kind='document']")
    assert made.value.ok
    created = made.value.json()
    _frame(page, created["id"])                                           # the blank opens at once
    REPORT["home"] = {"tabs": tabs, "tiles": [kind for kind, _ in tiles], "plus_entries": len(plus)}
    page.wait_for_timeout(500)
    watch.assert_clean()
    page.close()

    page, watch = _open(context, app)                                     # the chat: the composer's menus
    page.click(".plus-menu-button")
    page.wait_for_selector(".composer-menu")
    entries = page.eval_on_selector_all(".composer-menu [role='menuitem']", "(nodes) => nodes.map((n) => n.textContent)")
    assert any(entry.startswith("AppliCE") for entry in entries), entries     # the owner's name for artifacts
    page.evaluate("""() => [...document.querySelectorAll(".composer-menu [role='menuitem']")]
      .find((node) => node.textContent.startsWith("AppliCE")).click()""")
    page.wait_for_selector(".artifact-kind-menu")
    kinds = page.eval_on_selector_all(".artifact-kind-menu [role='menuitem']", "(nodes) => nodes.map((n) => n.textContent)")
    for wanted in ("Document", "Spreadsheet", "Presentation", "Whiteboard", "React", "Voice"):
        assert any(entry.startswith(wanted) for entry in kinds), (wanted, kinds)
    page.evaluate("""() => [...document.querySelectorAll(".artifact-kind-menu [role='menuitem']")]
      .find((node) => node.textContent.startsWith("Spreadsheet")).click()""")
    page.wait_for_selector(".composer-pill:has-text('Spreadsheet')")
    page.click(".tools-menu-button")
    page.wait_for_selector(".composer-menu")
    tools = page.eval_on_selector_all(".composer-menu [role='menuitemcheckbox'], .composer-menu [role='menuitem']",
                                      "(nodes) => nodes.map((n) => n.textContent)")
    assert any(entry.startswith("Web search") for entry in tools), tools
    page.keyboard.press("Escape")
    REPORT["composer"] = {"plus": entries, "artifact_kinds": kinds, "tools": tools}
    watch.assert_clean()
    page.close()


# --------------------------------------------------------------------------- #
# The artifacts origin's cache
# --------------------------------------------------------------------------- #

def _bytes_of_open(context, app, artifact_id: str) -> dict:
    """The bytes the browser downloaded for the artifact's frame (its /a/ addresses) while the viewer opened it."""
    page = context.new_page()
    watch = Watch(page)
    cdp = context.new_cdp_session(page)
    cdp.send("Network.enable")
    urls, sizes, cached = {}, {}, set()
    cdp.on("Network.requestWillBeSent", lambda event: urls.__setitem__(event["requestId"], event["request"]["url"]))
    cdp.on("Network.responseReceived", lambda event: cached.add(event["requestId"]) if (
        event["response"].get("fromDiskCache") or event["response"].get("fromMemoryCache")) else None)
    cdp.on("Network.loadingFinished", lambda event: sizes.__setitem__(event["requestId"], event["encodedDataLength"]))
    page.goto(app.base_url + f"#/artifacts/{artifact_id}")
    page.wait_for_selector("#account-area :text('@smoke.owner')", timeout=30000)
    _, frame = _frame(page, artifact_id)
    _shown(frame, "MARK-react")
    page.wait_for_timeout(800)
    frame_ids = [rid for rid, url in urls.items() if "/a/" in url]
    total = sum(sizes.get(rid, 0) for rid in frame_ids)
    watch.assert_clean()
    page.close()
    return {"bytes": total, "requests": len(frame_ids), "from_cache": len([rid for rid in frame_ids if rid in cached])}


def test_artifacts_origin_caches_the_libraries(app, browser):
    first = _create(app, "react", "Staging cache one", SOURCES["react"])
    second = _create(app, "react", "Staging cache two",
                     {"App.jsx": SOURCES["react"]["App.jsx"].replace("MARK-react", "MARK-react two")})
    profile = _context(browser, app, offline=False)          # no routing: Chromium's HTTP cache stays on
    try:
        opened = _bytes_of_open(profile, app, first["id"])
        again = _bytes_of_open(profile, app, first["id"])
        other = _bytes_of_open(profile, app, second["id"])
        assert not profile.outside
    finally:
        profile.close()
    REPORT["cache"] = {"first_open": opened, "open_again": again, "other_same_libraries": other}
    assert opened["bytes"] > 200_000, opened                   # the libraries (compressed), the first time
    assert again["bytes"] < opened["bytes"] / 20, again        # the same artifact again: from the cache
    assert other["bytes"] < opened["bytes"] / 10, other        # another one with the same libraries


# --------------------------------------------------------------------------- #
# The voice studio's two built-in engines (CPU)
# --------------------------------------------------------------------------- #

def _rms(wav: bytes) -> tuple[float, float]:
    """(seconds, RMS of the 16-bit samples, 0..1) of a WAV."""
    import io
    import wave

    import numpy as np

    with wave.open(io.BytesIO(wav)) as audio:
        frames, rate, width = audio.readframes(audio.getnframes()), audio.getframerate(), audio.getsampwidth()
    assert width == 2, width
    samples = np.frombuffer(frames, dtype="<i2").astype(np.float64) / 32768.0
    return len(samples) / rate, float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0


@pytest.mark.skipif(os.environ.get("CARLEGID_TESTS_VOICES") != "1",
                    reason="CARLEGID_TESTS_VOICES=1: the Piper voices and the Kokoro environment of this computer")
def test_voice_studio_kokoro_and_piper_speak(monkeypatch):
    """One Kokoro and one Piper text through the engine's TextToSpeech (what the studio's speak job calls; CPU: the
    Kokoro worker's device is "cpu"), split, joined and measured as the studio does (speech_audio): the audio is not
    empty and not silent. The Chatterbox clone is left out (a GPU model, minutes)."""
    from engine.assistant.artifacts.runtime import speech_audio
    from engine.assistant.speech.text_to_speech import TextToSpeech
    from engine.core.settings import get_settings

    import pwd

    home = Path(pwd.getpwuid(os.getuid()).pw_dir)               # the test session's settings point elsewhere
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")              # the Kokoro worker inherits it: never the GPU
    monkeypatch.setenv("HOME", str(home))                       # its Hugging Face cache (read only, offline)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    speech = dataclasses.replace(
        get_settings().speech, tts_voices={"paola": home / "piper-voices" / "it" / "it_IT-paola-medium.onnx"},
        voice_python=str(home / "miniforge3" / "envs" / "carlegid_voice" / "bin" / "python"))
    tts = TextToSpeech(speech)
    measured = {}
    voices = (("piper:paola", lambda text: tts.synthesize(text, "paola")),
              ("kokoro:if_sara", lambda text: tts.synthesize_kokoro(text, "if_sara")))
    for engine, speak in voices:
        started = time.monotonic()
        pieces = speech_audio.pieces("Ciao, sono una prova. Leggo due frasi brevi.")
        wav = speech_audio.join([speak(piece) for piece, _ in pieces], [pause for _, pause in pieces])
        spent = time.monotonic() - started
        duration, rms = _rms(wav)
        peaks = speech_audio.peaks(wav)
        assert duration > 1.0 and rms > 0.01 and max(peaks) > 0.2, (engine, duration, rms, max(peaks))
        mp3 = speech_audio.to_mp3(wav)
        started = time.monotonic()
        speak(pieces[0][0])                                     # the voice loaded: one sentence again
        measured[engine] = {"audio_s": round(duration, 2), "rms": round(rms, 4), "wav_bytes": len(wav),
                            "mp3_bytes": len(mp3 or b""), "first_text_s": round(spent, 2),
                            "warm_sentence_s": round(time.monotonic() - started, 2)}
    if os.environ.get("CARLEGID_STAGING_REPORT"):
        Path(os.environ["CARLEGID_STAGING_REPORT"] + ".voices.json").write_text(json.dumps(measured, indent=1))
