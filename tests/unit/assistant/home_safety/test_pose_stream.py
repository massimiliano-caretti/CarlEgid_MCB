"""
HS2's live path (engine/assistant/home_safety/pose_watch.py, pose_streams.py, engine/sandbox/helpers/pose_stream.py):
  - the shared helper's stream mode, with a FAKE MediaPipe (no model on this computer): one JSON line a frame, the
    "missing" answer without the package; fitness_pose.py still imports it;
  - the two programs' arguments (letterboxed RGB frames, the helper with the CPU profile, offline when bwrap can);
  - end to end: a fake ffmpeg writing raw frames through the OS pipe into the real helper, the frames read as a
    fall -> a suspicion logged, the voice check called; a missing package ends the stream with its need;
  - off / disarmed: no stream starts for a camera_watch or the webcam.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.home_safety import monitor, pose_profile, pose_streams, pose_watch
from engine.core.settings.home_safety import HomeSafetySettings

from tests.unit.assistant.home_safety import skeletons as sk

pytest.importorskip("numpy")
PYTHON = sys.executable
HELPERS = Path(pose_watch.HELPER).parent

FAKE_MEDIAPIPE = textwrap.dedent('''
    import json, os
    SEQ = json.load(open(os.environ["FAKE_POSE_SEQ"]))

    class _Point:
        def __init__(self, x, y, v):
            self.x, self.y, self.z, self.visibility = x, y, 0.0, v

    class _Pose:
        def __init__(self, **options):
            self.index = 0

        def process(self, rgb):
            frame = SEQ[min(self.index, len(SEQ) - 1)]
            self.index += 1
            points = [_Point(0.0, 0.0, 0.0) for _ in range(33)]
            for key, value in frame.items():
                points[int(key)] = _Point(value[0], value[1], value[3])
            found = type("Found", (), {"landmark": points})() if frame else None
            return type("Result", (), {"pose_landmarks": found})()

    class solutions:
        class pose:
            Pose = _Pose
''')


@pytest.fixture
def fake_mediapipe(tmp_path, monkeypatch):
    package = tmp_path / "site" / "mediapipe"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(FAKE_MEDIAPIPE)
    frames = [points for _, points in sk.fall(5.0, lie_s=2.0)]
    sequence = tmp_path / "seq.json"
    sequence.write_text(json.dumps([{str(k): v for k, v in f.items()} for f in frames]))
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "site"))
    monkeypatch.setenv("FAKE_POSE_SEQ", str(sequence))
    return len(frames)


def lines_of(output: str, marker: str) -> list[dict]:
    return [json.loads(line[len(marker):]) for line in output.splitlines() if line.startswith(marker)]


# ---------------------------------------------------------------------------
# The shared helper
# ---------------------------------------------------------------------------

def test_the_helper_streams_one_line_a_frame_with_a_fake_mediapipe(fake_mediapipe):
    width, height = 8, 6
    frames = b"\0" * (width * height * 3) * 4
    done = subprocess.run([PYTHON, str(pose_watch.HELPER), "--raw", str(width), str(height), "5", "0"], input=frames,
                          capture_output=True, timeout=60)
    out = done.stdout.decode()
    assert lines_of(out, pose_watch.RESULT) == [{"ready": True, "api": "solutions", "size": [8, 6], "fps": 5.0}]
    rows = lines_of(out, pose_watch.FRAME)
    assert [row["i"] for row in rows] == [0, 1, 2, 3] and [row["t"] for row in rows] == [0, 200, 400, 600]
    assert set(rows[0]["p"]) == {str(i) for i in (0, 11, 12, 13, 14, 15, 16, 23, 24, 25, 26, 27, 28)}


def test_the_helper_says_what_is_missing(tmp_path):
    done = subprocess.run([PYTHON, "-I", str(pose_watch.HELPER), "--raw", "4", "4", "5"], input=b"", cwd=tmp_path,
                          capture_output=True, timeout=60)
    answer = lines_of(done.stdout.decode(), pose_watch.RESULT)
    assert answer and answer[0].get("missing") in ("mediapipe", "numpy")
    usage = subprocess.run([PYTHON, "-I", str(pose_watch.HELPER)], capture_output=True, timeout=60)
    assert "usage" in lines_of(usage.stdout.decode(), pose_watch.RESULT)[0]["error"]


def test_fitness_pose_imports_the_shared_helper():
    code = f"import sys; sys.argv=['x']; sys.path.insert(0, {str(HELPERS)!r}); import fitness_pose; " \
           "print(fitness_pose.open_detector.__module__, fitness_pose.USED[0])"
    done = subprocess.run([PYTHON, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == ["pose_stream", "0"]


# ---------------------------------------------------------------------------
# The two programs' arguments, the parsing
# ---------------------------------------------------------------------------

def test_the_arguments_of_ffmpeg_and_of_the_helper():
    profile = pose_profile.PoseProfile(5.0, 320, 240, 0)
    args = pose_watch.ffmpeg_args("ffmpeg", ["-i", "rtsp://cam/stream"], profile)
    assert args[-1] == "pipe:1" and "rgb24" in args and "-an" in args
    assert "scale=320:240:force_original_aspect_ratio=decrease,pad=320:240" in args[args.index("-vf") + 1]
    command = pose_watch.helper_command(Path("/py"), profile, "", ["bwrap", "--unshare-net", "--"])
    assert command[:3] == ["bwrap", "--unshare-net", "--"] and command[3:6] == ["/py", "-I", str(pose_watch.HELPER)]
    assert command[-5:] == ["--raw", "320", "240", "5", "0"]
    assert pose_watch.helper_command(Path("/py"), profile, "/m.task", None)[-1] == "/m.task"
    assert pose_watch.parse('CARLEGID_POSE_FRAME {"i": 1, "t": 200, "p": {}}') == ("frame", {"i": 1, "t": 200, "p": {}})
    assert pose_watch.parse("CARLEGID_POSE_FRAME not json") is None and pose_watch.parse("noise") is None


def test_the_model_path_falls_back_to_the_fitness_one():
    settings = SimpleNamespace(home_safety=HomeSafetySettings(), fitness=SimpleNamespace(pose_model_path="~/p.task"))
    assert pose_watch.model_of(settings).endswith("p.task")
    settings.home_safety.pose_model_path = "/own.task"
    assert pose_watch.model_of(settings) == "/own.task"


# ---------------------------------------------------------------------------
# End to end through the OS pipe
# ---------------------------------------------------------------------------

def services_for(tmp_path, **section):
    hs = HomeSafetySettings(**{"enabled": True, "sense_pose": True, "pose_fps": 5.0, **section})
    settings = SimpleNamespace(home_safety=hs, personality=SimpleNamespace(), paths=SimpleNamespace(data_dir=tmp_path),
                               agent=SimpleNamespace(python_executable=PYTHON), fitness=None)
    return SimpleNamespace(settings=settings)


def fake_ffmpeg(tmp_path, count: int, profile: pose_profile.PoseProfile) -> str:
    script = tmp_path / "fake_ffmpeg.py"
    size = profile.width * profile.height * 3
    script.write_text(f"#!{PYTHON}\nimport sys\nfor _ in range({count}):\n    sys.stdout.buffer.write(b'\\0' * {size})\n")
    script.chmod(0o755)
    return str(script)


def test_a_fall_through_the_real_pipe_is_logged_and_starts_the_voice_check(tmp_path, monkeypatch, fake_mediapipe):
    monitor.forget()
    services = services_for(tmp_path / "data")
    mon = monitor.monitor_for(services.settings.paths.data_dir)
    mon.arm(services.settings, True, "owner")
    checks = []

    async def on_fall(stream, row):
        checks.append(row["decision"])

    async def inputs(_attempt):
        return ["-i", "fake"]

    async def scenario():
        stream = pose_watch.PoseStream("camera:hall", "hall", inputs, services, on_fall)
        stream.profile = pose_profile.PoseProfile(5.0, 16, 12, 0)
        stream.session.aspect = 1.0
        monkeypatch.setattr("engine.domains.everyday.cameras.tool_helpers._ffmpeg",
                            lambda: fake_ffmpeg(tmp_path, fake_mediapipe, stream.profile))
        monkeypatch.setattr(pose_watch, "helper_command",
                            lambda python, profile, model, offline: [PYTHON, str(pose_watch.HELPER), "--raw",
                                                                    "16", "12", "5", "0"])
        await asyncio.wait_for(stream._once(0), 60)
        await asyncio.sleep(0)
        return stream

    stream = asyncio.run(scenario())
    assert stream.state == "running" and stream.api == "solutions" and stream.session.frames == fake_mediapipe
    rows = mon.events(services.settings)
    falls = [row for row in rows if (row.get("signal") or {}).get("kind") == "fall"]
    assert len(falls) == 1 and falls[0]["decision"] == "suspicion" and checks == ["suspicion"]
    assert set(falls[0]["signal"]) >= {"source", "kind", "score", "camera", "drop", "speed", "floor"}
    monitor.forget()


def test_a_missing_package_ends_the_stream_with_its_need(tmp_path):
    monitor.forget()
    services = services_for(tmp_path)
    monitor.monitor_for(tmp_path).arm(services.settings, True, "owner")

    async def inputs(_attempt):
        return []

    stream = pose_watch.PoseStream("webcam", "webcam", inputs, services)
    with pytest.raises(pose_watch.PoseUnavailable):
        asyncio.run(stream.handle("result", {"missing": "mediapipe"}))

    async def failing(self, attempt):
        raise pose_watch.PoseUnavailable("pose:mediapipe")

    pose_watch.PoseStream._once, saved = failing, pose_watch.PoseStream._once
    try:
        asyncio.run(stream.run())
    finally:
        pose_watch.PoseStream._once = saved
    assert stream.state == "needs" and stream.last_error == "pose:mediapipe"
    monitor.forget()


# ---------------------------------------------------------------------------
# Off / disarmed: nothing starts
# ---------------------------------------------------------------------------

def test_no_stream_starts_off_or_disarmed(tmp_path):
    monitor.forget()
    watch = SimpleNamespace(until=datetime.now().astimezone() + timedelta(hours=1), task=None)
    camera = SimpleNamespace(id="c1", name="hall")
    off = services_for(tmp_path, enabled=False)
    disarmed = services_for(tmp_path)
    no_pose = services_for(tmp_path / "b", sense_pose=False)
    monitor.monitor_for(tmp_path / "b").arm(no_pose.settings, True, "owner")

    async def scenario():
        return [pose_streams.attach_watch(watch, s, [camera]) for s in (off, disarmed, no_pose)] + \
               [pose_streams.sync_webcam(s) for s in (off, disarmed, no_pose)]

    assert asyncio.run(scenario()) == [[], [], [], False, False, False]
    assert pose_watch.STREAMS == {}
    monitor.forget()


def test_the_camera_watch_tool_adds_nothing_while_home_safety_is_off():
    from engine.domains.everyday.cameras.tools.camera_watch import _skeleton_streams

    services = SimpleNamespace(settings=SimpleNamespace(home_safety=HomeSafetySettings()))
    assert _skeleton_streams(None, services, []) == {}
    assert _skeleton_streams(None, SimpleNamespace(settings=SimpleNamespace()), []) == {}


@pytest.mark.skipif(os.name == "nt", reason="the fake programs are POSIX scripts")
def test_a_webcam_stream_holds_the_camera_lease_and_stops_on_disarm(tmp_path, monkeypatch):
    from engine.domains.everyday.cameras import lease
    from engine.tools.home_safety.common import follow_streams

    monitor.forget()
    lease.reset()
    services = services_for(tmp_path, pose_webcam=True)
    monitor.monitor_for(tmp_path).arm(services.settings, True, "owner")
    started = asyncio.Event()

    async def once(self, attempt):
        started.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(pose_watch.PoseStream, "_once", once)

    async def scenario():
        follow_streams(services, True)
        await asyncio.wait_for(started.wait(), 5)
        held = lease.in_use("camera")
        task = pose_watch.STREAMS[pose_watch.WEBCAM].task
        follow_streams(services, False)
        await asyncio.gather(task, return_exceptions=True)
        return held, lease.in_use("camera"), pose_watch.STREAMS[pose_watch.WEBCAM].state

    assert asyncio.run(scenario()) == (True, False, "stopped")
    pose_watch.STREAMS.clear()
    monitor.forget()
