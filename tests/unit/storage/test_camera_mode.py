"""
Tests of the camera mode: validation and re-encoding of the frames, storage policy
(full frame -> thumbnail after the turn, unless kept), API (ownership, rate limit of the
live commentary) and the browser logic (frame difference, attachment of the frame).
"""

import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from engine.storage.camera_frames import (
    CAMERA_KEPT_ORIGIN, CAMERA_ORIGIN, CAMERA_THUMB_ORIGIN, CommentaryRateLimiter, InvalidFrameError,
    compact_after_turn, compact_camera_frames, prepare_frame, save_camera_frame,
)

INTERFACE_JS = Path(__file__).resolve().parents[3] / "interface" / "js"


def image_bytes(size=(1920, 1080), fmt="PNG", exif=False) -> bytes:
    image = Image.new("RGB", size, (200, 30, 30))
    output = io.BytesIO()
    if exif:
        data = Image.Exif()
        data[0x010F] = "PhoneMaker"          # camera maker
        image.save(output, format=fmt, exif=data)
    else:
        image.save(output, format=fmt)
    return output.getvalue()


# ---------------------------------------------------------------------------
# Image processing
# ---------------------------------------------------------------------------

def test_prepare_frame_downscales_and_strips_metadata():
    jpeg = prepare_frame(image_bytes(fmt="JPEG", exif=True), max_px=1024)
    with Image.open(io.BytesIO(jpeg)) as image:
        assert image.format == "JPEG"
        assert max(image.size) == 1024 and image.size == (1024, 576)
        assert not image.getexif()


def test_prepare_frame_never_enlarges():
    with Image.open(io.BytesIO(prepare_frame(image_bytes((320, 240)), max_px=1024))) as image:
        assert image.size == (320, 240)


@pytest.mark.parametrize("data", [b"not an image", b"", image_bytes((10, 10), fmt="GIF")])
def test_prepare_frame_rejects_invalid_data(data):
    with pytest.raises(InvalidFrameError):
        prepare_frame(data, max_px=1024)


def test_rate_limiter_allows_one_frame_per_interval():
    now = [100.0]
    limiter = CommentaryRateLimiter(clock=lambda: now[0])
    assert limiter.retry_after("anna", 10) == 0
    assert limiter.retry_after("anna", 10) == pytest.approx(10)
    assert limiter.retry_after("luca", 10) == 0                 # per user
    now[0] += 4
    assert limiter.retry_after("anna", 10) == pytest.approx(6)
    now[0] += 6
    assert limiter.retry_after("anna", 10) == 0


# ---------------------------------------------------------------------------
# Storage policy
# ---------------------------------------------------------------------------

def test_frames_shrink_to_thumbnails_unless_kept(services):
    chat = services.conversations.create_conversation()
    temporary = save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)
    kept = save_camera_frame(services.files, chat["id"], image_bytes(), keep=True, max_px=1024)
    assert temporary["kind"] == "image" and temporary["name"].startswith("camera_") and temporary["name"].endswith(".jpg")
    assert (temporary["origin"], kept["origin"]) == (CAMERA_ORIGIN, CAMERA_KEPT_ORIGIN)

    assert compact_camera_frames(services.database, chat["id"], thumbnail_px=320) == 1
    with Image.open(temporary["path"]) as image:
        assert max(image.size) == 320
    with Image.open(kept["path"]) as image:
        assert max(image.size) == 1024
    assert services.files.get(temporary["id"])["origin"] == CAMERA_THUMB_ORIGIN
    assert services.files.get(temporary["id"])["path"] == temporary["path"]     # message attachments stay valid
    assert compact_camera_frames(services.database, chat["id"], thumbnail_px=320) == 0   # only once


def test_compaction_is_limited_to_the_chat_and_never_raises(services):
    first = services.conversations.create_conversation()
    second = services.conversations.create_conversation()
    frame = save_camera_frame(services.files, second["id"], image_bytes(), keep=False, max_px=1024)
    compact_after_turn(services, first["id"])
    assert services.files.get(frame["id"])["origin"] == CAMERA_ORIGIN
    Path(frame["path"]).write_bytes(b"corrupted")
    compact_after_turn(services, second["id"])                 # a broken file is skipped, not an error
    assert services.files.get(frame["id"])["origin"] == CAMERA_ORIGIN


def test_end_of_turn_compacts_the_frames(services):
    import asyncio

    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.agents.runs.turn_broadcast import TurnBroadcast

    chat = services.conversations.create_conversation()
    frame = save_camera_frame(services.files, chat["id"], image_bytes(), keep=False, max_px=1024)

    async def finished_turn():
        runner = ChatRunner(services)
        task = asyncio.create_task(asyncio.sleep(0))
        await task
        runner._active[chat["id"]] = task
        runner._turn_finished(chat["id"], task, TurnBroadcast(chat["id"], None), ChatTurnRequest(conversation_id=chat["id"], temporary=True))

    asyncio.run(finished_turn())
    assert services.files.get(frame["id"])["origin"] == CAMERA_THUMB_ORIGIN


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def upload(client, conversation_id, data=None, headers=None, **fields):
    return client.post("/api/camera/frame", data={"conversation_id": conversation_id, **fields}, headers=headers or {},
                       files={"file": ("camera.jpg", data if data is not None else image_bytes(fmt="JPEG"), "image/jpeg")})


def test_camera_settings_endpoint(client):
    settings = client.get("/api/camera/settings").json()
    assert settings["keep_frames"] is False
    assert settings["commentary_min_interval_s"] >= 1 and settings["thumbnail_px"] < settings["frame_max_px"]


