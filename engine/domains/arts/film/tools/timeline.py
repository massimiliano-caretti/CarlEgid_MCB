"""The FilmTimelineTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.arts.film.tools.common import (
    RENDER_TIMEOUT_S,
    _FilmTool,
    _agent,
    _ffmpeg,
    _found,
    _json,
    _output,
    _path,
    _prefix,
    _require,
    _resolver,
    _run,
    _temp,
    _write,
    probe,
)
from engine.domains.arts.film.tools.schemas_write import (
    TIMELINE_DESCRIPTION, TIMELINE_OPERATIONS, TIMELINE_SCHEMA, WRITE_ANNOTATIONS,
)


# --------------------------------------------------------------------------- #
# Timelines (writes)
# --------------------------------------------------------------------------- #

TIMELINE_ACTIONS = ("export", "convert", "inspect", "rough_cut", "render")
EDITORS = (("resolve", "DaVinci Resolve", "fcpxml"), ("kdenlive", "Kdenlive", "otio"), ("shotcut", "Shotcut", "mlt"),
           ("blender", "Blender VSE", "otio"))


def editors_installed(context: ToolContext) -> list[dict]:
    """The free editors installed on this computer (best first) and the timeline format each one opens best."""
    out = []
    for key, label, fmt in EDITORS:
        keys = [d.key for d in _agent().dependencies if d.key == key or d.key.startswith(key + "_")]
        if any(_found(context, k) for k in keys):
            out.append({"editor": label, "format": fmt})
    return out


class FilmTimelineTool(_FilmTool):
    name = "film_timeline"
    group = "documents"
    path_arguments = ("path", "script", "media")
    description = TIMELINE_DESCRIPTION
    input_schema = TIMELINE_SCHEMA
    operations = TIMELINE_OPERATIONS
    operation_key = "action"
    annotations = WRITE_ANNOTATIONS

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        clips = arguments.get("clips") if isinstance(arguments.get("clips"), list) else []
        takes = arguments.get("takes") if isinstance(arguments.get("takes"), list) else []
        media = [str(c.get("source")) for c in clips if isinstance(c, dict) and c.get("source")]
        media += [str(t.get(k)) for t in takes if isinstance(t, dict) for k in ("media", "transcript") if t.get(k)]
        return super().target_paths({**arguments, "media": media}, context)

    def permission_summary(self, arguments: dict) -> str:
        return f"film_timeline: {arguments.get('action')} (new files in the outputs folder)"

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError

        action = str(arguments.get("action") or "")
        if action not in TIMELINE_ACTIONS:
            raise FilmError(f"action must be one of {', '.join(TIMELINE_ACTIONS)}")
        return getattr(self, f"_{action}")(arguments, context)

    def _rate(self, arguments: dict, context: ToolContext, media: list[str]):
        if arguments.get("fps"):
            return str(arguments["fps"])
        for source in media:
            path = Path(source)
            if path.is_file():
                try:
                    info = probe(path, context)
                except ValueError:
                    continue
                if info.get("fps_exact"):
                    return info["fps_exact"]
        return "25"

    def _from_clips(self, arguments: dict, context: ToolContext):
        from engine.domains.arts.film import timeline

        resolve = _resolver(context)
        clips = []
        for raw in arguments.get("clips") or []:
            clip = dict(raw) if isinstance(raw, dict) else {}
            if clip.get("source"):
                clip["source"] = str(resolve(str(clip["source"])))
            clips.append(clip)
        rate = self._rate(arguments, context, [c.get("source", "") for c in clips])
        size = self._size(arguments, context, [c.get("source", "") for c in clips])
        return timeline.build(clips, rate, str(arguments.get("name") or "CarlEgid cut"),
                              arguments.get("start", "01:00:00:00"), bool(arguments.get("drop_frame")), *size)

    def _size(self, arguments: dict, context: ToolContext, media: list[str]) -> tuple[int, int]:
        if arguments.get("width") and arguments.get("height"):
            return int(arguments["width"]), int(arguments["height"])
        for source in media:
            path = Path(source)
            if path.is_file():
                try:
                    info = probe(path, context)
                except ValueError:
                    continue
                if info.get("width"):
                    return int(info["width"]), int(info["height"])
        return 1920, 1080

    def _export_files(self, timeline, arguments: dict, context: ToolContext, stem: str) -> tuple[list[Path], list[str]]:
        from engine.domains.arts.film import FilmError, timeline as tl

        formats = [str(f).lower() for f in (arguments.get("formats") or ["otio", "fcpxml", "edl"])]
        files, notes = [], []
        for fmt in dict.fromkeys(formats):
            if fmt not in tl.FORMATS:
                raise FilmError(f"format must be one of {', '.join(tl.FORMATS)}")
            if fmt == "aaf":
                problem = _require(context, ["opentimelineio", "otio_aaf"])
                if problem:
                    notes.append("AAF not written: " + problem)
                    continue
                target = _output(context, stem, ".aaf")
                tl.write_aaf(timeline, target)
                files.append(target)
                continue
            if fmt == "edl" and len([c for c in timeline.clips if c.track not in ("V1", "A1", "A2")]):
                notes.append("EDL: only V1, A1 and A2 are standard in CMX3600; other tracks were written as extra "
                             "events (use FCPXML or OTIO for multitrack)")
            files.append(_write(context, stem, tl.SUFFIXES[fmt], tl.write(timeline, fmt)))
        return files, notes

    def _finish(self, timeline, arguments: dict, context: ToolContext, stem: str, extra: dict) -> ToolResult:
        files, notes = self._export_files(timeline, arguments, context, stem)
        result = {**extra, "timeline": timeline.summary(), "notes": notes, "editors_here": editors_installed(context),
                  "limits": "cuts only: transitions, effects and grading stay to the editor"}
        if arguments.get("render"):
            rendered, how = self.render_timeline(timeline, arguments, context, stem)
            files.append(rendered)
            result["render"] = how
        result["files"] = [str(f) for f in files]
        return ToolResult(_json(result), files=files)

    def _export(self, arguments: dict, context: ToolContext) -> ToolResult:
        timeline = self._from_clips(arguments, context)
        return self._finish(timeline, arguments, context, str(arguments.get("name") or "timeline"), {})

    def _read(self, arguments: dict, context: ToolContext):
        from engine.domains.arts.film import timeline as tl

        return tl.read(_path(arguments, context), arguments.get("fps"))

    def _convert(self, arguments: dict, context: ToolContext) -> ToolResult:
        timeline = self._read(arguments, context)
        return self._finish(timeline, arguments, context, _path(arguments, context).stem, {})

    def _inspect(self, arguments: dict, context: ToolContext) -> ToolResult:
        timeline = self._read(arguments, context)
        clips = [{"track": c.track, "name": c.name or Path(c.source).name, "source": c.source,
                  "in": c.src_in, "out": c.src_out, "record_in": c.record_in, "frames": c.duration}
                 for c in sorted(timeline.clips, key=lambda c: (c.track, c.record_in))]
        from engine.domains.arts.film.timeline import check_overlaps

        return ToolResult(_json({**timeline.summary(), "clips": clips[:500], "overlaps": check_overlaps(timeline)}))

    def _rough_cut(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import roughcut, screenplay

        script = screenplay.load(_path(arguments, context, "script"))
        lines = screenplay.dialogue_lines(script)
        takes = roughcut.takes_from_arguments(arguments.get("takes") or [], _resolver(context))
        matches = roughcut.match_lines(lines, takes, float(arguments.get("threshold") or 0.6))
        rate = self._rate(arguments, context, [t.media for t in takes])
        timeline = roughcut.build_cut(matches, takes, rate, float(arguments.get("pre_roll_s", 0.25)),
                                      float(arguments.get("post_roll_s", 0.4)),
                                      name=str(arguments.get("name") or f"{script.title or 'Rough'} cut"))
        timeline.width, timeline.height = self._size(arguments, context, [t.media for t in takes])
        report = roughcut.report(matches, takes, timeline)
        report.pop("timeline")
        return self._finish(timeline, arguments, context, str(arguments.get("name") or "rough_cut"), report)

    def _render(self, arguments: dict, context: ToolContext) -> ToolResult:
        timeline = self._read(arguments, context) if arguments.get("path") else self._from_clips(arguments, context)
        target, how = self.render_timeline(timeline, arguments, context, str(arguments.get("name") or "render"))
        return ToolResult(_json({"file": str(target), "timeline": timeline.summary(), "render": how}), files=[target])

    def render_timeline(self, timeline, arguments: dict, context: ToolContext, stem: str) -> tuple[Path, str]:
        from engine.domains.arts.film import FilmError, timeline as tl

        sources = [Path(c.source) for c in timeline.clips]
        missing = [str(s) for s in sources if not s.is_file()]
        if missing:
            raise FilmError("media not found for the render: " + ", ".join(sorted(set(missing))[:5]))
        target = _output(context, stem, ".mp4")
        if str(arguments.get("engine") or "ffmpeg") == "melt":
            melt = _found(context, "melt")
            if not melt:
                raise FilmError(_require(context, ["melt"]))
            with _temp(context) as folder:
                project = Path(folder) / "timeline.mlt"
                project.write_text(tl.write_mlt(timeline), encoding="utf-8")
                _run([melt, "-quiet", str(project), "-consumer", f"avformat:{target}", "vcodec=libx264", "crf=18",
                      "acodec=aac"], _prefix(context, melt, [*sources, project]), RENDER_TIMEOUT_S, "melt render")
            return target, "MLT melt"
        program = _ffmpeg(context)
        has_audio = {str(s): bool(probe(s, context).get("has_audio")) for s in set(sources)}
        _run(tl.render_command(program, timeline, target, has_audio), _prefix(context, program, sources),
             RENDER_TIMEOUT_S, "ffmpeg render")
        return target, "ffmpeg (H.264 CRF 18, AAC)"
