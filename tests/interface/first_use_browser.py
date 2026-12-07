"""
T19: the first real use of seven features in a scripted browser, against a staging copy of CarlEgid (no human).

    ~/miniforge3/envs/chatbot_llm/bin/python tests/interface/first_use_browser.py --out <folder> [--only plan,voice]
    ... --dry-run          the staging copy starts, the page signs in, everything stops: no model is asked anything

The staging copy is tests/interface/smoke_app.py's (the export tree copied, FRESH data, HOME a new folder) on the
owner-approved staging ports 8783-8785, with the shared Ollama (qwen3.5:4b, read only) and the shared speech models
seen through links from the new HOME (never written). Two locks are held, as the owner asked (2026-12-01): the
staging lock while the copy runs (one copy at a time) and the GPU lock while models answer; before every scenario
the run waits while someone chats on the live CarlEgid (/api/chat-active/all) and gives up the scenario after
LIVE_CHAT_WAIT_S; once the GPU lock has been held RUN_CAP_S (30 minutes), the scenarios left are skipped. The
live app, its data and the owner's browser are never touched: Chromium is Playwright's own, headless, with its own
throwaway profile.

One scenario per feature, each recorded as pass / fail / skip with what it saw (<out>/first_use.json) and a
screenshot (always for the extension, on failure for the others):
  plan        "Plan first": a request that needs a change yields a plan card; "Approve and run" runs it (the
              permission asked is allowed once) and the file exists
  automation  a chat turned into an automation (the engine's proposal), saved as "manual only", run by hand, and
              its run record (last_status, last_run_at, the run's chat with an answer)
  media       a local folder (an mp4 and an mp3) played in the player: the video autoplays, Next plays the mp3; a
              YouTube link renders its youtube-nocookie iframe (the network outside this computer is blocked:
              only the element is checked)
  camera      camera mode with Chromium's fake camera: the frame reaches the engine with the message
              (/api/camera/frame) and CarlEgid answers about it; the companion window is shown and works meanwhile
  voice       the wake word with a fake microphone (a WAV made by the installed Piper: "Ehi CarlEgid." then a
              request): the wake WebSocket wakes, the request is transcribed, sent and answered
  extension   the browser extension loaded into Chromium: its options pair it with the staging engine (Test the
              connection), a page summary is queued the way the toolbar popup queues it and the side panel streams
              the answer
What only the owner can judge (his real camera and voice) is in the steps for the item-55 guided page at the end of
docs/research/2026-12-01-ui_web-first-use.md, with the results and the method of this run.
  --fake checks the harness itself (the fake Ollama's scripted answers, scratch ports, no lock, no GPU).
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import wave
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.interface.smoke_app import STAGING_PORTS, SmokeApp  # noqa: E402

SCRATCH = Path(os.environ.get("CARLEGID_SCRATCH", tempfile.gettempdir()))
STAGING_LOCK = Path(os.environ.get("CARLEGID_STAGING_LOCK", SCRATCH / "staging.lock"))
GPU_LOCK = Path(os.environ.get("CARLEGID_GPU_LOCK", SCRATCH / "gpu.lock"))
LIVE_ENGINE = "http://127.0.0.1:8780"
OLLAMA = "http://127.0.0.1:11434"
EXTENSION = ROOT / "integrations" / "browser-carlegid"
SHARED_HOME_LINKS = ["~/vosk-model-small-it-0.22", "~/piper-voices", "~/00_MODELLI_LLM"]
PIPER = Path("~/miniforge3/bin/piper").expanduser()
VOICE_IT = Path("~/piper-voices/it/it_IT-paola-medium.onnx").expanduser()
SCENARIOS = ("plan", "automation", "media", "camera", "voice", "extension")
TOKEN_KEY = "carlegid.sessionToken"
PREFERENCES_KEY = "carlegid.preferences"
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
YOUTUBE = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
LIVE_CHAT_WAIT_S = 600
RUN_CAP_S = 1800                              # the GPU held at most 30 minutes: the scenarios left are skipped
TURN_TIMEOUT_S = 300
OVERLAY = {                                   # the staging copy gives the shared GPU back soon and loads nothing first
    "ollama": {"keep_alive": "2m"},
    "residency": {"warm_up_default_model": False},
    # the installed faster-whisper small (the new HOME has no Hugging Face cache: never offered for download)
    "speech": {"stt_device": "cpu", "stt_model": str(Path("~/00_MODELLI_LLM/faster-whisper-small").expanduser())},
}
# Words of the article that its title does not hold (English, or Italian when the panel answers in Italian)
PAGE_WORDS = ("seal", "shed", "eighteen", "18", "screwdriver", "guarnizione", "capanno", "diciotto", "cacciavite")
ARTICLE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>The garden pump</title></head><body>
<article><h1>The garden pump</h1>
<p>The garden pump moves rain water from the tank to the vegetable beds. Its rubber seal wears out and needs
replacing every eighteen months; a worn seal makes the pump hum without moving water.</p>
<p>The spare seal is kept in the shed, in the blue box on the second shelf. Replacing it takes ten minutes and a
flat screwdriver.</p></article></body></html>"""


