"""The PsychObserveTool tool."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import to_json
from engine.domains.humanities.psychology.tool_schemas import (
    OBSERVE_DESCRIPTION, OBSERVE_SCHEMA, OFFLINE_APPEND)

from engine.domains.humanities.psychology.tools.common import (
    _PsychTool,
    _agent,
    _finish,
    _readable,
    _require,
    psychology_settings,
)
from engine.core.service_views import SettingsView


VIDEO = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"}
AUDIO = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".opus", ".aac"}
OBSERVE_MARKER = "CARLEGID_OBSERVE_RESULT "
HELPER = Path(__file__).resolve().parents[4] / "sandbox" / "helpers" / "psychology_observe.py"


def _safe_stem(text: str) -> str:
    import re

    return re.sub(r"[^\w\-]+", "_", text).strip("_")[:60] or "recording"


# --------------------------------------------------------------------------- #
# Observation (video / voice)
# --------------------------------------------------------------------------- #

class PsychObserveTool(_PsychTool):
    name = "psych_observe"
    read_only = False                                # stores the observation in the case
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = OBSERVE_DESCRIPTION
    input_schema = OBSERVE_SCHEMA
    annotations = OFFLINE_APPEND

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.psychology.store import StoreError

        refusal = self.gate(context)
        if refusal:
            return ToolResult.failure(refusal)
        try:
            path = _readable(arguments.get("path", ""), context)
        except (FileNotFoundError, ValueError) as exc:
            return ToolResult.failure(str(exc))
        suffix = path.suffix.lower()
        media = str(arguments.get("media") or "auto")
        if media == "auto":
            media = "video" if suffix in VIDEO else "audio" if suffix in AUDIO else ""
            if not media:
                return ToolResult.failure(f"{path.name}: not a recording ({', '.join(sorted(VIDEO | AUDIO))})")
        case_id = str(arguments.get("case") or "")
        try:
            needs = ["video"] if media == "video" else ["audio"] if media == "audio" else ["video", "audio"]
            store = None
            for scope in needs:
                store, _case = self.case_with(context, case_id, scope)
        except StoreError as exc:
            return ToolResult.failure(str(exc))
        self.mark(context)
        out: dict = {"recording": path.name}
        if media in ("video", "both"):
            data, why = await self._video(path, context)
            if why:
                return ToolResult.failure(why)
            out["video"] = data
        if media in ("audio", "both"):
            data, why = await self._audio(path, context, arguments.get("words"))
            if why:
                return ToolResult.failure(why)
            out["voice"] = data
        stored = store.add(case_id, context.conversation_id, "observations", out,
                           audit_detail=f"observation ({media})")
        return _finish(context, to_json(out) + f"\nObservation {stored['id']} stored. Descriptors, not emotions: "
                                             "never a diagnosis from the face or the voice alone.")

    async def _video(self, video: Path, context: ToolContext) -> tuple[dict, str]:
        problem = _require(context, ["opencv", "mediapipe"])
        if problem:
            return {}, problem
        import shutil
        import tempfile

        from engine.coding.workspace.scratch import scratch_dir

        services: SettingsView = context.services
        settings = psychology_settings(services.settings)
        python = Path(str(services.settings.agent.python_executable))
        # A fresh folder of CarlEgid's own scratch (removed afterwards, also on Stop): the landmarks are health data
        # and the sandbox may write there only, never in the user's folders
        scratch = Path(tempfile.mkdtemp(prefix="observe-", dir=scratch_dir(context)))
        try:
            return await self._video_in(video, context, settings, python, scratch)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    async def _video_in(self, video: Path, context: ToolContext, settings, python: Path,
                        scratch: Path) -> tuple[dict, str]:
        from engine.domains.humanities.psychology import observation
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

        target = scratch / f"{_safe_stem(video.stem)}_observe.json"
        timeout = float(settings.observe_timeout_s)
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[HELPER, python_prefix(python), video],
                        writable=[scratch], cwd=context.workspace, network=False, include_project=False,
                        timeout_s=timeout)
        await context.status(msg("Measuring the movements in {name} (local landmark model)", name=video.name))
        run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), str(video), str(target),
                                         str(settings.observe_max_fps)], context.workspace, timeout,
                                  workspace=context.workspace, label="psychology observation")
        summary = {}
        for line in reversed(run.output.splitlines()):
            if line.startswith(OBSERVE_MARKER):
                try:
                    summary = json.loads(line[len(OBSERVE_MARKER):])
                except ValueError:
                    pass
                break
        try:
            if summary.get("missing"):
                if summary["missing"] == "legacy_solutions":
                    return {}, ("this MediaPipe version has no bundled Pose / Face Mesh models (mediapipe.solutions):"
                                " ask the user to install a MediaPipe release that includes them")
                from engine.domains.framework import dependencies

                key = "opencv" if summary["missing"] == "cv2" else "mediapipe"
                return {}, dependencies.missing_message(next(d for d in _agent().dependencies if d.key == key))
            if summary.get("error"):
                return {}, f"{video.name}: {summary['error']}"
            if run.exit_reason == EXIT_TIMEOUT:
                return {}, f"the analysis took longer than {timeout:g} s (psychology.observe_timeout_s)"
            if not target.is_file():
                return {}, f"the observation helper did not run (exit {run.code}): {run.output.strip()[-400:]}"
            data = json.loads(target.read_text(encoding="utf-8"))
        finally:
            target.unlink(missing_ok=True)       # CarlEgid's own temporary file (landmarks), in its own folder
        try:
            return observation.video_descriptors(data.get("frames") or [], float(data.get("fps") or 0)), ""
        except ValueError as exc:
            return {}, f"{video.name}: {exc}"

    async def _audio(self, recording: Path, context: ToolContext, words) -> tuple[dict, str]:
        import shutil
        import tempfile

        from engine.coding.workspace.scratch import scratch_dir

        # The converted copies (FFmpeg, Praat) go into a fresh folder of CarlEgid's own scratch, removed afterwards:
        # never over a file of the user, never a copy of the patient's voice left behind
        scratch = Path(tempfile.mkdtemp(prefix="observe-audio-", dir=scratch_dir(context)))
        try:
            return await self._audio_in(recording, context, words, scratch)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    async def _audio_in(self, recording: Path, context: ToolContext, words, scratch: Path) -> tuple[dict, str]:
        from engine.domains.framework import dependencies
        from engine.domains.humanities.psychology import observation

        try:
            wav = await asyncio.to_thread(observation.to_wav, recording, scratch)
        except (ValueError, OSError) as exc:
            return {}, str(exc)
        try:
            samples, rate = await asyncio.to_thread(observation.read_wav, wav)
            data = observation.speech_measures(samples, rate, int(words) if words else None)
            services: SettingsView = context.services
            if not dependencies.require(_agent(), ["parselmouth"], services.settings):
                from engine.domains.humanities.psychology.voice_measures import voice_measures

                data["pitch_and_loudness_praat"] = await asyncio.to_thread(voice_measures, wav, scratch)
            else:
                data["pitch_and_loudness_praat"] = "not measured: Praat (parselmouth) is not installed"
            data["limits"] = observation.LIMITS
            return data, ""
        except (ValueError, OSError) as exc:
            return {}, f"{recording.name}: {exc}"
        finally:
            if wav != recording:
                wav.unlink(missing_ok=True)       # the converted copy is CarlEgid's own temporary file
