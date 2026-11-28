"""
Tools of the "film" domain agent (engine/domains/arts/film/agent.py): every timing, page length, duration, cut,
loudness value and colour number is computed by engine/domains/arts/film or by a free program (ffmpeg, MLT, PySceneDetect,
OpenTimelineIO, RIFE, DCP-o-matic), never written by the model.

  film_timecode    SMPTE timecode arithmetic (also a keyword-only main-loop tool: "quanti frame sono 00:01:30:12 a
                   25 fps" needs no delegation)
  film_screenplay  a Fountain / Final Draft screenplay read: outline, statistics (page and runtime estimates),
                   breakdown, dialogue lines, one scene's text
  film_paperwork   files in the outputs folder: screenplay written / converted (Fountain <-> FDX), breakdown sheets,
                   shot list, shooting schedule (stripboard), call sheet (PDF), budget, take log, storyboard PDF
  film_media       measurements of footage: probe, cuts (PySceneDetect or ffmpeg scdet), cut statistics, loudness
                   (EBU R128), beat grid of the music and cuts snapped to it, multicam sync offsets, frame colour stats
  film_timeline    timelines for the editors (EDL, FCPXML, Premiere XML, OTIO, MLT, AAF), read / converted, the
                   automatic rough cut from transcribed takes, the render with ffmpeg (or melt) without an editor
  film_process     post-production on new files: stabilisation, chroma key, LUTs (apply / convert / shot match /
                   basic grade), slow motion (ffmpeg or RIFE), proxies, delivery presets with loudness to spec and
                   face-following vertical reframe, titles and credits, dialogue clean-up, music ducking, DCP

Reads never change the source; writes go to the chat's outputs folder under names that replace nothing; programs run
in the task sandbox (network off). Temporary files (transforms, frames) live in the chat's scratch folder and are
removed when the step ends.
"""

from __future__ import annotations

# Split by responsibility into: common, media, paperwork, process, screenplay, timecode, timeline, catalog. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.platform": ("processes",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "path_list", "truncate"),
    "engine.domains.arts.film.tools.common": (
        "ANALYSIS_TIMEOUT_S", "IMAGE_SUFFIXES", "MAX_RESULT_CHARS", "RENDER_TIMEOUT_S", "SCRIPT_PROPERTIES",
        "_FilmTool", "_agent", "_ffmpeg", "_ffprobe", "_found", "_json", "_loudness", "_output", "_outputs", "_path",
        "_prefix", "_require", "_resolve_list", "_resolver", "_run", "_script", "_temp", "_write", "extract_frame",
        "probe",
    ),
    "engine.domains.arts.film.tools.media": ("FilmMediaTool", "MEDIA_ACTIONS"),
    "engine.domains.arts.film.tools.paperwork": ("FilmPaperworkTool", "PAPERWORK_ACTIONS"),
    "engine.domains.arts.film.tools.process": (
        "FACE_SAMPLE_FPS", "FilmProcessTool", "PROCESS_ACTIONS", "_loudnorm_filter",
    ),
    "engine.domains.arts.film.tools.screenplay": ("FilmScreenplayTool",),
    "engine.domains.arts.film.tools.timecode": ("FilmTimecodeTool",),
    "engine.domains.arts.film.tools.timeline": ("EDITORS", "FilmTimelineTool", "TIMELINE_ACTIONS", "editors_installed"),
    "engine.domains.arts.film.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "shutil", "subprocess", "tempfile"))
