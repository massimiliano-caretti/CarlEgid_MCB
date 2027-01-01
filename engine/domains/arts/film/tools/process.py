"""The FilmProcessTool tool."""

from __future__ import annotations

import shutil
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.arts.film.tools.common import (
    IMAGE_SUFFIXES,
    RENDER_TIMEOUT_S,
    _FilmTool,
    _ffmpeg,
    _found,
    _json,
    _loudness,
    _output,
    _path,
    _prefix,
    _require,
    _resolve_list,
    _run,
    _temp,
    _write,
    extract_frame,
    probe,
)
from engine.domains.arts.film.tools.media import FilmMediaTool
from engine.domains.arts.film.tools.schemas_process import (
    PROCESS_ANNOTATIONS, PROCESS_DESCRIPTION, PROCESS_OPERATIONS, PROCESS_SCHEMA,
)


FACE_SAMPLE_FPS = 2.0


def _loudnorm_filter(path: Path, context: ToolContext, target: float, true_peak: float) -> tuple[str, dict]:
    """Two-pass loudnorm: the first pass measures, the filter of the second pass applies (linear when possible)."""
    from engine.domains.arts.music.practice import normalise_filter

    measured = _loudness(path, context, target)
    raw = measured.pop("_raw")
    text = normalise_filter(raw, target).replace("TP=-1:", f"TP={true_peak:g}:")
    return text, measured


# --------------------------------------------------------------------------- #
# Processing (writes)
# --------------------------------------------------------------------------- #

PROCESS_ACTIONS = ("stabilise", "chroma_key", "apply_lut", "convert_lut", "match_colour", "grade_lut", "slow_motion",
                   "proxy", "deliver", "titles", "dialogue_cleanup", "duck_music", "loudness", "dcp")