# --------------------------------------------------------------------------- #
# Locks, the live instance, the test material
# --------------------------------------------------------------------------- #

@contextlib.contextmanager
def held(path: Path, what: str, timeout_s: float):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+") as handle:
        # A blocking wait, like flock(1): the kernel hands the lock over in turn (polling would lose every turn to the
        # runs that block); SIGALRM ends the wait after timeout_s
        def expired(signum, frame):
            raise TimeoutError
        previous = signal.signal(signal.SIGALRM, expired)
        signal.alarm(max(1, int(timeout_s)))
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
        except TimeoutError:
            raise RuntimeError(f"the {what} lock ({path}) is held by another run") from None
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def live_chats() -> list:
    try:
        with urllib.request.urlopen(f"{LIVE_ENGINE}/api/chat-active/all", timeout=5) as answer:
            return list(json.loads(answer.read()).get("conversation_ids") or [])
    except Exception:
        return []                                         # the live CarlEgid is not running: nobody chats


def wait_for_quiet_gpu(log) -> bool:
    """True when nobody chats on the live CarlEgid (waits up to LIVE_CHAT_WAIT_S)."""
    deadline = time.monotonic() + LIVE_CHAT_WAIT_S
    while live_chats():
        if time.monotonic() > deadline:
            return False
        log("a chat is in progress on the live CarlEgid: waiting")
        time.sleep(15)
    return True


def run(command: list[str], **kwargs) -> None:
    subprocess.run(command, check=True, capture_output=True, **kwargs)


def make_media(folder: Path) -> Path:
    """A 6-second video (VP9 + Opus in an .mp4: Playwright's Chromium has no H.264) and a 6-second mp3."""
    folder.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=6",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6", "-c:v", "libvpx-vp9", "-b:v", "200k",
         "-c:a", "libopus", "-shortest", str(folder / "01 first clip.mp4")])
    run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=660:duration=6",
         "-c:a", "libmp3lame", "-b:a", "64k", str(folder / "02 second tone.mp3")])
    return folder


def piper_wav(text: str, voice: Path, target: Path) -> None:
    raw = target.with_suffix(".piper.wav")
    run([str(PIPER), "-m", str(voice), "-f", str(raw)], input=text.encode())
    run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(raw), "-ar", "48000", "-ac", "1", "-sample_fmt", "s16",
         str(target)])
    raw.unlink()


