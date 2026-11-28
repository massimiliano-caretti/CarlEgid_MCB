"""
Regression (live, 2026-10-06): "dimmi cosa vedi nella webcam" took a screenshot of the desktop instead of opening
the camera. look_through_camera ends the turn with a camera_request card; the interface turns camera mode on and
sends the frame with the question as the next message.
"""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.agents.tool_choice.tool_selector import ToolSelector
from engine.tools.framework.base import ToolContext
from engine.tools.media.camera import LookThroughCameraTool

INTERFACE_JS = Path(__file__).resolve().parents[5] / "interface" / "js"


def test_tool_ends_the_turn_with_a_camera_request_card(services):
    """The web interface opens the camera itself: the turn ends with the card."""
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit, interactive=True)
    context.client = "web"
    result = asyncio.run(LookThroughCameraTool().run({"question": "what is on the desk?"}, context))
    assert result.end_turn and result.ok and result.end_text == "📷 what is on the desk?"
    assert result.cards[0]["kind"] == "camera_request" and result.cards[0]["question"] == "what is on the desk?"


def test_vscode_turn_captures_on_this_computer_and_reads_the_frame(services, monkeypatch, tmp_path):
    """The VS Code panel cannot open the camera (regression 2026-10-10: "non ho accesso alla webcam"): the engine
    takes the frame itself and the vision model reads it in the same turn."""
    from engine.domains.everyday.cameras import local_webcam

    async def emit(event):
        return None

    async def fake_capture(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\xff\xd8jpeg")
        return target

    asked = []

    async def describe_path(path, prompt):
        asked.append((path, prompt))
        return "A sheet with: 3x + 5 = 20"

    monkeypatch.setattr(local_webcam, "capture", fake_capture)
    monkeypatch.setattr(services.vision, "describe_path", describe_path)
    context = ToolContext(conversation_id="c-vs", model_name="m", services=services, emit=emit, interactive=True)
    context.client = "vscode"
    result = asyncio.run(LookThroughCameraTool().run({"question": "solve the expression on the sheet"}, context))
    assert result.ok and not result.end_turn and not result.cards
    assert "3x + 5 = 20" in result.output and result.files and result.files[0].suffix == ".jpg"
    assert asked and "solve the expression on the sheet" in asked[0][1] and "EXACTLY" in asked[0][1]


def test_vscode_turn_without_a_webcam_says_why(services, monkeypatch):
    from engine.domains.everyday.cameras import local_webcam

    async def emit(event):
        return None

    async def no_camera(target):
        raise local_webcam.WebcamError("no webcam found on this computer")

    monkeypatch.setattr(local_webcam, "capture", no_camera)
    context = ToolContext(conversation_id="c-vs2", model_name="m", services=services, emit=emit, interactive=True)
    context.client = ""                                  # a VS Code panel not reloaded yet sends no client
    result = asyncio.run(LookThroughCameraTool().run({}, context))
    assert not result.ok and "no webcam found" in result.output


def test_network_user_never_triggers_the_engine_webcam(services, monkeypatch):
    from engine.domains.everyday.cameras import local_webcam

    async def emit(event):
        return None

    async def forbidden(target):
        raise AssertionError("the computer's webcam must not be used for a network user")

    monkeypatch.setattr(local_webcam, "capture", forbidden)
    context = ToolContext(conversation_id="c-net", model_name="m", services=services, emit=emit, restricted=True,
                          interactive=True)
    context.client = "vscode"
    result = asyncio.run(LookThroughCameraTool().run({}, context))
    assert result.end_turn and result.cards[0]["kind"] == "camera_request"


def test_capture_commands_per_os(monkeypatch):
    from engine.domains.everyday.cameras import local_webcam

    monkeypatch.setattr(local_webcam.platform, "system", lambda: "Linux")
    monkeypatch.setattr(local_webcam.glob, "glob", lambda pattern: ["/dev/video1", "/dev/video0"])
    linux = asyncio.run(local_webcam._sources("ffmpeg"))
    assert linux[0] == ["-f", "v4l2", "-video_size", local_webcam.SIZE, "-i", "/dev/video0"]
    monkeypatch.setattr(local_webcam.platform, "system", lambda: "Darwin")
    assert asyncio.run(local_webcam._sources("ffmpeg"))[0][:2] == ["-f", "avfoundation"]

    async def listed(ffmpeg):
        return ["HD Webcam"]

    monkeypatch.setattr(local_webcam.platform, "system", lambda: "Windows")
    monkeypatch.setattr(local_webcam, "_windows_devices", listed)
    assert asyncio.run(local_webcam._sources("ffmpeg")) == [["-f", "dshow", "-i", "video=HD Webcam"]]


@pytest.mark.parametrize("text", ["dimmi cosa vedi nella webcam", "guardami dalla telecamera",
                                  "what do you see in my camera?"])
def test_camera_requests_offer_the_camera_tool_even_in_coding_mode(services, text):
    selector = ToolSelector(services.tools, services.ollama, "missing-model")
    for coding in (False, True):
        names = [t.name for t in asyncio.run(selector.select(text, True, conversation_id=f"c-{coding}", coding=coding))]
        assert "look_through_camera" in names


NODE_SCRIPT = r"""
globalThis.window = { isSecureContext: true, addEventListener() {} };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia() {} } };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.document = { hidden: false, createElement: () => ({ getContext: () => null }), addEventListener() {} };
const camera = await import("./components/camera_mode.js");
const { appState } = await import("./state/app_state.js");
const results = {};
results.text = camera.cameraRequestText({ question: "what is on the desk?" });
results.plain = camera.cameraRequestText({});
const mode = Object.create(camera.CameraMode.prototype);
const sent = [];
let started = 0;
Object.assign(mode, {
  stream: null, video: { videoWidth: 0 },
  start: async function () { started += 1; this.stream = {}; setTimeout(() => { this.video.videoWidth = 640; }, 50); },
  controller: { send: async (message) => { sent.push(message); } },
});
appState.set({ busy: true });
setTimeout(() => appState.set({ busy: false }), 300);
await mode.answerRequest({ question: "how many fingers?" });
results.started = started;
await mode.answerRequest({ question: "again" });          // camera already on: not started twice
results.startedAgain = started;
results.sent = sent.map((m) => m.text);
console.log(JSON.stringify(results));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_interface_opens_the_camera_and_sends_the_frame_after_the_turn():
    completed = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT], cwd=INTERFACE_JS,
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    results = json.loads(completed.stdout.strip().splitlines()[-1])
    assert results["text"] == "[Camera] Here is the camera frame you asked for. what is on the desk?"
    assert results["plain"] == "[Camera] Here is the camera frame you asked for."
    assert results["started"] == 1 and results["startedAgain"] == 1
    assert results["sent"] == ["[Camera] Here is the camera frame you asked for. how many fingers?",
                               "[Camera] Here is the camera frame you asked for. again"]


def test_unattended_turns_never_use_the_computer_webcam(services, monkeypatch):
    """Automations, scheduled tasks and remote channels (not interactive) never take a photo on this computer."""
    from engine.domains.everyday.cameras import local_webcam

    async def emit(event):
        return None

    async def forbidden(target):
        raise AssertionError("no photo in an unattended turn")

    monkeypatch.setattr(local_webcam, "capture", forbidden)
    context = ToolContext(conversation_id="c-auto", model_name="m", services=services, emit=emit, interactive=False)
    result = asyncio.run(LookThroughCameraTool().run({}, context))
    assert result.end_turn and result.cards[0]["kind"] == "camera_request"
