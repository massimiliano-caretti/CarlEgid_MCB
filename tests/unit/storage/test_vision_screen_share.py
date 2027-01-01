"""
Live screen sharing with voice (ScreenMode in interface/js/components/camera_mode.js, /api/camera/frame):
  - engine: sources "screen" / "screen_commentary" -> frames named screen_*.jpg, larger (interface.screen_frame_max_px),
    same storage policy (thumbnail after the turn unless kept), ownership, the screen commentary rate-limited on its
    own; the camera's frames and limits are unchanged;
  - interface: getDisplayMedia as the source (no audio), no button where the browser cannot share the screen, stopping
    the share from the browser's bar stops the mode, screen frames and camera frames never doubled or crossed, the
    screen's own commentary prompt and upload sources.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from engine.storage.camera_frames import CAMERA_ORIGIN, CAMERA_THUMB_ORIGIN, compact_camera_frames, save_camera_frame

INTERFACE_JS = Path(__file__).resolve().parents[3] / "interface" / "js"


def image_bytes(size=(2560, 1440)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (240, 240, 240)).save(output, format="PNG")
    return output.getvalue()


def test_screen_frames_keep_the_storage_policy(services):
    chat = services.conversations.create_conversation()
    frame = save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1920, prefix="screen")
    assert frame["name"].startswith("screen_") and frame["origin"] == CAMERA_ORIGIN
    with Image.open(frame["path"]) as image:
        assert image.size == (1920, 1080)
    assert compact_camera_frames(services.database, chat["id"], thumbnail_px=320) == 1
    assert services.files.get(frame["id"])["origin"] == CAMERA_THUMB_ORIGIN
    with pytest.raises(ValueError):
        save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1920, prefix="../x")


@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def upload(client, conversation_id, headers=None, **fields):
    return client.post("/api/camera/frame", data={"conversation_id": conversation_id, **fields}, headers=headers or {},
                       files={"file": ("screen.jpg", image_bytes(), "image/png")})


def test_screen_upload_is_larger_and_named_screen(client):
    chat = client.post("/api/conversations", json={}).json()
    screen = upload(client, chat["id"], source="screen").json()
    camera = upload(client, chat["id"], source="message").json()
    assert screen["name"].startswith("screen_") and camera["name"].startswith("camera_")
    services = client.app.state.services
    with Image.open(services.files.get(screen["id"])["path"]) as image:
        assert max(image.size) == services.settings.interface.screen_frame_max_px == 1920
    with Image.open(services.files.get(camera["id"])["path"]) as image:
        assert max(image.size) == services.settings.interface.camera_frame_max_px == 1024
    assert upload(client, chat["id"], source="screen", keep="true").json()["origin"] == "camera_kept"
    settings = client.get("/api/camera/settings").json()
    assert settings["screen_frame_max_px"] == 1920 and settings["frame_max_px"] == 1024


def test_screen_commentary_is_rate_limited_on_its_own(client):
    chat = client.post("/api/conversations", json={}).json()
    assert upload(client, chat["id"], source="screen_commentary").status_code == 200
    assert upload(client, chat["id"], source="screen_commentary").status_code == 429
    assert upload(client, chat["id"], source="commentary").status_code == 200      # the camera's own limit
    assert upload(client, chat["id"], source="commentary").status_code == 429
    assert upload(client, chat["id"], source="screen").status_code == 200          # messages are never limited


def test_screen_upload_respects_chat_ownership(client):
    headers = {"Authorization": "Bearer " + client.post("/api/auth/register", json={
        "username": "anna", "password": "segreta123-test-passphrase", "display_name": "Anna"}).json()["token"]}
    chat = client.post("/api/conversations", json={}, headers=headers).json()
    assert upload(client, chat["id"], source="screen").status_code == 404           # a network guest: not their chat
    assert upload(client, chat["id"], headers=headers, source="screen").status_code == 200


# ---------------------------------------------------------------------------
# Interface logic (Node, browser objects replaced by stubs)
# ---------------------------------------------------------------------------

NODE_SCRIPT = r"""
globalThis.window = { isSecureContext: true, addEventListener() {} };
const displayCalls = [];
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia() {} } };
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.document = { hidden: false, createElement: () => ({ getContext: () => null }), addEventListener() {} };
const camera = await import("./components/camera_mode.js");
const { appState } = await import("./state/app_state.js");
const results = {};
results.unavailable = camera.screenShareAvailable();
// Without getDisplayMedia (phones): no button at all, and nothing is attached
const hidden = new camera.ScreenMode({ client: {}, controller: {}, composer: {}, voiceOutput: {} });
results.hiddenButton = hidden.button === undefined;
results.hiddenAttach = await hidden.attachFrame("hi", [{ id: "a" }]);
navigator.mediaDevices.getDisplayMedia = async (constraints) => { displayCalls.push(constraints); return "stream"; };
results.available = camera.screenShareAvailable();

