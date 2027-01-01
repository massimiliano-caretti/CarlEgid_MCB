"""
Live sessions with an HLS output (engine/domains/everyday/cameras/hls.py, ffmpeg.hls_args) and their owner-only
routes (engine/api/routes/devices/security_cameras.py), with a FAKE ffmpeg: a small Python program that writes a
rolling playlist and segments where the real one would and records its argument list. No camera, no network.

  - the ffmpeg command: copy or H.264, no audio, ffmpeg's own -t, segments in the session's folder; a camera password
    never stays in the argument list (the PyAV feed takes the input);
  - a session: its folder made for it, files served only by their own names (never "../", never another file), ended
    by stop / its deadline / nobody watching / ffmpeg ending, and then ffmpeg killed, the source's stop called once
    and the folder removed; at most MAX_SESSIONS at once, even when started together; folders an unclean stop left
    behind are swept;
  - the routes: network users refused; start, playlist, segment, MJPEG fallback and stop through the real engine;
    Blink: nothing contacted without the stored OK or the dialog's online_ok, a live view relayed and closed with
    the session.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

FAKE_FFMPEG = '''#!{python}
import json, os, sys, time
args = sys.argv[1:]
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "argv.jsonl"), "a") as log:
    log.write(json.dumps(args) + "\\n")
if os.environ.get("FAKE_FFMPEG_FAIL"):
    sys.exit(1)
if "-f" in args and args[args.index("-f") + 1] == "mpjpeg":
    for _ in range(3):
        sys.stdout.buffer.write(b"--ffmpeg\\r\\nContent-type: image/jpeg\\r\\n\\r\\nJPEG\\r\\n")
        sys.stdout.flush()
        time.sleep(0.05)
    sys.exit(0)
playlist, pattern = args[-1], args[args.index("-hls_segment_filename") + 1]
limit, segments = float(args[args.index("-t") + 1]), int(os.environ.get("FAKE_FFMPEG_SEGMENTS", "100000"))
start, n = time.time(), 0
while time.time() - start < limit and n < segments:
    with open(pattern % n, "wb") as segment:
        segment.write(b"G" * 188)
    names = "".join("#EXTINF:2.0,\\n" + os.path.basename(pattern % i) + "\\n" for i in range(max(0, n - 5), n + 1))
    with open(playlist + ".tmp", "w") as out:
        out.write("#EXTM3U\\n#EXT-X-TARGETDURATION:2\\n" + names)
    os.replace(playlist + ".tmp", playlist)
    n += 1
    time.sleep(0.1)
'''


@pytest.fixture()
def fake_ffmpeg(tmp_path, monkeypatch):
    folder = tmp_path / "fakebin"
    folder.mkdir()
    program = folder / "ffmpeg"
    program.write_text(FAKE_FFMPEG.format(python=sys.executable))
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    from engine.domains.everyday.cameras import hls

    monkeypatch.setattr(hls, "WATCH_S", 0.05)
    monkeypatch.setattr(hls, "SESSIONS", hls.LiveSessions())
    return SimpleNamespace(path=str(program), calls=lambda: [json.loads(line) for line in
                                                             (folder / "argv.jsonl").read_text().splitlines()])


def _args_of(program, url="rtsp://10.0.0.5/live"):
    from engine.domains.everyday.cameras import ffmpeg as ff
    return lambda folder, seconds: ff.hls_args(program, url, folder, seconds)


async def _wait(condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.02)


# --------------------------------------------------------------------------- #
# The ffmpeg command
# --------------------------------------------------------------------------- #

def test_hls_args_copy_or_encode_and_no_credential_on_the_command_line(tmp_path):
    from engine.domains.everyday.cameras import ffmpeg as ff
    from engine.domains.everyday.cameras.feed import prepare

    copy = ff.hls_args("ffmpeg", "rtsp://10.0.0.5/live", tmp_path, 600)
    assert copy[-1] == str(tmp_path / "index.m3u8") and copy[copy.index("-hls_segment_filename") + 1] == \
        str(tmp_path / "seg_%05d.ts")
    assert ["-c:v", "copy"] == copy[copy.index("-c:v"):copy.index("-c:v") + 2] and "-an" in copy
    assert copy[copy.index("-t") + 1] == "600" and "delete_segments+omit_endlist+temp_file" in copy
    assert copy[copy.index("-rtsp_transport") + 1] == "tcp"
    encoded = ff.hls_args("ffmpeg", "tcp://127.0.0.1:40123", tmp_path, 120, transcode=True)
    assert "libx264" in encoded and "-rtsp_transport" not in encoded
    secret = ff.hls_args("ffmpeg", "rtsp://admin:Zq9pw@10.0.0.5/live", tmp_path, 60)
    args, feed = prepare(secret)
    assert feed is not None and not any("Zq9pw" in a for a in args) and ["-f", "nut", "-i", "pipe:0"] == \
        args[args.index("-i") - 2:args.index("-i") + 2]
    assert "Zq9pw" not in repr(feed)


# --------------------------------------------------------------------------- #
# Sessions
# --------------------------------------------------------------------------- #

def test_session_serves_its_own_files_and_stop_cleans_everything(tmp_path, fake_ffmpeg):
    from engine.domains.everyday.cameras import hls

    sessions, stops = hls.LiveSessions(), []

    async def source_stop():
        stops.append("closed")

    async def scenario():
        session = await sessions.start(tmp_path / "live", "Porch", "rtsp", 30, _args_of(fake_ffmpeg.path),
                                       on_stop=(source_stop,))
        assert stat.S_IMODE(session.folder.stat().st_mode) == 0o700                # mkdtemp: this user only
        assert await sessions.wait_ready(session, 10)
        await _wait(lambda: (session.folder / "seg_00001.ts").exists())
        assert sessions.file(session.id, "index.m3u8").read_text().startswith("#EXTM3U")
        assert sessions.file(session.id, "seg_00000.ts").read_bytes() == b"G" * 188
        for bad in ("../index.m3u8", "argv.jsonl", "seg_1.ts", "index.m3u8.tmp", "/etc/passwd"):
            assert sessions.file(session.id, bad) is None
        assert sessions.file("not-a-session", "index.m3u8") is None
        assert session.public()["ready"] is True and 0 < session.public()["seconds_left"] <= 30
        pid, folder = session.process.pid, session.folder
        assert await sessions.stop(session.id) and not await sessions.stop(session.id)
        return pid, folder, session

    pid, folder, session = asyncio.run(scenario())
    assert session.ended == "stopped" and stops == ["closed"] and not folder.exists() and sessions.running() == []
    assert session.process.returncode is not None
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.parametrize("ending, reason", [("deadline", "time limit"), ("idle", "nobody watching"),
                                            ("ffmpeg", "the stream ended")])
def test_session_ends_by_itself(tmp_path, fake_ffmpeg, monkeypatch, ending, reason):
    from engine.domains.everyday.cameras import hls

    if ending == "ffmpeg":
        monkeypatch.setenv("FAKE_FFMPEG_SEGMENTS", "2")
    sessions, stops = hls.LiveSessions(), []

    async def source_stop():
        stops.append(1)

    async def scenario():
        seconds, idle = (0.6, 60) if ending == "deadline" else (60, 0.6) if ending == "idle" else (60, 60)
        session = await sessions.start(tmp_path, "Garden", "rtsp", seconds, _args_of(fake_ffmpeg.path),
                                       on_stop=(source_stop,), idle_s=idle)
        session.deadline = time.monotonic() + seconds                       # start() rounds up to 1 s
        await _wait(lambda: bool(session.ended))
        return session

    session = asyncio.run(scenario())
    assert session.ended == reason and stops == [1] and not session.folder.exists() and sessions.running() == []


def test_at_most_max_sessions_even_started_together(tmp_path, fake_ffmpeg):
    from engine.domains.everyday.cameras import hls

    sessions, stops = hls.LiveSessions(limit=2), []

    async def source_stop():
        stops.append(1)

    async def scenario():
        results = await asyncio.gather(*(sessions.start(tmp_path, f"cam{i}", "rtsp", 30, _args_of(fake_ffmpeg.path),
                                                        on_stop=(source_stop,)) for i in range(3)),
                                       return_exceptions=True)
        refused = [r for r in results if isinstance(r, hls.LiveSessionError)]
        assert len(refused) == 1 and "at most 2" in str(refused[0]) and stops == [1]   # the refused source closed
        assert not sessions.has_room()
        await sessions.stop_all()
        assert sessions.running() == [] and stops == [1, 1, 1]

    asyncio.run(scenario())


def test_ffmpeg_that_cannot_start_leaves_nothing(tmp_path):
    from engine.domains.everyday.cameras import hls

    sessions, stops = hls.LiveSessions(), []

    async def source_stop():
        stops.append(1)

    async def scenario():
        with pytest.raises(hls.LiveSessionError, match="ffmpeg did not start"):
            await sessions.start(tmp_path, "Porch", "rtsp", 30, _args_of(str(tmp_path / "no-ffmpeg")),
                                 on_stop=(source_stop,))

    asyncio.run(scenario())
    assert stops == [1] and sessions.running() == [] and list(tmp_path.glob("hls_*")) == []


def test_sweep_removes_only_folders_no_session_owns(tmp_path, fake_ffmpeg):
    from engine.domains.everyday.cameras import hls

    left = tmp_path / "hls_left_by_a_crash"
    left.mkdir()
    (left / "seg_00000.ts").write_bytes(b"G")
    other = tmp_path / "keep_me"
    other.mkdir()
    sessions = hls.LiveSessions()

    async def scenario():
        session = await sessions.start(tmp_path, "Porch", "rtsp", 30, _args_of(fake_ffmpeg.path))
        assert hls.sweep(tmp_path) == 1
        assert session.folder.exists() and not left.exists() and other.exists()
        await sessions.stop_all()

    asyncio.run(scenario())


# --------------------------------------------------------------------------- #
# Routes (owner only)
# --------------------------------------------------------------------------- #

def _app(fake_ffmpeg, monkeypatch):
    from engine.api.routes.devices import security_cameras as routes
    from engine.main import create_app

    monkeypatch.setattr(routes, "_ffmpeg", lambda: fake_ffmpeg.path)
    monkeypatch.setattr(routes, "START_WAIT_S", 10.0)
    return create_app()


def test_hls_routes_owner_only_and_a_whole_session(isolated_settings, fake_ffmpeg, monkeypatch):
    from engine.domains.everyday.cameras.store import CameraStore

    app = _app(fake_ffmpeg, monkeypatch)
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        CameraStore.for_services(app.state.services).add("Porch", rtsp_url="rtsp://10.0.0.7/s")
        network = TestClient(app, client=("192.168.1.50", 50000))
        for method, path in (("post", "/api/cameras/porch/hls"), ("get", "/api/cameras/blink"),
                             ("post", "/api/cameras/blink/live"), ("get", "/api/cameras/live-sessions/x/files/x"),
                             ("get", "/api/cameras/live-sessions/x/mjpeg"), ("delete", "/api/cameras/live-sessions/x")):
            assert getattr(network, method)(path).status_code in (401, 403), path
        assert local.post("/api/cameras/nope/hls").status_code == 404
        started = local.post("/api/cameras/porch/hls")
        assert started.status_code == 200, started.text
        session = started.json()
        assert session["camera"] == "Porch" and session["source"] == "rtsp" and session["ready"] is True
        assert session["seconds_left"] > 500                                          # cameras.live_max_minutes
        listed = local.get("/api/cameras").json()
        assert [s["id"] for s in listed["sessions"]] == [session["id"]]
        assert listed["blink"]["ready"] is False and listed["blink"]["live_max_seconds"] == 120
        playlist = local.get(session["playlist"])
        assert playlist.status_code == 200 and playlist.headers["content-type"] == "application/vnd.apple.mpegurl"
        segment = local.get(session["playlist"].replace("index.m3u8", "seg_00000.ts"))
        assert segment.status_code == 200 and segment.headers["content-type"] == "video/mp2t"
        assert local.get(session["playlist"].replace("index.m3u8", "argv.jsonl")).status_code == 404
        mjpeg = local.get(session["mjpeg"])
        assert mjpeg.status_code == 200 and b"Content-type: image/jpeg" in mjpeg.content
        assert fake_ffmpeg.calls()[-1][fake_ffmpeg.calls()[-1].index("-i") + 1].endswith("index.m3u8")
        assert local.delete(f"/api/cameras/live-sessions/{session['id']}").json() == {"stopped": True}
        assert local.delete(f"/api/cameras/live-sessions/{session['id']}").json() == {"stopped": False}
        assert local.get(session["playlist"]).status_code == 404
        assert local.get("/api/cameras").json()["sessions"] == []
        root = Path(isolated_settings.paths.data_dir) / "cameras" / "live"
        assert list(root.glob("hls_*")) == []


def test_a_camera_that_sends_nothing_is_reported(isolated_settings, fake_ffmpeg, monkeypatch):
    from engine.domains.everyday.cameras.store import CameraStore

    monkeypatch.setenv("FAKE_FFMPEG_FAIL", "1")
    app = _app(fake_ffmpeg, monkeypatch)
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        CameraStore.for_services(app.state.services).add("Porch", rtsp_url="rtsp://10.0.0.7/s")
        answer = local.post("/api/cameras/porch/hls")
        assert answer.status_code == 502 and "sent no video" in answer.json()["detail"]
        assert local.get("/api/cameras").json()["sessions"] == []


class _LiveCamera:
    arm, battery = True, "ok"

    def __init__(self):
        self.stream = None

    async def init_livestream(self):
        camera = self

        class Stream:
            started = stopped = False

            async def start(self, host="127.0.0.1", port=None):
                self.started = host

            url = "tcp://127.0.0.1:40123"

            async def feed(self):
                await asyncio.sleep(3600)

            def stop(self):
                self.stopped = True

        camera.stream = Stream()
        return camera.stream


def test_blink_routes_need_the_ok_and_close_the_live_view(isolated_settings, fake_ffmpeg, monkeypatch):
    from engine.domains.everyday.cameras import blink as blink_module
    from engine.domains.everyday.cameras.agent import BLINK
    from engine.domains.framework import dependencies, online

    made, porch = [], _LiveCamera()

    class Blink:
        def __init__(self, auth_data):
            made.append(auth_data)
            self.auth = SimpleNamespace(login_attributes={"token": "t0k"})
            self.sync = {"Home": SimpleNamespace(arm=True, online=True, local_storage=True)}
            self.cameras = {"Porch": porch}

        async def start(self):
            return True

    real = dependencies._engine_module
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name == "blinkpy" or real(name))
    dependencies.clear_cache()
    monkeypatch.setattr(blink_module, "default_factory", Blink)
    app = _app(fake_ffmpeg, monkeypatch)
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        assert local.get("/api/cameras/blink?online_ok=true").status_code == 409          # no login saved
        blink_module.secret_store(services.settings.paths.data_dir).save(json.dumps({"token": "old"}))
        assert local.get("/api/cameras").json()["blink"] == {"ready": True, "installed": True, "logged_in": True,
                                                             "allowed": False, "live_max_seconds": 120}
        assert local.get("/api/cameras/blink").status_code == 403
        assert local.post("/api/cameras/blink/live", json={"camera": "Porch"}).status_code == 403
        assert made == []                                                                 # nothing contacted
        cameras = local.get("/api/cameras/blink?online_ok=true")
        assert cameras.status_code == 200 and [c["name"] for c in cameras.json()["cameras"]] == ["Porch"]
        assert "t0k" not in cameras.text
        online.store_of(services).grant(None, "", BLINK, online.SCOPE_ALWAYS)
        unknown = local.post("/api/cameras/blink/live", json={"camera": "Attic"})
        assert unknown.status_code == 502 and "no Blink camera named" in unknown.json()["detail"]
        started = local.post("/api/cameras/blink/live", json={"camera": "porch"})
        assert started.status_code == 200, started.text
        session = started.json()
        assert session["camera"] == "Blink: Porch" and session["source"] == "blink" and session["seconds_left"] <= 120
        assert porch.stream.started == "127.0.0.1"
        assert "tcp://127.0.0.1:40123" in fake_ffmpeg.calls()[-1]
        assert local.delete(f"/api/cameras/live-sessions/{session['id']}").json() == {"stopped": True}
        assert porch.stream.stopped
    dependencies.clear_cache()
