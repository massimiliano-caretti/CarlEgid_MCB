"""
Proposal item 08: the OpenAI Videos API (/v1/videos, OpenAI API spec 2.3.0) on CarlEgid's own video model. No
ComfyUI, GPU or ffmpeg runs: run_comfy_workflow writes a small animated WebP, the MP4 conversion copies it. The
generation runs in the TestClient's event loop, so the tests poll the video like a client does.
"""

from __future__ import annotations

import base64
import io
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from tests.unit.llm.catalogue.test_api_compat import app_client  # noqa: F401 - fixture

VIDEO_MODEL = {"unet_gguf": "Wan2.2-TI2V-5B-Q8_0.gguf", "clip": "c.safetensors", "vae": "v.safetensors",
               "width": 832, "height": 480, "length": 49, "fps": 24}
PROMPT = "a secret prompt that must never be kept"
OBJECT_FIELDS = {"id", "object", "model", "status", "progress", "created_at", "completed_at", "expires_at", "size",
                 "seconds", "quality", "error", "remixed_from_video_id"}
LAN = ("192.168.1.50", 50001)


def png_bytes(size=(40, 30), color=(200, 30, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def openai_error(response, status: int, param: str | None = None, code: str | None = None) -> dict:
    assert response.status_code == status, response.text
    body = response.json()["error"]
    assert set(response.json()) == {"error"} and set(body) == {"message", "type", "param", "code"}
    if param is not None:
        assert body["param"] == param
    if code is not None:
        assert body["code"] == code
    return body


class FakeComfy:
    """run_comfy_workflow and the MP4 conversion, recorded; `hold` keeps a generation running until released."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.runs, self.cancelled = folder, [], []
        self.hold, self.release = False, threading.Event()
        self.fail: Exception | None = None
        self.picture = True

    async def run_comfy_workflow(self, context, workflow, start_image=None, uploads=None):
        import asyncio

        self.runs.append({"conversation": context.conversation_id, "workflow": workflow, "start_image": start_image,
                          "start_bytes": start_image.read_bytes() if start_image else None})
        await context.status("Loading the diffusion model...")
        try:
            while self.hold and not self.release.is_set():
                await asyncio.sleep(0.01)
        except asyncio.CancelledError:
            self.cancelled.append(context.conversation_id)
            raise
        for step in (5, 10, 20):
            from engine.core.i18n import msg
            await context.status(msg("Generation: step {step}/{total}", step=step, total=20))
        if self.fail is not None:
            raise self.fail
        path = self.folder / f"video_{len(self.runs):05d}_.webp"
        if self.picture:
            frames = [Image.new("RGB", (64, 36), (index * 20, 0, 0)) for index in range(12)]
            frames[0].save(path, "WEBP", save_all=True, append_images=frames[1:], duration=40)
        else:
            path.write_bytes(b"not a picture")
        return [path]

    async def convert(self, path, fps=24.0):
        target = path.with_suffix(".mp4")
        target.write_bytes(b"MP4:" + path.read_bytes()[:16])
        return target


@pytest.fixture()
def comfy(app_client, monkeypatch, tmp_path):
    from engine.api.compat import video_jobs, video_store
    from engine.tools.media import generation

    outputs = tmp_path / "comfy_outputs"
    outputs.mkdir()
    fake = FakeComfy(outputs)
    services = app_client.app_ref.state.services
    monkeypatch.setattr(generation, "run_comfy_workflow", fake.run_comfy_workflow)
    monkeypatch.setattr(generation, "convert_webp_to_mp4", fake.convert)
    monkeypatch.setattr(services.settings.comfyui, "video_model", dict(VIDEO_MODEL))
    if services.comfy is None:
        monkeypatch.setattr(services, "comfy", object())
        monkeypatch.setattr(services, "comfy_server", object())
    monkeypatch.setattr(video_store, "_STORES", {})
    monkeypatch.setattr(video_jobs, "_JOBS", None)                # no job of another test's engine is counted
    yield fake
    fake.release.set()


def wait_done(client, video_id: str, headers=None, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/v1/videos/{video_id}", headers=headers or {}).json()
        if body.get("status") in ("completed", "failed"):
            return body
        time.sleep(0.02)
    raise AssertionError(f"video {video_id} still {body.get('status')}")


def wait_running(client, comfy: FakeComfy, count: int = 1) -> None:
    deadline = time.monotonic() + 10
    while len(comfy.runs) < count:
        assert time.monotonic() < deadline, "the generation never started"
        time.sleep(0.01)


def create(client, headers=None, **body):
    answer = client.post("/v1/videos", json={"prompt": PROMPT, **body}, headers=headers or {})
    assert answer.status_code == 200, answer.text
    return answer.json()


# --------------------------------------------------------------------------- #
# The contract
# --------------------------------------------------------------------------- #

def test_a_video_is_queued_at_once_and_completes_in_the_background(app_client, comfy):
    queued = create(app_client, model="sora-2", seconds="4", size="1280x720")
    assert set(queued) == OBJECT_FIELDS and queued["object"] == "video" and queued["status"] == "queued"
    assert queued["id"].startswith("video_") and len(queued["id"]) == 38 and queued["progress"] == 0
    assert queued["expires_at"] is None and queued["completed_at"] is None and queued["error"] is None
    assert queued["model"] == "Wan2.2-TI2V-5B-Q8_0" and queued["quality"] == "standard"
    assert queued["size"] == "832x480" and queued["seconds"] == "4" and queued["remixed_from_video_id"] is None
    done = wait_done(app_client, queued["id"])
    assert done["status"] == "completed" and done["progress"] == 100 and done["error"] is None
    assert isinstance(done["completed_at"], int) and done["completed_at"] >= done["created_at"]
    run = comfy.runs[-1]
    assert run["conversation"] == "v1-videos" and run["start_image"] is None and "11" not in run["workflow"]
    latent = next(node["inputs"] for node in run["workflow"].values()
                  if node["class_type"] == "Wan22ImageToVideoLatent")
    assert (latent["width"], latent["height"], latent["length"]) == (832, 480, 97)      # 4 s at 24 fps
    prompts = [node["inputs"]["text"] for node in run["workflow"].values() if node["class_type"] == "CLIPTextEncode"]
    assert PROMPT in prompts


def test_seconds_and_size_map_onto_the_local_model():
    from engine.api.compat.video_jobs import progress_of, seconds_of, size_of

    assert seconds_of(None, VIDEO_MODEL) == ("4", 97) and seconds_of("8", VIDEO_MODEL) == ("8", 193)
    assert seconds_of(4, VIDEO_MODEL) == ("4", 97)
    assert "at most 10 s" in seconds_of("12", VIDEO_MODEL)                    # one clip: 241 frames at 24 fps
    assert seconds_of("12", {**VIDEO_MODEL, "fps": 16}) == ("12", 193)
    for wrong in ("abc", "0", "4.5", True, [4], "-4", "61"):
        assert isinstance(seconds_of(wrong, VIDEO_MODEL), str), wrong
    assert size_of(None, VIDEO_MODEL) == (832, 480)
    assert size_of("1280x720", VIDEO_MODEL) == (832, 480) and size_of("720x1280", VIDEO_MODEL) == (480, 832)
    assert size_of("1792x1024", VIDEO_MODEL) == (832, 480) and size_of("1024x1792", VIDEO_MODEL) == (480, 832)
    assert size_of("480x256", VIDEO_MODEL) == (480, 256)                       # smaller than the model's: as asked
    assert size_of("1024x1024", VIDEO_MODEL) == (640, 640)
    for wrong in ("huge", "4000x100", "0x480", 1280, "1280x"):
        assert size_of(wrong, VIDEO_MODEL) is None, wrong
    assert progress_of({"params": {"step": 10, "total": 20}}) == 47
    assert progress_of({"key": "Saving the video..."}) == 90 and progress_of({"text": "other"}) is None


def test_the_progress_follows_the_sampler_steps(app_client, comfy):
    comfy.hold = True
    video = create(app_client)
    wait_running(app_client, comfy)
    running = app_client.get(f"/v1/videos/{video['id']}").json()
    assert running["status"] == "in_progress" and 0 < running["progress"] < 100
    comfy.release.set()
    assert wait_done(app_client, video["id"])["progress"] == 100


def test_every_refusal_has_the_openai_error_body(app_client, comfy):
    post = lambda **body: app_client.post("/v1/videos", json=body)             # noqa: E731
    openai_error(post(), 400, "prompt")
    openai_error(post(prompt="   "), 400, "prompt")
    openai_error(post(prompt="x" * 32_001), 400, "prompt")
    openai_error(post(prompt="x", model=4), 400, "model")
    openai_error(post(prompt="x", seconds="abc"), 400, "seconds", "unsupported_value")
    assert "at most 10 s" in openai_error(post(prompt="x", seconds="12"), 400, "seconds")["message"]
    openai_error(post(prompt="x", size="huge"), 400, "size")
    openai_error(post(prompt="x", size="4000x100"), 400, "size")
    openai_error(post(prompt="x", input_reference="https://example.com/a.png"), 400, "input_reference")
    openai_error(post(prompt="x", input_reference={"file_id": "file_1"}), 400, "input_reference")
    openai_error(post(prompt="x", input_reference="data:image/png;base64,***"), 400, "input_reference")
    not_image = "data:image/png;base64," + base64.b64encode(b"plain text").decode()
    openai_error(post(prompt="x", input_reference=not_image), 400, "input_reference")
    openai_error(app_client.post("/v1/videos", content=b"[1]", headers={"content-type": "application/json"}), 400)
    openai_error(app_client.post("/v1/videos", content=b"x", headers={"content-type": "text/plain"}), 415)
    for query, param in (("order=up", "order"), ("limit=0", "limit"), ("limit=101", "limit"), ("limit=x", "limit"),
                         ("after=video_" + "0" * 32, "after")):
        openai_error(app_client.get(f"/v1/videos?{query}"), 400, param)
    openai_error(app_client.get("/v1/videos/video_" + "0" * 32), 404, "video_id", "video_not_found")
    openai_error(app_client.get("/v1/videos/video_not-hex"), 404, "video_id")
    openai_error(app_client.get("/v1/videos/not-an-id/content"), 404, "video_id")
    openai_error(app_client.post("/v1/videos/video_" + "0" * 32 + "/remix", json={"prompt": "y"}), 404, "video_id")
    assert comfy.runs == []


def test_without_the_media_feature_a_video_is_unavailable(app_client, comfy, monkeypatch):
    monkeypatch.setattr(app_client.app_ref.state.services, "comfy", None)
    body = openai_error(app_client.post("/v1/videos", json={"prompt": "x"}), 503)
    assert body["type"] == "server_error"
    assert app_client.get("/v1/videos").json()["data"] == []                    # the list still answers
    monkeypatch.setattr(app_client.app_ref.state.services, "comfy", object())
    monkeypatch.setattr(app_client.app_ref.state.services.settings.comfyui, "video_model", {})
    openai_error(app_client.post("/v1/videos", json={"prompt": "x"}), 503)


def test_a_failed_generation_reports_its_error(app_client, comfy):
    comfy.fail = RuntimeError("ComfyUI is not installed")
    failed = wait_done(app_client, create(app_client)["id"])
    assert failed["status"] == "failed" and failed["error"]["code"] == "generation_failed"
    assert "ComfyUI is not installed" in failed["error"]["message"] and set(failed["error"]) == {"code", "message"}
    openai_error(app_client.get(f"/v1/videos/{failed['id']}/content"), 404, "video_id", "video_not_ready")


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def test_the_content_variants_are_streamed_with_their_types(app_client, comfy):
    video = wait_done(app_client, create(app_client)["id"])
    answer = app_client.get(f"/v1/videos/{video['id']}/content")
    assert answer.status_code == 200 and answer.headers["content-type"] == "video/mp4"
    assert answer.content.startswith(b"MP4:")
    assert answer.headers["content-length"] == str(len(answer.content))
    thumbnail = app_client.get(f"/v1/videos/{video['id']}/content", params={"variant": "thumbnail"})
    assert thumbnail.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(thumbnail.content)).size == (64, 36)
    sheet = app_client.get(f"/v1/videos/{video['id']}/content", params={"variant": "spritesheet"})
    assert sheet.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(sheet.content)).size == (5 * 256, 2 * 144)     # 10 frames, 5 per row
    openai_error(app_client.get(f"/v1/videos/{video['id']}/content", params={"variant": "poster"}), 400, "variant")


def test_a_variant_that_could_not_be_made_is_404(app_client, comfy):
    comfy.picture = False                              # the source is no picture: no thumbnail, no spritesheet
    video = wait_done(app_client, create(app_client)["id"])
    assert app_client.get(f"/v1/videos/{video['id']}/content").status_code == 200
    for variant in ("thumbnail", "spritesheet"):
        openai_error(app_client.get(f"/v1/videos/{video['id']}/content", params={"variant": variant}), 404,
                     "variant", "variant_not_found")


def test_a_multipart_input_reference_becomes_the_start_image(app_client, comfy):
    picture = png_bytes()
    answer = app_client.post("/v1/videos", data={"prompt": "animate it", "seconds": "8", "size": "720x1280"},
                             files={"input_reference": ("ref.jpg", picture, "image/jpeg")})
    assert answer.status_code == 200, answer.text
    video = wait_done(app_client, answer.json()["id"])
    assert video["status"] == "completed" and video["size"] == "480x832" and video["seconds"] == "8"
    run = comfy.runs[-1]
    assert run["workflow"]["11"]["class_type"] == "LoadImage" and run["start_image"].suffix == ".png"
    assert Image.open(io.BytesIO(run["start_bytes"])).size == (40, 30)
    data_url = "data:image/png;base64," + base64.b64encode(picture).decode()
    wait_done(app_client, create(app_client, input_reference={"image_url": data_url})["id"])
    assert comfy.runs[-1]["start_image"] is not None
    bad = app_client.post("/v1/videos", data={"prompt": "x"}, files={"input_reference": ("a.png", b"zz", "image/png")})
    openai_error(bad, 400, "input_reference")
    from_page = app_client.post("/v1/videos", data={"prompt": "x"}, files={"input_reference": ("a.png", picture)},
                                headers={"origin": "https://evil.example"})
    assert from_page.status_code == 403                             # refused before the route (a web page)
    assert len(comfy.runs) == 2


def test_nothing_of_the_videos_api_loads_with_its_router():
    code = ("import sys, engine.api.compat.videos; "
            "print([m for m in ('engine.api.compat.video_jobs', 'engine.api.compat.video_store', "
            "'engine.api.compat.video_previews', 'engine.api.media_studio.jobs', 'engine.tools.media.generation') "
            "if m in sys.modules])")
    found = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                           cwd=Path(__file__).resolve().parents[4])
    assert found.returncode == 0, found.stderr
    assert found.stdout.strip() == "[]"
