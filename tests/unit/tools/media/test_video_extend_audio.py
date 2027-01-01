"""
Tests of the video extension (continue from the last frame) and of the soundtracks.

ComfyUI is never started: the workflows are checked as node graphs, and the generation is replaced by
small synthetic clips made with the ffmpeg lavfi sources. The ffmpeg operations run for real.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations.comfyui.workflows import build_music_workflow, build_video_workflow
from engine.tools.media import video_editing as ve
from engine.tools.media import video as vt

needs_ffmpeg = pytest.mark.skipif(not ve.ffmpeg_available(), reason="ffmpeg not installed")

VIDEO_CONFIG = {"unet_gguf": "wan.gguf", "clip": "umt5.safetensors", "vae": "wan_vae.safetensors",
                "width": 832, "height": 480, "length": 49, "fps": 24}
MUSIC_CONFIG = {"checkpoint": "ace_step.safetensors"}


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def make_video(path: Path, size="160x96", rate=24, duration=1.0, source="testsrc", audio=False) -> Path:
    opts = f"size={size}:rate={rate}:duration={duration}"
    args = ["-f", "lavfi", "-i", f"{source}:{opts}" if "=" in source else f"{source}={opts}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=330:duration={duration}", "-c:a", "aac", "-shortest"]
    ffmpeg(*args, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path))
    return path


def frame_count(path: Path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                          "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True, check=True)
    return int(out.stdout.strip())


def streams(path: Path) -> dict[str, str]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return {line.split(",")[0]: line.split(",")[1] for line in out.stdout.split()}


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Workflows and pure helpers
# ---------------------------------------------------------------------------

def test_continuation_workflow_uses_the_last_frame_and_the_source_aspect():
    width, height = ve.generation_size(1920, 1080, 832, 480)
    assert width % 32 == 0 and height % 32 == 0
    assert abs(width / height - 16 / 9) < 0.1 and abs(width * height - 832 * 480) < 832 * 480 * 0.1
    assert ve.generation_size(832, 480, 832, 480) == (832, 480)
    assert ve.generation_size(0, 0, 832, 480) == (832, 480)

    workflow = build_video_workflow(VIDEO_CONFIG, "the camera pulls back", start_image_name="last.png",
                                    width=width, height=height, length=33)
    assert workflow["11"] == {"class_type": "LoadImage", "inputs": {"image": "last.png"}}
    latent = workflow["7"]["inputs"]
    assert latent["start_image"] == ["11", 0] and (latent["width"], latent["height"]) == (width, height)
    assert latent["length"] == 33 and workflow["5"]["inputs"]["text"] == "the camera pulls back"


def test_soundtrack_music_workflow_and_tags():
    tags = vt.soundtrack_tags("ambience", "rainy night city.")
    assert "ambient soundscape" in tags and "rainy night city" in tags and "no vocals" in tags
    assert "no vocals" in vt.soundtrack_tags("narration", "") and vt.DEFAULT_MOOD in vt.soundtrack_tags("music", "")
    assert vt.music_seconds(2.04) == 5 and vt.music_seconds(7.2) == 9 and vt.music_seconds(0.5) == vt.MIN_MUSIC_SECONDS
    assert vt.music_seconds(10_000) == vt.MAX_MUSIC_SECONDS
    workflow = build_music_workflow(MUSIC_CONFIG, tags, "[instrumental]", vt.music_seconds(6.2))
    assert workflow["5"]["inputs"]["seconds"] == 8.0 and workflow["3"]["inputs"]["lyrics"] == "[instrumental]"


def test_extension_prompts_and_audio_modes():
    assert vt.extension_prompts({"prompts": ["a", " ", "b"]}) == ["a", "b"]
    assert vt.extension_prompts({"prompt": "walk on", "times": 3}) == ["walk on"] * 3
    assert len(vt.extension_prompts({"prompts": [str(i) for i in range(9)]})) == vt.MAX_EXTENSIONS
    assert vt.extension_prompts({"prompts": "single"}) == ["single"]
    assert vt.extension_prompts({}) == []
    assert vt.normalize_audio_mode("SFX") == "ambience" and vt.normalize_audio_mode(None) == "none"


def test_output_names_keep_the_history(tmp_path):
    clip = tmp_path / "video_00001_.mp4"
    assert ve.extension_name(clip).name == "video_00001__ext1.mp4"
    assert ve.extension_name(tmp_path / "video_00001__ext1.mp4").name == "video_00001__ext2.mp4"
    (tmp_path / "video_00001__ext2.mp4").touch()
    assert ve.extension_name(tmp_path / "video_00001__ext1.mp4").name == "video_00001__ext3.mp4"
    assert ve.audio_version_name(clip).name == "video_00001__audio.mp4"
    (tmp_path / "video_00001__audio.mp4").touch()
    assert ve.audio_version_name(clip).name == "video_00001__audio2.mp4"
    clip.touch()
    assert ve.silent_source(tmp_path / "video_00001__audio.mp4") == clip
    assert ve.silent_source(tmp_path / "other_audio.mp4") == tmp_path / "other_audio.mp4"


def test_soundtrack_command_ducks_the_music_under_the_voice(tmp_path):
    command = ve.build_soundtrack_command(tmp_path / "v.mp4", tmp_path / "o.mp4", 6.0, music=tmp_path / "m.mp3",
                                          narration=tmp_path / "n.wav")
    graph = command[command.index("-filter_complex") + 1]
    assert "sidechaincompress" in graph and "[music][voice_key]" in graph and "amix=inputs=2" in graph
    assert "afade=t=out:st=4.500:d=1.5" in graph and "atrim=0:6.000" in graph
    assert command[-3:-1] == ["-t", "6.000"] and "aac" in command and command[command.index("-c:v") + 1] == "copy"
    only_music = ve.build_soundtrack_command(tmp_path / "v.mp4", tmp_path / "o.mp4", 2.0, music=tmp_path / "m.mp3", copy_video=False)
    assert "sidechaincompress" not in only_music[only_music.index("-filter_complex") + 1] and "libx264" in only_music
    with pytest.raises(ValueError):
        ve.build_soundtrack_command(tmp_path / "v.mp4", tmp_path / "o.mp4", 2.0)


# ---------------------------------------------------------------------------
# ffmpeg operations on synthetic files
# ---------------------------------------------------------------------------

@needs_ffmpeg
def test_last_frame_is_really_the_last_one(tmp_path):
    red = make_video(tmp_path / "red.mp4", source="color=c=red", duration=1)
    blue = make_video(tmp_path / "blue.mp4", source="color=c=blue", duration=0.25)
    both = tmp_path / "both.mp4"
    ffmpeg("-i", str(red), "-i", str(blue), "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]",
           "-pix_fmt", "yuv420p", str(both))
    frame = run(ve.extract_last_frame(both, tmp_path / "frames" / "last.png"))
    from PIL import Image

    with Image.open(frame) as image:
        r, g, b = image.convert("RGB").getpixel((10, 10))
    assert b > 150 and r < 80


@needs_ffmpeg
def test_concat_drops_the_duplicated_frame_and_normalizes_size_and_fps(tmp_path):
    base = make_video(tmp_path / "base.mp4", size="160x96", rate=24, duration=1)          # 24 frames
    clip = make_video(tmp_path / "clip.mp4", size="192x96", rate=24, duration=0.5, source="testsrc2")   # 12 frames
    output = run(ve.concat_continuation(base, clip, tmp_path / "joined.mp4"))
    info = run(ve.probe_media(output))
    assert (info.width, info.height, info.fps) == (160, 96, 24.0) and info.browser_friendly
    assert frame_count(output) == 24 + 12 - 1
    assert not info.has_audio

    # Different fps: the clip is resampled to the fps of the base
    slow = make_video(tmp_path / "slow.mp4", rate=12, duration=1, source="testsrc2")
    info = run(ve.probe_media(run(ve.concat_continuation(base, slow, tmp_path / "joined2.mp4"))))
    assert info.fps == 24.0 and 1.85 < info.duration < 2.05


@needs_ffmpeg
def test_concat_keeps_the_audio_of_the_base_padded_with_silence(tmp_path):
    base = make_video(tmp_path / "base.mp4", duration=1, audio=True)
    clip = make_video(tmp_path / "clip.mp4", duration=1, source="testsrc2")
    output = run(ve.concat_continuation(base, clip, tmp_path / "joined.mp4"))
    info = run(ve.probe_media(output))
    assert info.has_audio and streams(output) == {"h264": "video", "aac": "audio"}
    assert abs(run(ve.audio_duration(output)) - info.duration) < 0.1


@needs_ffmpeg
def test_animated_webp_from_comfyui_becomes_mp4(tmp_path):
    webp = tmp_path / "video_00001_.webp"
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=160x96:rate=24:duration=0.5", "-c:v", "libwebp_anim", "-loop", "0", str(webp))
    mp4 = run(ve.ensure_mp4(webp, 24))
    assert mp4.suffix == ".mp4" and mp4.stat().st_size > 0
    info = run(ve.probe_media(mp4))
    assert (info.width, info.height, info.fps) == (160, 96, 24.0) and info.browser_friendly
    assert frame_count(mp4) == 12
    assert run(ve.ensure_mp4(mp4)) == mp4


@needs_ffmpeg
@pytest.mark.parametrize("sources", [("music",), ("narration",), ("music", "narration")])
def test_soundtrack_is_fitted_to_the_video(tmp_path, sources):
    video = make_video(tmp_path / "clip.mp4", duration=2)
    music = tmp_path / "music.mp3"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=5", str(music))           # longer than the video: cut
    voice = tmp_path / "voice.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=880:duration=0.8", "-ac", "1", "-ar", "22050", str(voice))   # shorter: padded
    output = run(ve.mux_soundtrack(video, tmp_path / "clip_audio.mp4", music=music if "music" in sources else None,
                                   narration=voice if "narration" in sources else None))
    info = run(ve.probe_media(output))
    assert streams(output) == {"h264": "video", "aac": "audio"}
    assert abs(run(ve.audio_duration(output)) - 2.0) < 0.1 and frame_count(output) == 48
    assert video.exists() and not run(ve.probe_media(video)).has_audio          # silent version untouched
    assert info.browser_friendly


# ---------------------------------------------------------------------------
# Tools with a fake ComfyUI
# ---------------------------------------------------------------------------

class FakeComfy:
    """Stands in for run_comfy_workflow: a small clip (as an animated WEBP, like ComfyUI) or an MP3."""

    def __init__(self):
        self.calls: list[dict] = []

    async def __call__(self, context, workflow, start_image=None, uploads=None):
        self.calls.append({"workflow": workflow, "start_image": start_image,
                           "start_exists": bool(start_image and Path(start_image).is_file())})
        outputs = context.workspace / "outputs"
        index = len(self.calls)
        if workflow.get("5", {}).get("class_type") == "EmptyAceStepLatentAudio":
            target = outputs / f"soundtrack_{index:05d}_.mp3"
            ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:duration={workflow['5']['inputs']['seconds']}", str(target))
            return [target]
        latent = workflow["7"]["inputs"]
        target = outputs / f"video_{index:05d}_.webp"
        ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={latent['width']}x{latent['height']}:rate=24:duration=0.5",
               "-c:v", "libwebp_anim", "-loop", "0", str(target))
        return [target]


def wav_bytes(seconds: float = 0.6) -> bytes:
    return subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", f"sine=frequency=500:duration={seconds}",
                           "-ac", "1", "-f", "wav", "-"], capture_output=True, check=True).stdout


def fake_context(tmp_path, music=True):
    from engine.tools.framework.base import ToolContext

    async def describe_path(path, question):
        return "calm seaside sunset, warm"

    settings = SimpleNamespace(
        paths=SimpleNamespace(workspace_dir=tmp_path / "workspace"),
        comfyui=SimpleNamespace(video_model={**VIDEO_CONFIG, "width": 160, "height": 96}, music_model=MUSIC_CONFIG if music else {}),
    )
    services = SimpleNamespace(settings=settings, tts=SimpleNamespace(synthesize=lambda text, voice=None: wav_bytes()),
                               vision=SimpleNamespace(describe_path=describe_path))
    statuses: list[str] = []

    async def emit(event):
        statuses.append(event.data.get("text"))

    context = ToolContext(conversation_id="c" * 32, model_name="", services=services, emit=emit)
    return context, statuses


@needs_ffmpeg
def test_extend_video_tool_chains_extensions_and_keeps_the_original(tmp_path, monkeypatch):
    comfy = FakeComfy()
    monkeypatch.setattr(vt, "run_comfy_workflow", comfy)
    context, statuses = fake_context(tmp_path)
    source = make_video(tmp_path / "mine.mp4", size="160x96", duration=1)
    before = source.read_bytes()
    result = run(vt.ExtendVideoTool().run({"path": str(source), "prompts": ["the dog runs", "the dog jumps"]}, context))
    assert result.ok, result.output
    assert [f.name for f in result.files] == ["mine_ext1.mp4", "mine_ext2.mp4"]
    assert source.read_bytes() == before
    assert len(comfy.calls) == 2 and all(call["start_exists"] for call in comfy.calls)
    assert comfy.calls[0]["workflow"]["5"]["inputs"]["text"] == "the dog runs"
    assert comfy.calls[0]["workflow"]["7"]["inputs"]["start_image"] == ["11", 0]
    assert frame_count(result.files[0]) == 24 + 12 - 1 and frame_count(result.files[1]) == 24 + 2 * 11
    assert any("Extension 2 of 2" in s for s in statuses)
    assert not list((context.workspace / "scripts").glob("last_frame_*.png"))           # temporary frames removed


@needs_ffmpeg
def test_a_failure_after_the_first_extension_keeps_and_names_the_finished_ones(tmp_path, monkeypatch):
    from engine.integrations.comfyui.comfyui_client import ComfyUIError

    comfy, failure = FakeComfy(), ComfyUIError("ComfyUI stopped answering")

    async def failing(*args, **kwargs):
        if len(comfy.calls) == 2:
            raise failure
        return await comfy(*args, **kwargs)

    monkeypatch.setattr(vt, "run_comfy_workflow", failing)
    context, _ = fake_context(tmp_path)
    source = make_video(tmp_path / "mine.mp4", duration=1)
    asked = {"path": str(source), "prompts": ["runs", "jumps", "sits", "sleeps"], "length_frames": 33, "audio": "music"}
    result = run(vt.ExtendVideoTool().run(asked, context))
    assert result.ok and result.structured["partial"] == ["extension 3"], result.output
    assert result.output.startswith("PARTIAL: extension 3 failed (ComfyUI stopped answering)")
    assert [f.name for f in result.files] == ["mine_ext1.mp4", "mine_ext2.mp4"] and all(f.is_file() for f in result.files)
    assert all(str(f) in result.output for f in result.files) and "2 of 4" in result.output
    # the next step: from the last finished file, only the prompts left, the same length, the soundtrack at the end
    following = result.output[result.output.index("Next step"):]
    assert str(result.files[1]) in following and '["sits", "sleeps"]' in following and "jumps" not in following
    assert "length_frames=33" in following and "audio=music" in following

    # nothing finished: the error as before
    with pytest.raises(ComfyUIError):
        run(vt.ExtendVideoTool().run({"path": str(source), "prompts": ["runs"]}, context))
    failure = ve.VideoEditingError("no videos")
    refused = run(vt.ExtendVideoTool().run({"path": str(source), "prompts": ["runs"]}, context))
    assert not refused.ok and "no videos" in refused.output and not refused.files


@needs_ffmpeg
def test_extend_video_with_narration_over_music(tmp_path, monkeypatch):
    comfy = FakeComfy()
    monkeypatch.setattr(vt, "run_comfy_workflow", comfy)
    context, _ = fake_context(tmp_path)
    source = make_video(tmp_path / "mine.mp4", duration=1)
    result = run(vt.ExtendVideoTool().run({"path": str(source), "prompt": "waves", "times": 1, "audio": "narration",
                                           "narration_text": "Hello"}, context))
    assert result.ok, result.output
    assert [f.name for f in result.files] == ["mine_ext1.mp4", "mine_ext1_audio.mp4"]
    assert streams(result.files[1]) == {"h264": "video", "aac": "audio"}
    music_call = comfy.calls[-1]["workflow"]
    assert "waves" in music_call["3"]["inputs"]["tags"] and "background music" in music_call["3"]["inputs"]["tags"]
    assert "silent version kept" in result.output

    # Extending the "_audio" version continues from its silent twin
    again = run(vt.ExtendVideoTool().run({"path": str(result.files[1]), "prompts": ["more waves"]}, context))
    assert again.ok and again.files[0].name == "mine_ext2.mp4" and not run(ve.probe_media(again.files[0])).has_audio


@needs_ffmpeg
def test_add_audio_tool(tmp_path, monkeypatch):
    comfy = FakeComfy()
    monkeypatch.setattr(vt, "run_comfy_workflow", comfy)
    context, _ = fake_context(tmp_path)
    video = make_video(tmp_path / "clip.mp4", duration=1.5)
    result = run(vt.AddAudioToVideoTool().run({"path": str(video), "audio": "ambience"}, context))
    assert result.ok, result.output and result.files[0].name == "clip_audio.mp4"
    tags = comfy.calls[0]["workflow"]["3"]["inputs"]["tags"]
    assert "ambient soundscape" in tags and "seaside" in tags                  # mood from the (fake) vision model
    assert abs(run(ve.audio_duration(result.files[0])) - 1.5) < 0.1

    assert not run(vt.AddAudioToVideoTool().run({"path": str(video), "audio": "narration"}, context)).ok
    assert not run(vt.AddAudioToVideoTool().run({"path": str(tmp_path / "missing.mp4"), "audio": "music"}, context)).ok

    # Without a music model: narration alone works, music is refused
    context, _ = fake_context(tmp_path, music=False)
    narrated = run(vt.AddAudioToVideoTool().run({"path": str(video), "audio": "narration", "narration_text": "Hi"}, context))
    assert narrated.ok and "narration only" in narrated.output
    assert not run(vt.AddAudioToVideoTool().run({"path": str(video), "audio": "music"}, context)).ok


@needs_ffmpeg
def test_generate_video_with_music(tmp_path, monkeypatch):
    from engine.tools.media import generation as media_tools

    comfy = FakeComfy()
    monkeypatch.setattr(vt, "run_comfy_workflow", comfy)
    monkeypatch.setattr(media_tools, "run_comfy_workflow", comfy)
    context, _ = fake_context(tmp_path)
    result = run(media_tools.GenerateVideoTool().run({"prompt": "a lighthouse at dusk", "audio": "music"}, context))
    assert result.ok, result.output
    silent, with_audio = result.files
    assert silent.suffix == ".mp4" and with_audio.name == f"{silent.stem}_audio.mp4"
    assert streams(with_audio) == {"h264": "video", "aac": "audio"}
    assert "lighthouse" in comfy.calls[-1]["workflow"]["3"]["inputs"]["tags"]


def test_new_tools_are_registered():
    from engine.tools.framework.registry import ToolRegistry

    registry = ToolRegistry()
    assert registry.get("extend_video") and registry.get("add_audio_to_video")
    assert "audio" in registry.get("generate_video").input_schema["properties"]


# ---------------------------------------------------------------------------
# API (background jobs started from the buttons of the interface)
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def wait_for_job(client, job_id, headers=None):
    for _ in range(200):
        job = client.get(f"/api/videos/jobs/{job_id}", headers=headers or {}).json()
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


@needs_ffmpeg
def test_video_api_jobs(client, tmp_path, monkeypatch):
    from engine.api.routes.files import videos as routes_videos

    calls = {}

    async def fake_chain(context, source, prompts, length=None, on_step=None, first_index=1, total=None):
        calls["prompts"] = prompts
        await context.status("working")
        target = context.workspace / "outputs" / f"{source.stem}_ext1.mp4"
        shutil.copy(source, target)
        return [target]

    async def fake_english(services, text):
        return f"EN {text}"

    async def fake_soundtrack(context, video, mode, narration_text="", mood="", voice=None, keep_original_audio=False):
        calls["audio"] = (mode, narration_text, keep_original_audio)
        target = context.workspace / "outputs" / f"{video.stem}_audio.mp4"
        shutil.copy(video, target)
        return target, []

    monkeypatch.setattr(routes_videos, "extend_video_chain", fake_chain)
    monkeypatch.setattr(routes_videos, "english_prompt", fake_english)
    monkeypatch.setattr(routes_videos, "add_soundtrack", fake_soundtrack)

    chat = client.post("/api/conversations", json={}).json()
    video = make_video(tmp_path / "upload.mp4", duration=0.5)
    upload = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                         files={"file": ("clip.mp4", video.read_bytes(), "video/mp4")}).json()
    text = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                       files={"file": ("note.txt", b"hi", "text/plain")}).json()

    assert client.post("/api/videos/extend", json={"file_id": upload["id"], "prompts": []}).status_code == 400
    assert client.post("/api/videos/extend", json={"file_id": upload["id"], "prompts": ["x"] * 9}).status_code == 400
    assert client.post("/api/videos/extend", json={"file_id": upload["id"], "prompts": ["x"], "audio": "loud"}).status_code == 400
    assert client.post("/api/videos/extend", json={"file_id": text["id"], "prompts": ["x"]}).status_code == 404
    assert client.post("/api/videos/audio", json={"file_id": upload["id"], "audio": "narration"}).status_code == 400

    job = client.post("/api/videos/extend", json={"file_id": upload["id"], "prompts": ["il cane corre"]}).json()
    assert job["state"] == "running" and "_user_id" not in job
    done = wait_for_job(client, job["id"])
    assert done["state"] == "done", done
    assert calls["prompts"] == ["EN il cane corre"]
    messages = client.get(f"/api/conversations/{chat['id']}").json()["messages"]
    assert messages[-2]["role"] == "user" and messages[-2]["attachments"][0]["id"] == upload["id"]
    assert [a["name"] for a in messages[-1]["attachments"]] == ["clip_ext1.mp4"]
    assert messages[-1]["attachments"][0]["kind"] == "video"

    job = client.post("/api/videos/audio", json={"file_id": upload["id"], "audio": "narration", "narration_text": "Ciao"}).json()
    assert wait_for_job(client, job["id"])["state"] == "done" and calls["audio"] == ("narration", "Ciao", False)

    # Another user sees neither the video nor the job
    other = client.post("/api/auth/register", json={"username": "luca", "password": "segreta123-test-passphrase"}).json()["token"]
    headers = {"Authorization": f"Bearer {other}"}
    assert client.get(f"/api/videos/jobs/{job['id']}", headers=headers).status_code == 404
    assert client.post("/api/videos/extend", json={"file_id": upload["id"], "prompts": ["x"]}, headers=headers).status_code == 404
