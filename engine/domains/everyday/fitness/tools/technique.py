"""The FitnessTechniqueTool tool."""

from __future__ import annotations

import json
from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    OFFLINE_READ, TECHNIQUE_DESCRIPTION, TECHNIQUE_SCHEMA)
from engine.tools.media.subtitles import unique_output

from engine.domains.everyday.fitness.tools.common import _FitnessTool, _readable_file, fitness_settings
from engine.core.service_views import SettingsView


def _agent():
    from engine.domains.everyday.fitness.agent import AGENT
    return AGENT


# --------------------------------------------------------------------------- #
# Technique from video
# --------------------------------------------------------------------------- #

HELPER = Path(__file__).resolve().parents[4] / "sandbox" / "helpers" / "fitness_pose.py"
SHARED = HELPER.with_name("pose_stream.py")       # the shared pose helper it imports (HS2)
POSE_MARKER = "CARLEGID_POSE_RESULT "


class FitnessTechniqueTool(_FitnessTool):
    name = "fitness_technique"
    read_only = True                             # reads the video; the landmarks are a temporary file of its own
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = TECHNIQUE_DESCRIPTION
    input_schema = TECHNIQUE_SCHEMA
    annotations = OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.everyday.fitness import pose

        services: SettingsView = context.services
        problem = dependencies.require(_agent(), ["opencv", "mediapipe"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        try:
            path = _readable_file(arguments.get("path", ""), context)
        except (FileNotFoundError, ValueError) as exc:
            return ToolResult.failure(str(exc))
        self.mark(context)
        data, why = await self._landmarks(path, context)
        if why:
            return ToolResult.failure(why)
        frames = [{int(k): tuple(v) for k, v in frame.items()} for frame in data.get("frames") or []]
        try:
            result = pose.analyse(frames, float(data.get("fps") or 15), str(arguments.get("exercise") or "squat"),
                                  str(arguments.get("view") or "side"), arguments.get("metres_per_height"))
        except ValueError as exc:
            return ToolResult.failure(f"{path.name}: {exc}")
        return finish(context, f"{path.name}: technique observations (computed from MediaPipe Pose landmarks):\n"
                       + to_json(result))

    async def _landmarks(self, video: Path, context: ToolContext) -> tuple[dict, str]:
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

        services: SettingsView = context.services
        settings = fitness_settings(services.settings)
        python = Path(str(services.settings.agent.python_executable))
        scratch = context.workspace / "scripts"
        target = unique_output(scratch, f"{video.stem}_pose", ".json")
        model = str(Path(settings.pose_model_path).expanduser()) if settings.pose_model_path else ""
        readable = [HELPER, SHARED, python_prefix(python), video] + ([Path(model)] if model else [])
        timeout = float(settings.pose_timeout_s)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, writable=[scratch], cwd=context.workspace,
                        network=False, include_project=False, timeout_s=timeout)
        await context.status(msg("Analysing the movement in {name} (local pose model)", name=video.name))
        command = [str(python), "-I", str(HELPER), str(video), str(target), str(settings.pose_max_fps), "3000"]
        if model:
            command.append(model)
        run = await run_sandboxed(plan, command, context.workspace, timeout, workspace=context.workspace,
                                  label="fitness pose")
        summary = {}
        for line in reversed(run.output.splitlines()):
            if line.startswith(POSE_MARKER):
                try:
                    summary = json.loads(line[len(POSE_MARKER):])
                except ValueError:
                    pass
                break
        try:
            if summary.get("missing"):
                key = {"cv2": "opencv", "pose_model": "pose_model"}.get(summary["missing"], "mediapipe")
                if key == "pose_model":
                    return {}, ("this MediaPipe has no bundled pose model: the user must download a PoseLandmarker "
                                ".task model (Apache-2.0) and set fitness.pose_model_path")
                from engine.domains.framework import dependencies
                dep = next(d for d in _agent().dependencies if d.key == key)
                return {}, dependencies.missing_message(dep)
            if summary.get("error"):
                return {}, f"{video.name}: {summary['error']}"
            if run.exit_reason == EXIT_TIMEOUT:
                return {}, f"the analysis took longer than {timeout:g} s (fitness.pose_timeout_s): use a shorter clip"
            if not target.is_file():
                return {}, f"the pose helper did not run (exit {run.code}): {run.output.strip()[-400:]}"
            return json.loads(target.read_text(encoding="utf-8")), ""
        finally:
            target.unlink(missing_ok=True)       # CarlEgid's own temporary file, never a user file
