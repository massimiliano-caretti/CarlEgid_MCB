"""
The Blender job runner of 3D scenes (engine/formats/scene3d/runner.py) with a fake Blender (a small Python script):
progress lines parsed as they arrive (split chunks, a last line without its newline, Blender's own lines ignored), a
non-zero exit or an "error" line is a clear failure, a run without "done" is not a success, a timeout is named, a
Stop (task cancelled) ends the whole process group, and the sandbox's paths and environment are the expected ones.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from engine.formats.scene3d import runner


def _fake(tmp_path: Path, body: str) -> list[str]:
    script = tmp_path / "fake_blender.py"
    script.write_text(textwrap.dedent(body), encoding="utf-8")
    return [sys.executable, str(script)]


def _line(event: str, **fields) -> str:
    return "SCENE3D " + json.dumps({"event": event, **fields})


def test_lines_are_parsed_across_chunks():
    events = []
    reader = runner.ProgressReader(events.append)
    text = f"Blender 5.3.1\n{_line('start', kits=['beach'])}\nfra" + "\n" + _line("frame", done=1, of=2)
    for index in range(0, len(text), 7):
        reader.feed(text[index:index + 7].encode())
    assert [e["event"] for e in events] == ["start"]           # the frame line has no newline yet
    reader.feed(b"\nSCENE3D {broken\nSCENE3D [1]\n")
    assert [e["event"] for e in events] == ["start", "frame"] and reader.last("frame")["done"] == 1
    assert runner.parse_line("Read prefs") is None and runner.parse_line('SCENE3D {"no": "event"}') is None


def test_a_good_run_streams_its_progress(tmp_path):
    seen = []
    command = _fake(tmp_path, f"""
        import time
        print({_line('start', kits=['beach'])!r}, flush=True)
        print("Fra:1 Mem:12M", flush=True)
        for frame in (1, 2, 3):
            print('SCENE3D {{"event": "frame", "done": %d, "of": 3, "seconds": 0.5}}' % frame, flush=True)
            time.sleep(0.02)
        print({_line('done', rendered=3, skipped=0)!r}, end="", flush=True)
    """)
    run = asyncio.run(runner.run_command(command, tmp_path, 30, {}, seen.append))
    assert run.ok and run.code == 0 and run.error == ""
    assert [e["event"] for e in seen] == ["start", "frame", "frame", "frame", "done"]
    assert run.frame_seconds() == [0.5, 0.5, 0.5] and run.first("done")["rendered"] == 3


@pytest.mark.parametrize("body, words", [
    (f"print({_line('error', message='KeyError: sky')!r}); raise SystemExit(2)", "KeyError: sky"),
    ("import sys; print('Segmentation fault', file=sys.stderr); raise SystemExit(139)", "exit code 139"),
    (f"print({_line('frame', done=1, of=9)!r})", "without finishing"),
])
def test_failures_are_clear(tmp_path, body, words):
    run = asyncio.run(runner.run_command(_fake(tmp_path, body), tmp_path, 30, {}))
    assert not run.ok and words in run.error


def test_a_black_frame_is_a_gpu_memory_failure(tmp_path):
    body = f"print({_line('error', kind='gpu_memory', frame=2, message='frame 2 came out black')!r}); raise SystemExit(3)"
    run = asyncio.run(runner.run_command(_fake(tmp_path, body), tmp_path, 30, {}))
    assert not run.ok and run.gpu_memory and "black" in run.error
    assert not runner.BlenderRun(2, [{"event": "error", "message": "x"}]).gpu_memory


def test_a_black_frame_stops_the_job_at_once(tmp_path):
    marker = tmp_path / "child.pid"
    command = _fake(tmp_path, f"""
        import subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(marker)!r}, "w").write(str(child.pid))
        for frame in range(1, 200):
            print('SCENE3D {{"event": "frame", "frame": %d, "done": %d, "of": 199}}' % (frame, frame), flush=True)
            time.sleep(0.05)
        print({_line('done')!r}, flush=True)
    """)
    checked: list[int] = []

    def frame_check(frame: int) -> str:
        checked.append(frame)
        return "frame 3 came out black" if frame == 3 else ""

    began = time.monotonic()
    run = asyncio.run(runner.run_command(command, tmp_path, 60, {}, frame_check=frame_check))
    assert time.monotonic() - began < 5 and not run.ok and run.gpu_memory and run.code == 3
    assert run.error == "frame 3 came out black" and 3 in checked and not run.first("done")
    deadline = time.monotonic() + 5
    while _alive(int(marker.read_text())) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(int(marker.read_text()))


def test_a_render_too_slow_to_finish_stops_early(tmp_path):
    command = _fake(tmp_path, """
        import time
        for frame in range(1, 200):
            print('SCENE3D {"event": "frame", "frame": %d, "done": %d, "of": 199, "seconds": 16.0}' % (frame, frame),
                  flush=True)
            time.sleep(0.02)
        print('SCENE3D {"event": "done"}', flush=True)
    """)
    seen: list[tuple[int, int]] = []

    def pace(seconds: list[float], left: int) -> str:
        seen.append((len(seconds), left))
        return "too slow" if len(seconds) >= 4 else ""

    began = time.monotonic()
    run = asyncio.run(runner.run_command(command, tmp_path, 60, {}, pace_check=pace))
    assert time.monotonic() - began < 5 and not run.ok and run.too_slow and run.out_of_time and run.code == 3
    assert seen[:4] == [(1, 198), (2, 197), (3, 196), (4, 195)] and not run.first("done")
    assert "would not finish in time: too slow" in run.error and not run.gpu_memory


def test_a_timeout_is_named(tmp_path):
    run = asyncio.run(runner.run_command(_fake(tmp_path, "import time; time.sleep(30)"), tmp_path, 0.5, {}))
    assert run.timed_out and "time limit" in run.error


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:                                                   # a zombie waiting for its reaper is dead too
        with open(f"/proc/{pid}/stat", encoding="utf-8") as handle:
            return handle.read().split(")")[-1].split()[0] != "Z"
    except FileNotFoundError:
        return False


@pytest.mark.skipif(sys.platform != "linux", reason="process groups as on the owner's Linux")
def test_a_stop_ends_the_whole_process_group(tmp_path):
    marker = tmp_path / "child.pid"
    command = _fake(tmp_path, f"""
        import subprocess, sys, time
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open({str(marker)!r}, "w").write(str(child.pid))
        print({_line('start', kits=[])!r}, flush=True)
        time.sleep(60)
    """)

    async def scenario() -> None:
        task = asyncio.create_task(runner.run_command(command, tmp_path, 60, {}))
        for _ in range(200):
            await asyncio.sleep(0.05)
            if marker.exists() and marker.read_text():
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    child = int(marker.read_text())
    deadline = time.monotonic() + 5
    while _alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _alive(child)


def test_the_command_paths_and_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    mpfb = tmp_path / ".config" / "blender" / "5.3" / "extensions" / "user_default" / "mpfb"
    data = tmp_path / ".config" / "blender" / "5.3" / "extensions" / ".user" / "user_default" / "mpfb" / "data"
    for folder in (mpfb, data, tmp_path / "assets", tmp_path / "blender" / "bin"):
        folder.mkdir(parents=True)
    program = tmp_path / "blender" / "bin" / "blender"
    program.write_text("")
    command = runner.blender_command(str(program), tmp_path / "plan.json")
    assert command[1:5] == ["--background", "--factory-startup", "--disable-autoexec", "--python"]
    assert command[-2:] == ["--", str(tmp_path / "plan.json")] and command[5].endswith("blender_side/main.py")
    paths = runner.readable_paths(str(program), str(tmp_path / "assets"))
    assert {tmp_path / "blender", mpfb, data, tmp_path / "assets", runner.MAIN.parent.parent} <= set(paths)
    env = runner.job_environment(tmp_path / "cache")
    assert env["XDG_CACHE_HOME"] == str(tmp_path / "cache") and env["PYTHONDONTWRITEBYTECODE"] == "1"


def test_the_sandboxed_run_binds_the_gpu_only_when_asked(tmp_path, monkeypatch):
    import engine.sandbox.core as core

    plans: list[dict] = []

    def plan_for(context, **kwargs):
        plans.append(kwargs)
        return "plan"

    async def run_sandboxed(plan, command, cwd, timeout_s, **kwargs):
        kwargs["on_output"]((_line("done", rendered=0, skipped=0) + "\n").encode())
        from types import SimpleNamespace

        return SimpleNamespace(code=0, output="", exit_reason="")

    monkeypatch.setattr(core, "plan_for", plan_for)
    monkeypatch.setattr(core, "run_sandboxed", run_sandboxed)
    from types import SimpleNamespace

    context = SimpleNamespace(workspace=tmp_path)
    for gpu in (True, False):
        run = asyncio.run(runner.run_blender(context, sys.executable, tmp_path / "plan.json", tmp_path, timeout_s=9,
                                             gpu=gpu, cache_dir=tmp_path / "cache"))
        assert run.ok
    assert [p["gpu"] for p in plans] == [True, False]
    assert all(not p["network"] and p["writable"] == [tmp_path, tmp_path / "cache"] for p in plans)
    assert all(not p["include_project"] for p in plans)