def make_microphone(folder: Path) -> Path:
    """The fake microphone: silence, "Ehi CarlEgid.", a pause, an Italian request, a long silence (Chromium loops it)."""
    folder.mkdir(parents=True, exist_ok=True)
    piper_wav("Ehi CarlEgid.", VOICE_IT, folder / "wake.wav")
    piper_wav("Qual è la capitale della Francia?", VOICE_IT, folder / "request.wav")
    target = folder / "microphone.wav"
    silence = lambda seconds: b"\x00\x00" * int(48000 * seconds)        # noqa: E731
    with wave.open(str(target), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(48000)
        out.writeframes(silence(1.0))
        for name, pause in (("wake.wav", 1.2), ("request.wav", 5.0)):
            with wave.open(str(folder / name)) as part:
                out.writeframes(part.readframes(part.getnframes()))
            out.writeframes(silence(pause))
    return target


class ArticleServer:
    """The web page the extension summarizes, on a free loopback port of this process."""

    def __init__(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "article.html").write_text(ARTICLE, encoding="utf-8")
        handler = partial(_Quiet, directory=str(folder))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/article.html"

    def stop(self) -> None:
        self.server.shutdown()


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


# --------------------------------------------------------------------------- #
# The page: sign-in, a turn, the permission dialogs
# --------------------------------------------------------------------------- #

def init_script(token: str, preferences: dict) -> str:
    return f"""
      try {{
        localStorage.setItem({json.dumps(TOKEN_KEY)}, {json.dumps(token)});
        const stored = JSON.parse(localStorage.getItem({json.dumps(PREFERENCES_KEY)}) || "{{}}");
        localStorage.setItem({json.dumps(PREFERENCES_KEY)}, JSON.stringify({{ ...stored, ...{json.dumps(preferences)} }}));
      }} catch (_) {{}}
    """


class Feature:
    """One scenario's record: pass / fail / skip, the checks it made, what it saw, its screenshots."""

    def __init__(self, name: str, shots: Path):
        self.name, self.shots = name, shots
        self.checks: list[dict] = []
        self.notes: list[str] = []
        self.status = "pass"
        self.screens: list[str] = []
        self.started = time.monotonic()
        self.seconds = 0.0
        self.page = None                 # the scenario's last page: a screenshot when it raises

    def check(self, condition, what: str, detail=None) -> bool:
        self.checks.append({"ok": bool(condition), "what": what, **({"detail": str(detail)[:600]} if detail else {})})
        if not condition:
            self.status = "fail"
        return bool(condition)

    def shot(self, page, label: str) -> None:
        with contextlib.suppress(Exception):
            path = self.shots / f"{self.name}_{label}.png"
            page.screenshot(path=str(path))
            self.screens.append(str(path))

    def as_dict(self) -> dict:
        return {"status": self.status, "seconds": round(self.seconds, 1), "checks": self.checks, "notes": self.notes,
                "screenshots": self.screens}


class Page:
    """The interface of the staging copy in one browser page, signed in as its owner."""

    def __init__(self, context, app: SmokeApp, record: Feature):
        self.page = context.new_page()
        self.app, self.record = app, record
        record.page = self.page
        self.errors: list[str] = []
        self.allowed: list[str] = []
        self.page.on("pageerror", lambda error: self.errors.append(f"page error: {error}"))
        self.page.goto(app.base_url)
        self.page.wait_for_selector("#composer textarea", timeout=60000)
        self.page.wait_for_timeout(1500)                    # the first start's own requests settle

    def new_chat(self) -> None:
        self.page.evaluate("() => document.getElementById('new-chat').click()")
        self.page.wait_for_timeout(800)

    def allow_permissions(self) -> None:
        download = self.page.locator("#dialog-layer button:text-is('Download'), #dialog-layer button:text-is('Scarica')")
        if download.count():                                 # never a download: the offer is refused and recorded
            self.record.check(False, "no model download is offered", self.page.locator("#dialog-layer").inner_text())
            self.page.locator("#dialog-layer button:text-is('Cancel'), #dialog-layer button:text-is('Annulla')").last.click()
        button = self.page.locator("#dialog-layer button:text-is('Allow once')")
        if button.count():
            title = self.page.locator("#dialog-layer .dialog").last.inner_text()[:200]
            self.allowed.append(title.replace("\n", " "))
            button.last.click()

    def send(self, text: str) -> None:
        box = self.page.locator("#composer textarea")
        box.fill(text)
        try:
            self.page.locator("#composer .send-button").click(timeout=5000)
        except Exception as exc:                            # something lies over Send: recorded, then Enter sends
            over = self.page.evaluate("""() => {
                const box = (node) => node && (({x, y, width, height}) => ({x, y, width, height}))(node.getBoundingClientRect());
                const send = document.querySelector('#composer .send-button');
                const r = send.getBoundingClientRect();
                const top = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return {send: box(send), on_top: top && top.className, companion: box(document.querySelector('.companion-panel')),
                        viewport: [innerWidth, innerHeight]};
            }""")
            self.record.check(False, "the Send button can be clicked", {"error": str(exc).splitlines()[-3:], **over})
            self.record.shot(self.page, "send_covered")
            box.press("Enter")

    def wait_turn(self, timeout_s: float = TURN_TIMEOUT_S, started_s: float = 30) -> bool:
        """Waits for the turn to end (the Stop button hidden again), allowing once every permission asked."""
        stop = self.page.locator("#composer .stop-button")
        deadline = time.monotonic() + started_s
        while stop.is_hidden() and time.monotonic() < deadline:
            self.page.wait_for_timeout(200)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            self.allow_permissions()
            if stop.is_hidden():
                self.page.wait_for_timeout(1200)            # a permission answered right before the end
                if stop.is_hidden():
                    return True
            self.page.wait_for_timeout(500)
        return False

    def last_answer(self) -> str:
        answers = self.page.locator(".turn.turn-assistant")
        return answers.last.inner_text() if answers.count() else ""


def turn(page: Page, text: str, record: Feature, what: str) -> str:
    page.send(text)
    ended = page.wait_turn()
    record.check(ended, f"{what}: the turn ended within {TURN_TIMEOUT_S} s")
    return page.last_answer()


# --------------------------------------------------------------------------- #
# The scenarios
# --------------------------------------------------------------------------- #

def scenario_plan(context, app: SmokeApp, record: Feature) -> None:
    page = Page(context, app, record)
    name = "first_use_plan.txt"
    box = page.page.locator("#composer textarea")           # "/plan": Plan first on, as the user turns it on
    box.fill("/plan")
    page.page.wait_for_timeout(400)
    box.press("Enter")
    page.page.wait_for_timeout(800)
    chip = page.page.locator("#composer .composer-mode-chip")
    record.check(chip.count() and chip.first.is_visible(), "/plan turned Plan first on (the mode chip shows)",
                 chip.first.inner_text() if chip.count() else "no chip")
    page.send(f"Create a text file named {name} in the current folder containing exactly the word ciao.")
    record.check(page.wait_turn(), "the planning turn ended")
    card = page.page.locator(".plan-card")
    if not record.check(card.count() > 0, "plan mode answered with a plan card", page.last_answer()[:400]):
        record.shot(page.page, "no_plan")
        return
    record.notes.append("plan: " + card.last.inner_text()[:600])
    card.last.locator("button:text-is('Approve and run')").click()
    record.check(page.wait_turn(), "the approved plan's turn ended")
    record.check(card.last.locator(".plan-status.status-approved").count() == 1, "the card says Approved")
    found = [str(path) for path in app.base.rglob(name)]
    record.check(found, f"the step ran: {name} exists in the staging copy", found or page.last_answer()[:400])
    if found:
        record.check("ciao" in Path(found[0]).read_text(encoding="utf-8", errors="replace").lower(),
                     "the file holds the word ciao")
    record.notes.append(f"permissions allowed once: {page.allowed}")
    if record.status != "pass":
        record.shot(page.page, "end")


def scenario_automation(context, app: SmokeApp, record: Feature) -> None:
    page = Page(context, app, record)
    page.new_chat()
    answer = turn(page, "Write one short sentence about why tea is good in the morning.", record, "the source chat")
    record.check(answer.strip(), "the source chat has an answer")
    conversation = page.page.evaluate("() => location.hash")
    conversation_id = conversation.split("/c/")[-1] if "/c/" in conversation else ""
    if not record.check(conversation_id, "the chat has an id in the address", conversation):
        record.shot(page.page, "no_chat")
        return
    proposal = app.api("POST", f"/api/conversations/{conversation_id}/automation-proposal")
    record.check(proposal.get("skill_text"), "the engine proposed an automation (skill text)", proposal)
    body = {"name": proposal.get("name") or "Morning tea sentence", "skill_text": proposal.get("skill_text") or "",
            "parameters": [{"name": p.get("name"), "value": p.get("default") or p.get("value") or ""}
                           for p in proposal.get("parameters") or [] if p.get("name")],
            "schedule_type": "manual", "schedule": {}, "delivery": "notification",
            "source_conversation_id": conversation_id}
    task = app.api("POST", "/api/automations", body)
    record.check(task.get("id") and task.get("schedule_type") == "manual", "saved as a manual-only automation", task)
    started = app.api("POST", f"/api/automations/{task['id']}/run")
    record.check(started.get("started"), "Run now started it", started)
    deadline, saved = time.monotonic() + TURN_TIMEOUT_S, {}
    while time.monotonic() < deadline:
        saved = app.api("GET", f"/api/automations/{task['id']}").get("task") or {}
        if saved.get("last_status") not in (None, "", "running"):
            break
        time.sleep(3)
    record.check(saved.get("last_status") == "completed", "the run record says completed", saved.get("last_status"))
    record.check(saved.get("last_run_at"), "the run record has its time")
    run_chat = started.get("conversation_id") or saved.get("conversation_id")
    detail = app.api("GET", f"/api/conversations/{run_chat}") if run_chat else {}
    answers = [m for m in detail.get("messages") or [] if m.get("role") == "assistant" and str(m.get("content")).strip()]
    record.check(answers, "the run's chat holds the answer", str(detail)[:400])
    if answers:
        record.notes.append("run answer: " + str(answers[-1].get("content"))[:300])
    if record.status != "pass":
        record.shot(page.page, "end")


def scenario_media(context, app: SmokeApp, record: Feature, media: Path) -> None:
    page = Page(context, app, record)
    page.new_chat()
    turn(page, f"Play the local folder {media} in the player.", record, "the local folder")
    video = page.page.locator(".media-stage video")
    try:
        video.wait_for(timeout=15000)
    except Exception:
        pass
    if record.check(video.count() == 1, "the local mp4 is in the player", page.last_answer()[:300]):
        page.page.wait_for_timeout(2500)
        state = video.evaluate("v => ({paused: v.paused, time: v.currentTime, error: v.error && v.error.code})")
        record.check(not state["paused"] and state["time"] > 0.5 and not state["error"], "the mp4 autoplays", state)
        page.page.locator(".media-controls button[aria-label='Next']").first.click()
        audio = page.page.locator(".media-stage audio")
        try:
            audio.wait_for(timeout=10000)
            page.page.wait_for_timeout(2500)
            state = audio.evaluate("a => ({paused: a.paused, time: a.currentTime, error: a.error && a.error.code})")
        except Exception as exc:
            state = {"missing": str(exc)[:200]}
        record.check(state.get("paused") is False and state.get("time", 0) > 0.5, "Next plays the mp3", state)
    if record.status != "pass":
        record.shot(page.page, "local")
    page.new_chat()
    turn(page, f"Play this video: {YOUTUBE}", record, "the YouTube link")
    frame = page.page.locator(".media-stage iframe")
    try:
        frame.wait_for(state="attached", timeout=15000)
        source = frame.get_attribute("src") or ""
    except Exception:
        source = ""
    record.check("youtube-nocookie.com/embed/aqz-KE-bpKQ" in source, "the YouTube embed renders its iframe",
                 source or page.last_answer()[:300])
    if record.status != "pass":
        record.shot(page.page, "embed")


def scenario_camera(context, app: SmokeApp, record: Feature) -> None:
    frames: list[int] = []
    page = Page(context, app, record)
    page.page.on("response", lambda answer: "/api/camera/frame" in answer.url and frames.append(answer.status))
    panel = page.page.locator(".companion-panel")
    record.check(panel.count() == 1 and panel.is_visible(), "the companion window is shown")
    page.new_chat()
    page.page.evaluate("() => document.querySelector(\".camera-button[data-kind='camera']\").click()")
    video = page.page.locator(".camera-panel video")
    try:
        video.wait_for(timeout=15000)
        page.page.wait_for_function("() => document.querySelector('.camera-panel video')?.readyState >= 2",
                                    timeout=15000)
        live = True
    except Exception:
        live = False
    if not record.check(live, "the fake camera shows in the camera panel"):
        record.shot(page.page, "no_camera")
        return
    answer = turn(page, "In one short sentence: what do you see in the camera frame?", record, "the camera question")
    record.check(frames and all(status == 200 for status in frames), "the frame reached the engine", frames)
    record.check(len(answer.strip()) > 10, "CarlEgid answered about it", answer[:300])
    record.notes.append("answer: " + answer[:300])
    record.check(panel.is_visible(), "the companion window stayed during the turn")
    if record.status != "pass":
        record.shot(page.page, "end")


def scenario_voice(context, app: SmokeApp, record: Feature) -> None:
    events: dict[str, list] = {"wake": [], "transcripts": []}

    def socket(ws) -> None:
        if "/api/speech/wake" in ws.url:
            ws.on("framereceived", lambda payload: events["wake"].append(str(payload)[:120]))

    def response(answer) -> None:
        if "/api/speech/transcribe" in answer.url:
            with contextlib.suppress(Exception):
                events["transcripts"].append(answer.json().get("text"))

    record.notes.append("wake word: Vosk small Italian model; request in Italian (paola voice)")
    page = Page.__new__(Page)
    page.page = context.new_page()
    page.app, page.record, page.errors, page.allowed = app, record, [], []
    record.page = page.page
    page.page.on("websocket", socket)
    page.page.on("response", response)
    page.page.goto(app.base_url)
    page.page.wait_for_selector("#composer textarea", timeout=60000)
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and not any('"wake"' in event for event in events["wake"]):
        page.page.wait_for_timeout(500)
    record.check(any('"ready"' in event for event in events["wake"]), "the wake word listener connected", events["wake"])
    if not record.check(any('"wake"' in event for event in events["wake"]), "the wake word woke CarlEgid",
                        events["wake"][-5:]):
        record.shot(page.page, "no_wake")
        return
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and not events["transcripts"]:
        page.page.wait_for_timeout(500)
    transcript = (events["transcripts"] or [""])[0] or ""
    record.check("francia" in transcript.lower() or "capitale" in transcript.lower(),
                 "the request was transcribed", transcript)
    page.wait_turn(started_s=20)
    record.check(page.page.locator(".turn.turn-assistant").count() > 0, "the request was sent and answered")
    answer = page.last_answer()
    record.check("parigi" in answer.lower() or "paris" in answer.lower(), "the answer fits the request", answer[:300])
    record.notes.append(f"transcript: {transcript!r}; answer: {answer[:200]!r}")
    if record.status != "pass":
        record.shot(page.page, "end")


def scenario_extension(playwright, app: SmokeApp, record: Feature, base: Path, article: ArticleServer) -> None:
    extension = base / "extension"
    if extension.exists():
        shutil.rmtree(extension)
    shutil.copytree(EXTENSION, extension, ignore=shutil.ignore_patterns("test", "node_modules"))
    context = playwright.chromium.launch_persistent_context(
        str(base / "extension profile"), headless=True, **chromium(),
        args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}"])
    try:
        worker = context.service_workers[0] if context.service_workers else context.wait_for_event("serviceworker",
                                                                                                    timeout=20000)
        extension_id = worker.url.split("/")[2]
        record.check(extension_id, "the extension loaded (its service worker runs)", worker.url)
        token = app.api("POST", "/api/integrations/browser-extension/token", {"language": "en"})["token"]
        options = context.new_page()
        options.goto(f"chrome-extension://{extension_id}/options.html")
        options.fill("#engineUrl", f"http://127.0.0.1:{app.ports['engine_port']}")
        options.fill("#token", token)
        options.fill("#interfaceUrl", app.base_url.rstrip("/"))
        options.locator("#form button[type='submit'], #form [type='submit']").first.click()
        options.click("#test")
        options.wait_for_function("() => { const r = document.getElementById('result'); "
                                  "return r && r.textContent && r.textContent !== '…'; }", timeout=20000)
        result = options.locator("#result")
        record.check("ok" in (result.get_attribute("class") or ""), "Test the connection: the panel reaches staging",
                     result.inner_text())
        record.shot(options, "options")
        tab = context.new_page()
        tab.goto(article.url)
        tab.bring_to_front()
        article_title = tab.title()
        # The popup's "Summarize this page" with the page text on: the background script reads the active tab and
        # queues the request (title and address as the popup passes them: no "tabs" permission to read them here)
        queued = worker.evaluate("""async ([url, title]) => {
            const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
            const request = { action: "summarize_page", page_title: title, page_url: url, window_id: null };
            try { await queueWithPage(request, tab); }
            catch (error) { console.warn(String(error)); await globalThis.CarlEgid.queueRequest(request); }
            const stored = await globalThis.CarlEgid.sessionArea().get(globalThis.CarlEgid.PENDING_KEY);
            return stored[globalThis.CarlEgid.PENDING_KEY] || null;
        }""", [article.url, article_title])
        record.check(queued and queued.get("action") == "summarize_page", "the page summary was queued", queued)
        if queued and not queued.get("page_text"):
            # No host permission without the user's click (activeTab): the toolbar's own path then sends the request
            # without the page text and the engine reads nothing; the page text the click would read goes in here
            record.notes.append("page text not read by the extension without a user click (activeTab): added from "
                                "the page as the click would")
            text = tab.evaluate("() => document.querySelector('article').innerText")
            worker.evaluate("""async (text) => {
                const area = globalThis.CarlEgid.sessionArea();
                const key = globalThis.CarlEgid.PENDING_KEY;
                const stored = (await area.get(key))[key];
                await area.set({ [key]: { ...stored, page_text: text, page_text_kind: "page" } });
            }""", text)
        panel = context.new_page()
        panel.goto(f"chrome-extension://{extension_id}/panel.html?window=1")
        try:
            panel.wait_for_function("() => document.getElementById('thread').innerText.length > 40", timeout=120000)
            panel.wait_for_function("() => document.getElementById('stop').classList.contains('hidden')",
                                    timeout=TURN_TIMEOUT_S * 1000)
            streamed = True
        except Exception:
            streamed = False
        thread = panel.locator("#thread").inner_text()
        record.check(streamed, "the side panel streamed an answer to the end", thread[:300])
        answer = thread.replace(article_title, "").lower()           # the request card repeats the title
        record.check(any(word in answer for word in PAGE_WORDS), "the answer is about the page",
                     thread[:400])
        record.check(not panel.locator("#continue").is_disabled(), "Continue in CarlEgid is offered (a chat exists)")
        record.notes.append("panel: " + thread[:400])
        record.shot(panel, "panel")
    except Exception:
        for number, page in enumerate(context.pages):         # the pages as they were when it raised
            record.shot(page, f"exception_{number}")
        raise
    finally:
        context.close()


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def fake_scripts(media: Path) -> dict:
    """--fake: the fake Ollama's answers (tests/integration/fresh_install/fresh_fake_ollama.py) for the harness check."""
    return {
        "containing exactly the word ciao": [{"text": "## Goal\nThe file exists.\n## Steps\n"
                                                      "1. Write first_use_plan.txt with ciao.\n2. Read it back."}],
        "Write first_use_plan.txt with ciao": [{"tools": ["write_file"], "args": {"write_file": {
            "path": "first_use_plan.txt", "content": "ciao"}}}, {"text": "Done."}],
        "Play the local folder": [{"tools": ["play_media"], "args": {"play_media": {"path": str(media)}}},
                                  {"text": "Playing."}],
        "Play this video": [{"tools": ["play_media"], "args": {"play_media": {"url": YOUTUBE}}}, {"text": "Playing."}],
    }


def chromium() -> dict:
    """The installed Chromium for Testing (ms-playwright/chromium-*), newest first; else Playwright's own default.
    The full browser, not the headless shell: it loads extensions and fakes the camera and the microphone."""
    builds = sorted(Path("~/.cache/ms-playwright").expanduser().glob("chromium-*/chrome-linux64/chrome"), reverse=True)
    return {"executable_path": str(builds[0])} if builds else {"channel": "chromium"}


def launch_args(microphone: Path) -> list[str]:
    return ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            f"--use-file-for-fake-audio-capture={microphone}", "--autoplay-policy=no-user-gesture-required"]


