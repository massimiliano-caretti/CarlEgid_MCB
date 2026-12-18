"""
Highlight boxes on camera / screen frames (engine/assistant/highlight_boxes.py, POST /api/camera/boxes, camera_mode.js):
  - parsing and validation of the vision model's reply: normalised, per-mille (Qwen-VL) and pixel coordinates, fenced
    or chatty JSON, invalid / tiny / whole-frame boxes dropped, nothing usable -> [];
  - the route: per user (the chat must be theirs), the frame is not stored, one vision call (mocked), a failing
    model gives no boxes, one request at a time per user;
  - the interface: "which one / where" questions only, the per-user switch (default: the engine setting, off), the
    boxes asked only after the answer ended, drawn as percentages over the frozen frame.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from engine.assistant.highlight_boxes import boxes_prompt, locate, parse_boxes

INTERFACE_JS = Path(__file__).resolve().parents[3] / "interface" / "js"


def image_bytes(size=(1280, 720)) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", size, (10, 200, 10)).save(output, format="PNG")
    return output.getvalue()


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def test_normalised_boxes():
    boxes = parse_boxes('{"boxes": [{"label": "red mug", "box": [0.1, 0.2, 0.4, 0.6]}]}')
    assert boxes == [{"label": "red mug", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]


def test_per_mille_and_pixel_coordinates():
    per_mille = parse_boxes('[{"bbox_2d": [100, 200, 400, 600], "label": "cup"}]', 1280, 720)
    assert per_mille == [{"label": "cup", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]
    # Beyond 1000: pixels of the frame that was sent (all values <= 1000 are read as per-mille, the Qwen-VL convention)
    pixels = parse_boxes('{"boxes": [{"box": [640, 360, 1152, 648]}]}', 1280, 720)
    assert pixels == [{"label": "", "x": 0.5, "y": 0.5, "w": 0.4, "h": 0.4}]
    assert parse_boxes('{"boxes": [{"box": [128, 72, 5000, 360]}]}', 1280, 720) == []   # outside the frame


def test_chatty_and_fenced_replies_and_swapped_corners():
    reply = 'Sure! Here it is:\n```json\n{"boxes": [{"name": "keys", "bbox": [0.5, 0.6, 0.3, 0.2]}]}\n```\nHope it helps.'
    assert parse_boxes(reply) == [{"label": "keys", "x": 0.3, "y": 0.2, "w": 0.2, "h": 0.4}]


@pytest.mark.parametrize("reply", [
    "", "I cannot see any mug.", '{"boxes": []}', '{"boxes": [{"box": [0.1, 0.2]}]}',
    '{"boxes": [{"box": ["a", "b", "c", "d"]}]}', '{"boxes": [{"box": [-0.1, 0.2, 0.4, 0.6]}]}',
    '{"boxes": [{"box": [0.1, 0.1, 0.105, 0.105]}]}',              # too small: noise
    '{"boxes": [{"box": [0, 0, 1, 1]}]}',                          # the whole frame points at nothing
    '{"boxes": [{"box": [NaN, 0, 1, 1]}]}',
])
def test_nothing_valid_gives_no_boxes(reply):
    assert parse_boxes(reply, 1280, 720) == []


def test_limits_on_count_and_label():
    many = json.dumps({"boxes": [{"label": "x" * 200, "box": [0.01 * i, 0.1, 0.01 * i + 0.1, 0.3]} for i in range(20)]})
    boxes = parse_boxes(many)
    assert len(boxes) == 6 and all(len(box["label"]) == 60 for box in boxes)


def test_prompt_carries_the_question_safely():
    prompt = boxes_prompt('which "one" is   the\nsugar?' + "x" * 1000)
    assert "which 'one' is the sugar?" in prompt and '{"boxes": []}' in prompt and len(prompt) < 1200


def test_locate_makes_one_call_and_survives_failures():
    calls = []

    class Vision:
        async def describe_bytes(self, data, question):
            calls.append(question)
            return '{"boxes": [{"label": "mug", "box": [0.1, 0.2, 0.4, 0.6]}]}'

    class Broken:
        async def describe_bytes(self, data, question):
            raise RuntimeError("No model with vision capability available in Ollama")

    jpeg = io.BytesIO()
    Image.new("RGB", (64, 48)).save(jpeg, format="JPEG")
    assert asyncio.run(locate(Vision(), jpeg.getvalue(), "which mug?"))[0]["label"] == "mug" and len(calls) == 1
    assert asyncio.run(locate(Broken(), jpeg.getvalue(), "which mug?")) == []
    # A frame PIL cannot read: the normalised boxes of the reply are still usable, never a crash
    assert asyncio.run(locate(Vision(), b"not an image", "which mug?"))[0]["label"] == "mug"


# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def ask_boxes(client, conversation_id, data=None, headers=None, **fields):
    return client.post("/api/camera/boxes", headers=headers or {},
                       data={"conversation_id": conversation_id, "question": "which mug is mine?", **fields},
                       files={"file": ("camera.jpg", data if data is not None else image_bytes(), "image/png")})


def test_boxes_route_is_per_user_and_stores_nothing(client):
    services = client.app.state.services
    seen = []

    async def describe_bytes(data, question):
        with Image.open(io.BytesIO(data)) as image:
            seen.append((image.format, image.size))
        return '{"boxes": [{"label": "mug", "box": [0.1, 0.2, 0.4, 0.6]}]}'

    services.vision.describe_bytes = describe_bytes
    headers = {"Authorization": "Bearer " + client.post("/api/auth/register", json={
        "username": "anna", "password": "segreta123-test-passphrase", "display_name": "Anna"}).json()["token"]}
    chat = client.post("/api/conversations", json={}, headers=headers).json()
    assert ask_boxes(client, chat["id"]).status_code == 404                     # guest: not their chat
    assert ask_boxes(client, "../../etc", headers=headers).status_code == 404
    response = ask_boxes(client, chat["id"], headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"boxes": [{"label": "mug", "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]}
    assert seen == [("JPEG", (1024, 576))]                                       # re-encoded, camera size
    ask_boxes(client, chat["id"], headers=headers, source="screen", data=image_bytes((2560, 1440)))
    assert seen[-1] == ("JPEG", (services.settings.interface.screen_frame_max_px,
                                 services.settings.interface.screen_frame_max_px * 9 // 16))
    assert not services.database.query("SELECT 1 FROM files WHERE conversation_id = ?", (chat["id"],))   # not stored
    assert ask_boxes(client, chat["id"], headers=headers, data=b"<script>").status_code == 400
    assert ask_boxes(client, chat["id"], headers=headers, source="video").status_code == 422


def test_boxes_route_without_a_valid_answer_returns_nothing(client):
    services = client.app.state.services

    async def describe_bytes(data, question):
        return "There are two mugs, the one on the left is yours."

    services.vision.describe_bytes = describe_bytes
    chat = client.post("/api/conversations", json={}).json()
    assert ask_boxes(client, chat["id"]).json() == {"boxes": []}


def test_settings_expose_the_switch_off_by_default(client):
    settings = client.get("/api/camera/settings").json()
    assert settings["highlight_boxes"] is False


# ---------------------------------------------------------------------------
# Interface logic (Node, browser objects replaced by stubs)
# ---------------------------------------------------------------------------

NODE_SCRIPT = r"""
globalThis.window = { isSecureContext: true, addEventListener() {} };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = { mediaDevices: { getUserMedia() {} } };
const store = {};
globalThis.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); }, removeItem() {} };
globalThis.document = { hidden: false, createElement: () => ({ getContext: () => null }), addEventListener() {} };
globalThis.FormData = class { constructor() { this.fields = {}; } append(k, v) { this.fields[k] = v; } };
const camera = await import("./components/camera_mode.js");
const { appState } = await import("./state/app_state.js");
const results = {};
results.questions = ["Which one is the sugar?", "dove sono le mie chiavi?", "quale tazza è la mia?", "where's the cat",
  "Mostrami dove è il gatto", "What a nice day", "Describe the room", "[Live camera commentary] where is it"]
  .map(camera.isLocateQuestion);