def test_frame_upload_becomes_an_image_attachment(client):
    chat = client.post("/api/conversations", json={}).json()
    response = upload(client, chat["id"])
    assert response.status_code == 200, response.text
    info = response.json()
    assert info["kind"] == "image" and info["origin"] == CAMERA_ORIGIN and info["mime"] == "image/jpeg"
    assert upload(client, chat["id"], keep="true").json()["origin"] == CAMERA_KEPT_ORIGIN
    assert client.get(info["url"]).status_code == 200
    assert upload(client, chat["id"], data=b"<script>").status_code == 400
    assert upload(client, chat["id"], source="video").status_code == 422


def test_frame_upload_respects_chat_ownership(client):
    headers = {"Authorization": "Bearer " + client.post("/api/auth/register", json={
        "username": "anna", "password": "segreta123-test-passphrase", "display_name": "Anna"}).json()["token"]}
    chat = client.post("/api/conversations", json={}, headers=headers).json()
    assert upload(client, chat["id"]).status_code == 404                     # guest: not their chat
    assert upload(client, chat["id"], headers=headers).status_code == 200
    assert upload(client, "../../etc").status_code == 404


def test_live_commentary_is_rate_limited(client):
    chat = client.post("/api/conversations", json={}).json()
    assert upload(client, chat["id"], source="commentary").status_code == 200
    assert upload(client, chat["id"], source="commentary").status_code == 429
    assert upload(client, chat["id"], source="message").status_code == 200   # the user's own messages are never limited


# ---------------------------------------------------------------------------
# Interface logic (Node, with the browser objects replaced by stubs)
# ---------------------------------------------------------------------------

NODE_SCRIPT = r"""
globalThis.window = { isSecureContext: true, addEventListener() {} };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia() {} } };
const store = {};
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); }, removeItem() {} };
globalThis.document = { hidden: false, createElement: () => ({ getContext: () => null }), addEventListener() {} };
const camera = await import("./components/camera_mode.js");
const { appState } = await import("./state/app_state.js");
const results = {};
results.difference = camera.signatureDifference(new Uint8Array([0, 10, 20]), new Uint8Array([3, 10, 23]));
results.differenceMissing = camera.signatureDifference(null, new Uint8Array([1]));
results.scaled = camera.scaledSize(1920, 1080, 1024);
results.portrait = camera.scaledSize(720, 1280, 1024);
results.reason = camera.cameraUnavailableReason();

// attachFrame without running the constructor (no DOM): stubs for capture and upload
const mode = Object.create(camera.CameraMode.prototype);
const uploads = [];
Object.assign(mode, {
  stream: null, snapshot: null, sceneSignature: () => null, clearSnapshot() { this.snapshot = null; },
  captureBlob: async () => "live-blob",
  uploadFrame: async (blob, source) => { uploads.push([blob, source]); return { id: "f" + uploads.length, origin: "camera" }; },
});
results.off = await mode.attachFrame("hi", [{ id: "a" }]);
mode.stream = {};
results.on = await mode.attachFrame("hi", [{ id: "a" }]);
mode.snapshot = { blob: "snap-blob", url: "blob:x" };
results.snap = await mode.attachFrame("hi", []);
results.already = await mode.attachFrame("hi", [{ id: "c", origin: "camera" }]);
results.uploads = uploads;

// Live commentary: no frame when the scene did not change, one when it did, none while busy
const sent = [];
Object.assign(mode, {
  commentary: true, commentaryInFlight: false, inactivityS: 180, minIntervalS: 10, lastActivity: Date.now(),
  lastCommentaryAt: 0, lastSignature: new Uint8Array([10, 10]), voiceOutput: { speaking: false },
  composer: { textarea: { value: "" } }, controller: { send: async (message) => { sent.push(message); } },
});
mode.sceneSignature = () => new Uint8Array([12, 11]);
await mode.commentaryTick();
results.unchanged = sent.length;
mode.sceneSignature = () => new Uint8Array([90, 120]);
appState.set({ busy: true });
await mode.commentaryTick();
results.busy = sent.length;
appState.set({ busy: false });
await mode.commentaryTick();
results.changed = sent.map((m) => [m.text === camera.COMMENTARY_PROMPT, m.attachments.length]);
results.lastSource = uploads[uploads.length - 1][1];
await mode.commentaryTick();
results.rateLimited = sent.length;
console.log(JSON.stringify(results));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_interface_camera_logic():
    completed = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT], cwd=INTERFACE_JS,
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    results = json.loads(completed.stdout.strip().splitlines()[-1])
    assert results["difference"] == 2 and results["differenceMissing"] is None    # Infinity -> null in JSON
    assert results["scaled"] == {"width": 1024, "height": 576}
    assert results["portrait"] == {"width": 576, "height": 1024}
    assert results["reason"] == ""
    assert results["off"] == [{"id": "a"}]                                       # camera off: nothing attached
    assert [item["id"] for item in results["on"]] == ["a", "f1"]
    assert [item["id"] for item in results["snap"]] == ["f2"]
    assert results["already"] == [{"id": "c", "origin": "camera"}]               # never two frames for one message
    assert results["uploads"][:2] == [["live-blob", "message"], ["snap-blob", "snapshot"]]
    assert results["unchanged"] == 0 and results["busy"] == 0
    assert results["changed"] == [[True, 1]] and results["lastSource"] == "commentary"
    assert results["rateLimited"] == 1                                           # the interval has not passed yet