def block_outside(context) -> None:
    """Nothing leaves this computer: only loopback addresses load (the embed's iframe element still renders)."""
    def route(request_route) -> None:
        host = request_route.request.url.split("/")[2] if "://" in request_route.request.url else ""
        if host.startswith(("127.0.0.1", "localhost", "[::1]")) or request_route.request.url.startswith(("data:",
                                                                                                         "blob:")):
            request_route.continue_()
        else:
            request_route.abort()
    context.route("**/*", route)


def scenario_runner(name: str, playwright, browser, app: SmokeApp, base: Path, material: dict, record: Feature):
    if name == "extension":
        return scenario_extension(playwright, app, record, base, material["article"])
    preferences = dict(SEEN)
    preferences.update({"camera": {"companion": True, "companionMic": False,
                                                               "companionSpeaker": False},
                        "voice": {"wakeWord": True, "language": "it", "companion": False}}.get(name, {}))
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
    context.add_init_script(init_script(app.token, preferences))
    block_outside(context)
    try:
        if name == "plan":
            scenario_plan(context, app, record)
        elif name == "automation":
            scenario_automation(context, app, record)
        elif name == "media":
            scenario_media(context, app, record, material["media"])
        elif name == "camera":
            scenario_camera(context, app, record)
        elif name == "voice":
            scenario_voice(context, app, record)
    finally:
        context.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="folder of the staging copy, results and screenshots")
    parser.add_argument("--only", default=",".join(SCENARIOS), help="comma-separated scenarios")
    parser.add_argument("--dry-run", action="store_true", help="start, sign in, stop: no model is asked anything")
    parser.add_argument("--lock-wait", type=float, default=600, help="seconds to wait for the staging / GPU locks")
    parser.add_argument("--fake", action="store_true",
                        help="check the harness itself: the fake Ollama's scripted answers on scratch ports, no GPU")
    args = parser.parse_args()
    wanted = [name.strip() for name in args.only.split(",") if name.strip()]
    unknown = set(wanted) - set(SCENARIOS)
    if unknown:
        parser.error(f"unknown scenarios: {sorted(unknown)}")
    from playwright.sync_api import sync_playwright

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    shots = out / "screenshots"
    shots.mkdir(exist_ok=True)
    started = time.monotonic()
    log = lambda text: print(f"[{time.monotonic() - started:6.1f}s] {text}", flush=True)       # noqa: E731
    report: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "scenarios": {}, "dry_run": args.dry_run}
    if args.fake:
        log("the harness check: the fake Ollama, scratch ports, no GPU (no lock needed)")
    else:
        log(f"taking the staging lock {STAGING_LOCK} (waits up to {args.lock_wait:.0f} s)")
    with contextlib.nullcontext() if args.fake else held(STAGING_LOCK, "staging", args.lock_wait):
        base = out / ("harness" if args.fake else "staging")
        if base.exists():
            shutil.rmtree(base)                            # the previous run's throwaway copy (this script's own)
        base.mkdir()
        material = {"media": make_media(base / "media"), "microphone": make_microphone(base / "microphone"),
                    "article": ArticleServer(base / "web")}
        if args.fake:
            app = SmokeApp(base, overlay=OVERLAY, home_links=SHARED_HOME_LINKS)
            app.fake.scripts.update(fake_scripts(material["media"]))
        else:
            app = SmokeApp(base, ollama_url=OLLAMA, ports=STAGING_PORTS, overlay=OVERLAY, home_links=SHARED_HOME_LINKS)
        try:
            log("starting the copy")
            app.start()
            log(f"staging up: {app.base_url}")
            config = app.api("GET", "/api/config")
            report["staging"] = {"ports": app.ports, "wake_word": config.get("wake_word"),
                                 "start_seconds": round(time.monotonic() - started, 1)}
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(args=launch_args(material["microphone"]), **chromium())
                if args.dry_run:
                    record = Feature("dry_run", shots)
                    context = browser.new_context()
                    context.add_init_script(init_script(app.token, SEEN))
                    page = Page(context, app, record)
                    record.check(page.page.locator("#composer textarea").count() == 1, "the page signed in")
                    record.shot(page.page, "signed_in")
                    report["scenarios"]["dry_run"] = record.as_dict()
                    context.close()
                else:
                    with contextlib.nullcontext() if args.fake else held(GPU_LOCK, "GPU", args.lock_wait):
                        cap = time.monotonic() + RUN_CAP_S
                        for name in wanted:
                            record = Feature(name, shots)
                            if time.monotonic() > cap:
                                record.status = "skip"
                                record.notes.append(f"the run's {RUN_CAP_S // 60}-minute cap was reached")
                            elif not args.fake and not wait_for_quiet_gpu(log):
                                record.status = "skip"
                                record.notes.append("someone chatted on the live CarlEgid for too long: yielded")
                            else:
                                log(f"scenario {name}")
                                try:
                                    scenario_runner(name, playwright, browser, app, base, material, record)
                                except Exception as exc:
                                    record.check(False, f"{type(exc).__name__}: {exc}"[:400], traceback.format_exc()[-1200:])
                                    if record.page is not None:
                                        record.shot(record.page, "exception")
                            record.seconds = time.monotonic() - record.started
                            report["scenarios"][name] = record.as_dict()
                            log(f"  {name}: {record.status} ({record.seconds:.0f} s)")
                            (out / "first_use.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
                browser.close()
        finally:
            app.stop()
            material["article"].stop()
            log("staging stopped")
    report["seconds"] = round(time.monotonic() - started, 1)
    for name in ("engine", "interface"):
        tail = app.log(name)
        errors = [line for line in tail.splitlines() if " ERROR " in line or "Traceback" in line]
        report.setdefault("log_errors", {})[name] = errors[-30:]
    (out / "first_use.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    log(f"results: {out / 'first_use.json'}")
    return 0 if all(r["status"] != "fail" for r in report["scenarios"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