results.style = camera.boxStyle({ x: 0.1, y: 0.2, w: 0.3, h: 0.4 });
results.badStyles = [{ x: -1, y: 0, w: 0.2, h: 0.2 }, { x: 0.9, y: 0, w: 0.5, h: 0.2 }, { x: 0, y: 0, w: 0, h: 0.2 },
  { x: "a", y: 0, w: 0.2, h: 0.2 }, null].map(camera.boxStyle);

// maybeHighlight: nothing while the switch is off; with it on, the request waits for the end of the answer
const requests = [];
const shown = [];
const mode = Object.create(camera.CameraMode.prototype);
Object.assign(mode, {
  stream: {}, controller: { ensureConversation: async () => "chat-1" },
  client: { request: async (path, options) => {
    if (path === "/api/camera/settings") return { highlight_boxes: false };
    requests.push({ path, busy: appState.get("busy"), fields: options.body.fields });
    return { boxes: [{ label: "mug", x: 0.1, y: 0.2, w: 0.3, h: 0.4 }] };
  } },
  showHighlights: (blob, boxes) => shown.push([blob, boxes]),
});
await mode.maybeHighlight("blob", "which mug is mine?");
results.offRequests = requests.length;
appState.setPreference("cameraHighlightBoxes", true);
await mode.maybeHighlight("blob", "describe the room");
results.notLocate = requests.length;
appState.set({ busy: false });
setTimeout(() => appState.set({ busy: true }), 50);
setTimeout(() => appState.set({ busy: false }), 400);
await mode.maybeHighlight("blob", "which mug is mine?");
results.requests = requests.map((r) => [r.path, r.busy, r.fields.question, r.fields.source, r.fields.conversation_id]);
results.shown = shown.map(([blob, boxes]) => [blob, boxes.length]);
console.log(JSON.stringify(results));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")
def test_interface_highlight_logic():
    completed = subprocess.run(["node", "--input-type=module", "-e", NODE_SCRIPT], cwd=INTERFACE_JS,
                               capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    results = json.loads(completed.stdout.strip().splitlines()[-1])
    assert results["questions"] == [True, True, True, True, True, False, False, False]
    assert results["style"] == {"left": "10%", "top": "20%", "width": "30%", "height": "40%"}
    assert results["badStyles"] == [None, None, None, None, None]
    assert results["offRequests"] == 0 and results["notLocate"] == 0                 # off by default; only locate questions
    assert results["requests"] == [["/api/camera/boxes", False, "which mug is mine?", "camera", "chat-1"]]  # after the answer
    assert results["shown"] == [["blob", 1]]
