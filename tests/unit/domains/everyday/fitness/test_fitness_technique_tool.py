"""
engine/domains/everyday/fitness/tools/technique.py (L5.3c): fitness_technique end to end on a light tool context,
with the sandbox faked at its boundary (plan_for / run_sandboxed: no process, no OpenCV / MediaPipe): the helper's
command line and readable paths (the pose model when configured), its landmarks file read and then removed, its
result line naming a missing OpenCV / MediaPipe / pose model or an error, a timeout, a helper that never ran, a
malformed result line, and the movement computed by pose.analyse from synthetic squat landmarks.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings import FitnessSettings
from engine.formats.health.privacy import HEALTH_FLAG
from engine.domains.everyday.fitness.tools import technique
from engine.domains.everyday.fitness.tools.technique import POSE_MARKER, FitnessTechniqueTool
from engine.tools.framework.base import ToolContext
from tests.unit.domains.everyday.fitness.test_fitness_engine import _side_frame


def _context(tmp_path, fitness=None):
    events = []

    async def emit(event):
        events.append(event)

    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data", workspace_dir=tmp_path / "ws"),
                               fitness=fitness or FitnessSettings(),
                               agent=SimpleNamespace(max_tool_output_chars=50_000,
                                                     python_executable=str(tmp_path / "env" / "bin" / "python")))
    return ToolContext(conversation_id="chat1", model_name="test", services=SimpleNamespace(settings=settings),
                       emit=emit)


def _squat_frames():
    knee = []
    for _ in range(2):
        knee += [170 - 10 * i for i in range(11)] + [70 + 10 * i for i in range(11)]
    return [{str(k): list(v) for k, v in _side_frame(angle).items()} for angle in knee + [170] * 3]


@pytest.fixture
def installed(monkeypatch):
    """OpenCV and MediaPipe "installed" for the dependency probe (nothing is imported)."""
    from engine.domains.framework import dependencies

    found = {"cv2", "mediapipe"}
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset(found))
    yield found
    dependencies.clear_cache()


@pytest.fixture
def sandbox(monkeypatch):
    """The sandboxed helper: records the plan and command, writes the landmarks it is told to and prints `output`."""
    from engine.sandbox.core import plan as sandbox_plan, runner as sandbox_runner

    state = {"landmarks": {"fps": 10, "frames": _squat_frames()}, "output": "", "exit_reason": "", "code": 0,
             "plans": [], "commands": []}

    def plan_for(context, **options):
        state["plans"].append(options)
        return SimpleNamespace(**options)

    async def run_sandboxed(plan, command, cwd, timeout, workspace=None, label=""):
        state["commands"].append(command)
        target = Path(command[4])
        if state["landmarks"] is not None:
            target.write_text(json.dumps(state["landmarks"]), encoding="utf-8")
        return SimpleNamespace(output=state["output"], exit_reason=state["exit_reason"], code=state["code"])

    # the defining modules, never the package: engine.sandbox.core serves these lazily (__getattr__), and a patch
    # undone on the package pins the real function there, hiding later tests' patches (31 failures, 14 November)
    monkeypatch.setattr(sandbox_plan, "plan_for", plan_for)
    monkeypatch.setattr(sandbox_runner, "run_sandboxed", run_sandboxed)
    return state


def _video(tmp_path) -> Path:
    video = tmp_path / "squat.mp4"
    video.write_bytes(b"\x00" * 100)
    return video


def _run(context, **arguments):
    return asyncio.run(FitnessTechniqueTool().run(arguments, context))


def test_the_helper_runs_offline_and_its_landmarks_are_analysed(tmp_path, installed, sandbox):
    context = _context(tmp_path)
    sandbox["output"] = f"loading\n{POSE_MARKER}{json.dumps({'frames': 47})}\n"
    result = _run(context, path=str(_video(tmp_path)), exercise="squat")
    assert result.ok and result.output.startswith("squat.mp4: technique observations")
    data = json.loads(result.output.split(":\n", 1)[1])
    assert data["repetitions"] == 2
    command = sandbox["commands"][0]
    assert command[:3] == [str(tmp_path / "env" / "bin" / "python"), "-I", str(technique.HELPER)]
    assert command[3] == str((tmp_path / "squat.mp4").resolve()) and command[5:] == ["15", "3000"]
    plan = sandbox["plans"][0]
    assert plan["network"] is False and plan["include_project"] is False and plan["timeout_s"] == 600
    assert plan["writable"] == [context.workspace / "scripts"]
    assert not Path(command[4]).exists()                                # CarlEgid's temporary file is removed
    assert getattr(context, HEALTH_FLAG, False) is True                 # the chat now holds health data


def test_a_configured_pose_model_is_passed_and_readable(tmp_path, installed, sandbox):
    model = tmp_path / "pose_landmarker.task"
    model.write_bytes(b"model")
    context = _context(tmp_path, FitnessSettings(pose_model_path=str(model), pose_max_fps=8, pose_timeout_s=60))
    assert _run(context, path=str(_video(tmp_path))).ok
    assert sandbox["commands"][0][-1] == str(model) and sandbox["commands"][0][5] == "8"
    assert model in sandbox["plans"][0]["readable"]


@pytest.mark.parametrize("missing, words", [
    ("cv2", "OpenCV"),
    ("mediapipe", "MediaPipe"),
    ("pose_model", "no bundled pose model"),
])
def test_the_helper_names_what_is_missing(tmp_path, installed, sandbox, missing, words):
    sandbox["landmarks"] = None
    sandbox["output"] = f"{POSE_MARKER}{json.dumps({'missing': missing})}"
    result = _run(_context(tmp_path), path=str(_video(tmp_path)))
    assert not result.ok and words in result.output


def test_helper_errors_timeouts_and_a_helper_that_never_ran(tmp_path, installed, sandbox):
    from engine.sandbox.core import EXIT_TIMEOUT

    context = _context(tmp_path)
    sandbox["output"] = f"{POSE_MARKER}{json.dumps({'error': 'cannot open the video'})}"
    assert "squat.mp4: cannot open the video" in _run(context, path=str(_video(tmp_path))).output
    sandbox.update(output="", exit_reason=EXIT_TIMEOUT)
    timed_out = _run(context, path=str(_video(tmp_path)))
    assert not timed_out.ok and "longer than 600 s" in timed_out.output
    sandbox.update(exit_reason="", landmarks=None, code=1, output=f"Traceback\n{POSE_MARKER}{{not json")
    never = _run(context, path=str(_video(tmp_path)))
    assert not never.ok and "the pose helper did not run (exit 1)" in never.output


def test_no_person_in_the_video_is_a_failure_naming_it(tmp_path, installed, sandbox):
    sandbox["landmarks"] = {"fps": 0, "frames": []}
    result = _run(_context(tmp_path), path=str(_video(tmp_path)))
    assert not result.ok and "squat.mp4: no person was detected in the video" in result.output


def test_refusals_before_any_run(tmp_path, installed, sandbox):
    context = _context(tmp_path)
    assert "file not found" in _run(context, path=str(tmp_path / "none.mp4")).output
    small = _context(tmp_path, FitnessSettings(max_file_mb=0))
    assert "larger than fitness.max_file_mb" in _run(small, path=str(_video(tmp_path))).output
    installed.discard("mediapipe")
    from engine.domains.framework import dependencies

    dependencies.clear_cache()
    assert "is not installed" in _run(context, path=str(_video(tmp_path))).output
    assert sandbox["commands"] == []