results.kinds = [{ origin: "camera", name: "camera_1.jpg" }, { origin: "camera_kept", name: "screen_1.jpg" },
  { origin: "camera" }, { origin: "upload", name: "screen_x.jpg" }].map(camera.frameKindOf);

// Both modes on: one frame of each device per message, the implicit prompts of one mode never get the other's frame
const uploads = [];
function mode(Class) {
  const item = Object.create(Class.prototype);
  Object.assign(item, {
    stream: {}, snapshot: null, sceneSignature: () => null, clearSnapshot() {}, maybeHighlight() {},
    captureBlob: async () => `${item.kind}-blob`,
    uploadFrame: async (blob, source) => {
      uploads.push([item.kind, blob, item.uploadSource(source)]);
      return { id: `${item.kind}${uploads.length}`, origin: "camera", name: `${item.kind}_x.jpg` };
    },
  });
  return item;
}
const cam = mode(camera.CameraMode);
const screen = mode(camera.ScreenMode);
const attach = async (text, attachments) => screen.attachFrame(text, await cam.attachFrame(text, attachments));
results.both = (await attach("what is this?", [])).map((item) => item.id);
results.screenCommentary = (await attach(camera.SCREEN_COMMENTARY_PROMPT, [{ id: "s0", origin: "camera", name: "screen_0.jpg" }])).map((item) => item.id);
results.cameraCommentary = (await attach(camera.COMMENTARY_PROMPT, [{ id: "c0", origin: "camera", name: "camera_0.jpg" }])).map((item) => item.id);
results.cameraRequest = (await attach(camera.cameraRequestText({ question: "q" }), [])).map((item) => item.id);
results.uploads = uploads;
results.sources = [screen.uploadSource("message"), screen.uploadSource("snapshot"), screen.uploadSource("commentary"),
  cam.uploadSource("commentary")];
results.prompts = [screen.commentaryPrompt === camera.SCREEN_COMMENTARY_PROMPT, cam.commentaryPrompt === camera.COMMENTARY_PROMPT];
results.sizes = [cam.frameMaxPx, screen.frameMaxPx];
screen.screenMaxPx = 1600;
results.configured = screen.frameMaxPx;

// The stream comes from getDisplayMedia (no audio); ending the track (the browser's "Stop sharing") stops the mode
const listeners = {};
const track = { addEventListener: (name, fn) => { listeners[name] = fn; }, stop() {}, getSettings: () => ({}) };
navigator.mediaDevices.getDisplayMedia = async (constraints) => {
  displayCalls.push(constraints);
  return { getTracks: () => [track], getVideoTracks: () => [track] };
};
const live = Object.create(camera.ScreenMode.prototype);
let stopped = 0;
Object.assign(live, { devices: [], video: { play: async () => {} }, updateIndicators() {}, setCommentary() {},
  clearSnapshot() {}, clearHighlights() {} });
await live.openStream();
results.display = displayCalls[displayCalls.length - 1];
results.devices = live.devices.length;
results.activeBefore = live.active;
const originalStop = live.stop.bind(live);
live.stop = () => { stopped += 1; originalStop(); };
listeners.ended();
results.stopped = stopped;
results.activeAfter = live.active;
results.labels = Object.keys(camera.ScreenMode.prototype.labels.call({})).sort();
console.log(JSON.stringify(results));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_interface_screen_mode_logic():
    completed = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT], cwd=INTERFACE_JS,
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    results = json.loads(completed.stdout.strip().splitlines()[-1])
    assert results["unavailable"] is False and results["available"] is True
    assert results["hiddenButton"] is True and results["hiddenAttach"] == [{"id": "a"}]
    assert results["kinds"] == ["camera", "screen", "camera", ""]
    assert results["both"] == ["camera1", "screen2"]                          # one frame of each device
    assert results["screenCommentary"] == ["s0"]                              # its own frame only
    assert results["cameraCommentary"] == ["c0"]
    assert results["cameraRequest"] == ["camera3"]                            # look_through_camera: camera only
    assert results["uploads"][:2] == [["camera", "camera-blob", "message"], ["screen", "screen-blob", "screen"]]
    assert results["sources"] == ["screen", "screen", "screen_commentary", "commentary"]
    assert results["prompts"] == [True, True]
    assert results["sizes"] == [1024, 1920] and results["configured"] == 1600
    assert results["display"]["audio"] is False and "video" in results["display"]
    assert results["devices"] == 0 and results["activeBefore"] is True
    assert results["stopped"] == 1 and results["activeAfter"] is False
    assert results["labels"] == sorted(["button", "name", "buttonOn", "preview", "indicator", "off", "commentary",
                                        "denied", "started"])
