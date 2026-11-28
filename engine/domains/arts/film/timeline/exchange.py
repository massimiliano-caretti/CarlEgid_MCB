"""Dispatch by format, AAF (through an optional library) and the ffmpeg render command of a timeline."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.timeline.edl import read_edl, write_edl
from engine.domains.arts.film.timeline.mlt import read_mlt, write_mlt
from engine.domains.arts.film.timeline.model import FORMATS, Timeline
from engine.domains.arts.film.timeline.otio import read_otio, write_otio
from engine.domains.arts.film.timeline.xml_editors import read_fcpxml, write_fcpxml, write_xmeml
from engine.formats.common.budget import check_size

# --------------------------------------------------------------------------- #
# Dispatch, AAF, render
# --------------------------------------------------------------------------- #

def write(timeline: Timeline, fmt: str) -> str:
    writers = {"edl": write_edl, "fcpxml": write_fcpxml, "xmeml": write_xmeml, "otio": write_otio, "mlt": write_mlt}
    if fmt not in writers:
        raise FilmError(f"format must be one of {', '.join(FORMATS)}")
    return writers[fmt](timeline)


def detect_format(path: Path, head: bytes) -> str:
    suffix = path.suffix.lower()
    if suffix == ".edl":
        return "edl"
    if suffix == ".otio":
        return "otio"
    if suffix == ".fcpxml" or b"<fcpxml" in head:
        return "fcpxml"
    if suffix in (".mlt", ".kdenlive") or b"<mlt" in head:
        return "mlt"
    if b"<xmeml" in head:
        return "xmeml"
    raise FilmError("timeline format not recognised (EDL, OTIO, FCPXML, MLT / Kdenlive are read)")


def read(path: Path, rate=None) -> Timeline:
    if not path.is_file():
        raise FilmError(f"{path} does not exist")
    check_size(path, 32 * 1024 * 1024, FilmError, "the timeline file is larger than 32 MB")
    data = path.read_bytes()
    fmt = detect_format(path, data[:2000])
    if fmt == "edl":
        if rate in (None, ""):
            raise FilmError("an EDL does not store its frame rate: give fps")
        return read_edl(data.decode("utf-8", errors="replace"), rate)
    if fmt == "otio":
        return read_otio(data.decode("utf-8", errors="replace"))
    if fmt == "fcpxml":
        return read_fcpxml(data)
    if fmt == "mlt":
        return read_mlt(data)
    raise FilmError("Premiere XML is written, not read: open it in the editor, or export OTIO / EDL")


def write_aaf(timeline: Timeline, target: Path) -> None:
    """AAF through OpenTimelineIO's AAF adapter (pyaaf2). The caller checks the dependencies first."""
    import opentimelineio as otio

    otio_timeline = otio.adapters.read_from_string(write_otio(timeline), "otio_json")
    otio.adapters.write_to_file(otio_timeline, str(target), adapter_name="AAF")


def render_command(ffmpeg: str, timeline: Timeline, target: Path, has_audio: dict[str, bool],
                   crf: int = 18) -> list[str]:
    """ffmpeg arguments that render the timeline: the first video track (black in its gaps, each clip scaled and
    padded to the timeline size) with its own sound, the audio-track clips mixed in at their record positions."""
    rate = timeline.rate
    video_track = next((t for t in timeline.tracks() if t.startswith("V")), None)
    if video_track is None:
        raise FilmError("the timeline has no video track to render")
    width, height = timeline.width, timeline.height
    fps = f"{rate.numerator}/{rate.denominator}"
    inputs: list[str] = []
    sources: dict[str, int] = {}
    for clip in timeline.clips:
        if clip.source not in sources:
            sources[clip.source] = len(sources)
            inputs += ["-i", clip.source]
    filters, pieces, position, piece = [], [], 0, 0

    def seconds(frames: int) -> str:
        return f"{float(Fraction(frames) / rate):.6f}"

    def gap(length: int) -> None:
        nonlocal piece
        filters.append(f"color=c=black:s={width}x{height}:r={fps}:d={seconds(length)},format=yuv420p[v{piece}]")
        filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={seconds(length)}[a{piece}]")
        pieces.append(f"[v{piece}][a{piece}]")
        piece += 1

    for clip in timeline.on(video_track):
        if clip.record_in > position:
            gap(clip.record_in - position)
        index = sources[clip.source]
        filters.append(f"[{index}:v]trim=start={seconds(clip.src_in)}:end={seconds(clip.src_out)},setpts=PTS-STARTPTS,"
                       f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p[v{piece}]")
        if has_audio.get(clip.source) and clip.audio:
            filters.append(f"[{index}:a]atrim=start={seconds(clip.src_in)}:end={seconds(clip.src_out)},"
                           f"asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo[a{piece}]")
        else:
            filters.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={seconds(clip.duration)}[a{piece}]")
        pieces.append(f"[v{piece}][a{piece}]")
        piece += 1
        position = clip.record_out
    if position < timeline.duration:
        gap(timeline.duration - position)
    filters.append(f"{''.join(pieces)}concat=n={len(pieces)}:v=1:a=1[vout][amain]")
    extra = [c for c in timeline.clips if c.is_audio and has_audio.get(c.source)]
    for number, clip in enumerate(extra):
        delay = int(round(float(Fraction(clip.record_in) / rate) * 1000))
        filters.append(f"[{sources[clip.source]}:a]atrim=start={seconds(clip.src_in)}:end={seconds(clip.src_out)},"
                       f"asetpts=PTS-STARTPTS,aformat=sample_rates=48000:channel_layouts=stereo,"
                       f"adelay={delay}|{delay}[x{number}]")
    audio_out = "[amain]"
    if extra:
        filters.append("[amain]" + "".join(f"[x{n}]" for n in range(len(extra))) +
                       f"amix=inputs={len(extra) + 1}:duration=first:normalize=0[aout]")
        audio_out = "[aout]"
    return [ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-n", *inputs, "-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", audio_out, "-c:v", "libx264", "-crf", str(int(crf)), "-preset", "medium",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(target)]