class FilmProcessTool(_FilmTool):
    name = "film_process"
    group = "documents"
    path_arguments = ("path", "background", "lut", "reference", "music", "paths")
    description = PROCESS_DESCRIPTION
    input_schema = PROCESS_SCHEMA
    operations = PROCESS_OPERATIONS
    operation_key = "action"
    annotations = PROCESS_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return self.always_confirm(arguments, context)

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # RIFE runs on the computer itself: without a sandbox here every RIFE run asks (engine/security/guards/embedded_code.py)
        if arguments.get("action") != "slow_motion" or arguments.get("method") != "rife":
            return False
        from engine.security.guards.embedded_code import must_ask
        return must_ask(context)

    def permission_summary(self, arguments: dict) -> str:
        return f"film_process: {arguments.get('action')} on {arguments.get('path') or arguments.get('paths')} " \
               "(new files in the outputs folder)"

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError

        action = str(arguments.get("action") or "")
        if action not in PROCESS_ACTIONS:
            raise FilmError(f"action must be one of {', '.join(PROCESS_ACTIONS)}")
        return getattr(self, f"_{action}")(arguments, context)

    def _done(self, files: list[Path], **result) -> ToolResult:
        result["files"] = [str(f) for f in files]
        return ToolResult(_json(result), files=files)

    def _stabilise(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, processing
        from engine.domains.arts.music.practice import ffmpeg_filters

        source = _path(arguments, context)
        program = _ffmpeg(context)
        if not {"vidstabdetect", "vidstabtransform"} <= ffmpeg_filters(program):
            raise FilmError("this ffmpeg build has no vid.stab filters: " + (_require(context, ["ffmpeg_vidstab"]) or
                            "install an ffmpeg built with --enable-libvidstab"))
        target = _output(context, f"{source.stem}_stabilised", ".mp4")
        with _temp(context) as folder:
            transforms = Path(folder) / "transforms.trf"
            prefix = _prefix(context, program, [source])
            for command in processing.stabilise_commands(program, source, transforms, target,
                                                         int(arguments.get("shakiness") or 5),
                                                         int(arguments.get("smoothing") or 30),
                                                         float(arguments.get("zoom") or 0.0)):
                _run(command, prefix, RENDER_TIMEOUT_S, "stabilisation")
        return self._done([target], by="ffmpeg vid.stab (vidstabdetect + vidstabtransform)")

    def _chroma_key(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import processing

        source = _path(arguments, context)
        background = _path(arguments, context, "background")
        program = _ffmpeg(context)
        target = _output(context, f"{source.stem}_keyed", ".mp4")
        command = processing.chroma_key_command(program, source, background, target,
                                                str(arguments.get("colour") or "green"),
                                                float(arguments.get("similarity") or 0.12),
                                                # 0 is a valid blend, not "absent" (review 2026-10-29)
                                                float(arguments.get("blend") if arguments.get("blend") is not None
                                                      else 0.08), True,
                                                background.suffix.lower() in IMAGE_SUFFIXES)
        _run(command, _prefix(context, program, [source, background]), RENDER_TIMEOUT_S, "chroma key")
        return self._done([target], by="ffmpeg chromakey + despill + overlay")

    def _lut_copy(self, lut: Path, folder: Path) -> Path:
        """The LUT under a safe name in the scratch folder (filter arguments cannot take every character)."""
        copy = folder / f"lut{lut.suffix.lower()}"
        shutil.copyfile(lut, copy)
        return copy

    def _lut_render(self, arguments: dict, context: ToolContext, lut: Path | None = None,
                    stem_suffix: str = "_lut") -> Path:
        from engine.domains.arts.film import processing

        source = _path(arguments, context)
        lut = lut or _path(arguments, context, "lut")
        program = _ffmpeg(context)
        target = _output(context, f"{source.stem}{stem_suffix}", ".mp4")
        with _temp(context) as folder:
            copy = self._lut_copy(lut, Path(folder))
            _run(processing.lut_command(program, source, copy, target), _prefix(context, program, [source, copy]),
                 RENDER_TIMEOUT_S, "LUT")
        return target

    def _apply_lut(self, arguments: dict, context: ToolContext) -> ToolResult:
        return self._done([self._lut_render(arguments, context)], by="ffmpeg lut3d (tetrahedral)")

    def _convert_lut(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import color

        lut_path = _path(arguments, context, "lut", required=False) or _path(arguments, context)
        lut = color.load_lut(lut_path)
        to = str(arguments.get("to") or ("3dl" if lut_path.suffix.lower() == ".cube" else "cube"))
        text = color.write_3dl(lut["table"], lut["size"]) if to == "3dl" else \
            color.write_cube(lut["table"], lut["size"], lut.get("title") or lut_path.stem)
        target = _write(context, lut_path.stem, f".{to}", text)
        samples = {name: color.apply_lut(lut, rgb) for name, rgb in
                   (("black", [0, 0, 0]), ("mid_grey", [0.5, 0.5, 0.5]), ("white", [1, 1, 1]))}
        return self._done([target], size=lut["size"], samples=samples)

    def _frame(self, path: Path, time_s: float, folder: Path, name: str, context: ToolContext) -> Path:
        if path.suffix.lower() in IMAGE_SUFFIXES[:-2]:
            return path
        return extract_frame(path, time_s, folder / name, context)

    def _match_colour(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import color

        source = _path(arguments, context)
        reference = _path(arguments, context, "reference")
        with _temp(context) as folder:
            a = color.frame_stats(self._frame(source, float(arguments.get("time_s") or 0), Path(folder), "a.png",
                                              context))
            b = color.frame_stats(self._frame(reference, float(arguments.get("reference_time_s") or 0), Path(folder),
                                              "b.png", context))
        table, how = color.match_lut(a, b)
        lut = _write(context, f"{source.stem}_match", ".cube", color.write_cube(table, 33, f"match {source.stem}"))
        files = [lut]
        if arguments.get("apply", True) and source.suffix.lower() not in IMAGE_SUFFIXES:
            files.append(self._lut_render(arguments, context, lut, "_matched"))
        return self._done(files, source_stats=a, reference_stats=b, **how)

    def _grade_lut(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import color

        table = color.correction_lut(float(arguments.get("exposure_stops") or 0.0),
                                     float(arguments.get("contrast") or 1.0),
                                     float(arguments.get("saturation") if arguments.get("saturation") is not None
                                           else 1.0),
                                     float(arguments.get("warmth") or 0.0), float(arguments.get("tint") or 0.0))
        source = _path(arguments, context, required=False)
        stem = f"{source.stem}_grade" if source else str(arguments.get("name") or "grade")
        lut = _write(context, stem, ".cube", color.write_cube(table, 33, stem))
        files = [lut]
        if source and arguments.get("apply", True) and source.suffix.lower() not in IMAGE_SUFFIXES:
            files.append(self._lut_render(arguments, context, lut, "_graded"))
        return self._done(files, mid_grey_out=[round(float(v), 4) for v in
                                               color.apply_lut({"size": 33, "domain_min": [0] * 3, "domain_max": [1] * 3,
                                                                "table": table}, [0.5, 0.5, 0.5])])

    def _slow_motion(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, processing

        source = _path(arguments, context)
        info = probe(source, context)
        speed = float(arguments.get("speed") or 0.5)
        method = str(arguments.get("method") or "interpolate")
        program = _ffmpeg(context)
        target = _output(context, f"{source.stem}_slow{int(round(1 / speed * 100))}", ".mp4")
        if method == "rife":
            rife = _found(context, "rife")
            if not rife:
                raise FilmError(_require(context, ["rife"]) + "\n(method interpolate uses ffmpeg instead)")
            self._rife(source, target, speed, float(info.get("fps") or 25), rife, program, context)
            return self._done([target], by="RIFE (rife-ncnn-vulkan) frame interpolation, assembled by ffmpeg",
                              speed=speed)
        command = processing.slow_motion_command(program, source, target, speed, float(info.get("fps") or 25),
                                                 method, bool(arguments.get("keep_audio")))
        _run(command, _prefix(context, program, [source]), RENDER_TIMEOUT_S, "slow motion")
        return self._done([target], by=f"ffmpeg {'minterpolate (motion-compensated)' if method == 'interpolate' else 'frame repetition'}",
                          speed=speed)

    def _rife(self, source: Path, target: Path, speed: float, fps: float, rife: str, program: str,
              context: ToolContext) -> None:
        from engine.domains.arts.film import FilmError

        if not 0.05 <= speed < 1.0:
            raise FilmError("speed must be between 0.05 and 1 (0.5 = half speed)")
        with _temp(context) as folder:
            frames_in, frames_out = Path(folder) / "in", Path(folder) / "out"
            frames_in.mkdir()
            frames_out.mkdir()
            prefix = _prefix(context, program, [source])
            _run([program, "-nostdin", "-hide_banner", "-v", "error", "-i", str(source), str(frames_in / "%08d.png")],
                 prefix, RENDER_TIMEOUT_S, "frame extraction")
            count = len(list(frames_in.glob("*.png")))
            _run([rife, "-i", str(frames_in), "-o", str(frames_out), "-n", str(int(round(count / speed)))],
                 None, RENDER_TIMEOUT_S, "RIFE")
            _run([program, "-nostdin", "-hide_banner", "-v", "error", "-n", "-framerate", f"{fps:g}", "-i",
                  str(frames_out / "%08d.png"), "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(target)],
                 prefix, RENDER_TIMEOUT_S, "assembling the frames")

    def _proxy(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import processing

        sources = _resolve_list(arguments.get("paths"), context) or [_path(arguments, context)]
        kind = str(arguments.get("kind") or "h264_540p")
        program = _ffmpeg(context)
        files = []
        for source in sources[:200]:
            target = _output(context, f"{source.stem}_proxy", processing.proxy_suffix(kind))
            _run(processing.proxy_command(program, source, target, kind), _prefix(context, program, [source]),
                 RENDER_TIMEOUT_S, f"proxy of {source.name}")
            files.append(target)
        return self._done(files, kind=kind, note="relink to the originals before the final export")

    def _deliver(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, processing

        source = _path(arguments, context)
        preset = str(arguments.get("preset") or "youtube_1080p")
        if preset not in processing.PRESETS:
            raise FilmError(f"preset must be one of {', '.join(processing.PRESETS)}")
        spec = processing.PRESETS[preset]
        info = probe(source, context)
        if not info.get("has_video"):
            raise FilmError(f"{source.name} has no video stream")
        program = _ffmpeg(context)
        result: dict = {"preset": preset, "spec": spec["note"]}
        loudnorm = ""
        if info.get("has_audio") and spec.get("lufs") is not None:
            loudnorm, measured = _loudnorm_filter(source, context, float(spec["lufs"]), float(spec["tp"]))
            result["loudness_before"] = measured
            result["loudness_target"] = {"integrated_lufs": spec["lufs"], "true_peak_dbtp": spec["tp"]}
        crop_x = ""
        if spec.get("reframe") and str(arguments.get("reframe") or "centre") == "face":
            crop_x, how = self.face_crop(source, info, spec["size"], arguments, context)
            result["reframe"] = how
        elif spec.get("reframe"):
            result["reframe"] = "centre crop"
        target = _output(context, f"{source.stem}_{preset}", spec["suffix"])
        command = processing.delivery_command(program, source, target, preset, (info["width"], info["height"]),
                                              float(info.get("fps") or 25), loudnorm.replace(":print_format=json", ""),
                                              crop_x, bool(info.get("has_audio")))
        _run(command, _prefix(context, program, [source]), RENDER_TIMEOUT_S, f"delivery {preset}")
        if loudnorm:
            after = _loudness(target, context, float(spec["lufs"]))
            after.pop("_raw", None)
            result["loudness_after"] = after
        return self._done([target], **result)

    def face_crop(self, source: Path, info: dict, size: tuple[int, int], arguments: dict,
                  context: ToolContext) -> tuple[str, str]:
        """crop x expression following the faces shot by shot (MediaPipe), or the centre when it is missing."""
        from engine.domains.arts.film import processing

        width, height = int(info["width"]), int(info["height"])
        crop_w = int(round(height * size[0] / size[1] / 2)) * 2
        if not _found(context, "mediapipe"):
            return "", "centre crop (MediaPipe is not installed: " + _require(context, ["mediapipe"]).split("\n")[0] + ")"
        centres = self._face_centres(source, info, context)
        cuts = [c["time_s"] for c in FilmMediaTool().detect_cuts(source, {}, context)[0]]
        spans = processing.reframe_positions(centres, width, crop_w, cuts, float(info["duration_s"]))
        return processing.crop_expression(spans), \
            f"face-following crop, one position per shot ({len(spans)} shots, {len(centres)} face samples, MediaPipe)"

    def _face_centres(self, source: Path, info: dict, context: ToolContext) -> list[tuple[float, float]]:
        import mediapipe as mp
        import numpy as np
        from PIL import Image

        program = _ffmpeg(context)
        centres = []
        with _temp(context) as folder:
            _run([program, "-nostdin", "-hide_banner", "-v", "error", "-i", str(source), "-vf",
                  f"fps={FACE_SAMPLE_FPS:g},scale=480:-2", str(Path(folder) / "%06d.png")],
                 _prefix(context, program, [source]), RENDER_TIMEOUT_S, "frame sampling")
            with mp.solutions.face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.5) as detector:
                for index, frame in enumerate(sorted(Path(folder).glob("*.png"))):
                    with Image.open(frame) as image:
                        pixels = np.asarray(image.convert("RGB"))
                    found = detector.process(pixels).detections or []
                    if found:
                        biggest = max(found, key=lambda d: d.location_data.relative_bounding_box.width)
                        box = biggest.location_data.relative_bounding_box
                        centres.append((index / FACE_SAMPLE_FPS, float(box.xmin + box.width / 2)))
        return centres

    def _titles(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError, processing

        source = _path(arguments, context)
        text = str(arguments.get("text") or "")
        if not text.strip():
            raise FilmError("give the text of the titles / credits")
        program = _ffmpeg(context)
        mode = str(arguments.get("mode") or "overlay")
        target = _output(context, f"{source.stem}_{'credits' if mode == 'roll' else 'titles'}", ".mp4")
        with _temp(context) as folder:
            text_file = Path(folder) / "text.txt"
            text_file.write_text(text[:20000], encoding="utf-8")
            end = arguments.get("end_s")
            command = processing.titles_command(program, source, text_file, target, mode,
                                                float(arguments.get("start_s") or 0.0),
                                                float(end) if end is not None else None,
                                                str(arguments.get("position") or "lower_third"),
                                                int(arguments.get("font_size") or 0))
            _run(command, _prefix(context, program, [source, text_file]), RENDER_TIMEOUT_S, "titles")
        return self._done([target], by="ffmpeg drawtext")

    def _dialogue_cleanup(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import processing

        source = _path(arguments, context)
        info = probe(source, context)
        program = _ffmpeg(context)
        chain = processing.dialogue_filters(str(arguments.get("denoise") or "medium"), bool(arguments.get("deess")))
        suffix = source.suffix.lower() if info.get("has_video") else ".wav"
        suffix = suffix if suffix in (".mp4", ".mov", ".mkv", ".wav") else ".mp4"
        target = _output(context, f"{source.stem}_clean", suffix)
        _run(processing.dialogue_command(program, source, target, chain, bool(info.get("has_video"))),
             _prefix(context, program, [source]), RENDER_TIMEOUT_S, "dialogue clean-up")
        return self._done([target], chain=chain, note="listen before using it: strong denoise can make voices metallic")

    def _duck_music(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import processing

        source = _path(arguments, context)
        music = _path(arguments, context, "music")
        program = _ffmpeg(context)
        target = _output(context, f"{source.stem}_music", ".mp4" if probe(source, context).get("has_video") else ".m4a")
        # 0 dB is a level the user can ask for, not "absent" (review 2026-10-29)
        music_db, duck_db = (arguments.get(name) for name in ("music_db", "duck_db"))
        command = processing.ducking_command(program, source, music, target,
                                             float(music_db if music_db is not None else -6.0),
                                             float(duck_db if duck_db is not None else 12.0))
        _run(command, _prefix(context, program, [source, music]), RENDER_TIMEOUT_S, "music ducking")
        return self._done([target], by="ffmpeg sidechaincompress (the voices drive the music's level)")

    def _loudness(self, arguments: dict, context: ToolContext) -> ToolResult:
        source = _path(arguments, context)
        info = probe(source, context)
        target_lufs = float(arguments.get("target_lufs") if arguments.get("target_lufs") is not None else -23.0)
        true_peak = float(arguments.get("true_peak") if arguments.get("true_peak") is not None else -1.0)
        program = _ffmpeg(context)
        loudnorm, before = _loudnorm_filter(source, context, target_lufs, true_peak)
        video = bool(info.get("has_video"))
        target = _output(context, f"{source.stem}_{abs(target_lufs):g}LUFS", source.suffix if video else ".wav")
        command = [program, "-nostdin", "-hide_banner", "-v", "error", "-n", "-i", str(source),
                   *(["-c:v", "copy"] if video else ["-vn"]), "-af",
                   loudnorm.replace(":print_format=json", "") + ",aresample=48000",
                   *(["-c:a", "aac", "-b:a", "320k"] if video and source.suffix.lower() in (".mp4", ".m4v") else
                     ["-c:a", "pcm_s24le"]), str(target)]
        _run(command, _prefix(context, program, [source]), RENDER_TIMEOUT_S, "loudness normalisation")
        after = _loudness(target, context, target_lufs)
        after.pop("_raw", None)
        return self._done([target], before=before, after=after,
                          target={"integrated_lufs": target_lufs, "true_peak_dbtp": true_peak},
                          by="ffmpeg loudnorm, two passes (EBU R128 / ITU-R BS.1770)")

    def _dcp(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.arts.film import FilmError

        source = _path(arguments, context)
        problem = _require(context, ["dcpomatic"])
        if problem:
            raise FilmError(problem)
        cli = _found(context, "dcpomatic")
        create = str(Path(cli).with_name(Path(cli).name.replace("_cli", "_create")))
        if not Path(create).is_file():
            raise FilmError("dcpomatic2_create was not found next to dcpomatic2_cli: reinstall DCP-o-matic")
        name = str(arguments.get("name") or source.stem)
        folder = _output(context, f"{source.stem}_DCP", "")
        _run([create, "-o", str(folder), "-n", name, str(source)], _prefix(context, create, [source]),
             RENDER_TIMEOUT_S, "DCP-o-matic project")
        _run([cli, str(folder)], _prefix(context, cli, [source]), RENDER_TIMEOUT_S, "DCP-o-matic encoding")
        return self._done([folder], by="DCP-o-matic", note="check the DCP in DCP-o-matic's player before a screening")
