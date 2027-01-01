"""
Film & Video: the computed parts of the "film" domain agent (engine/domains/arts/film/agent.py, tools in
engine/domains/arts/film/tools/). Every timing, page count, duration, loudness value, cut statistic and colour number the
agent reports comes from here or from a free program (ffmpeg, MLT, PySceneDetect...), never from the model.

  timecode     SMPTE timecode <-> frames <-> seconds, drop-frame (29.97 / 59.94), frame-rate conversions
  screenplay   Fountain (.fountain) and Final Draft (.fdx) read / write, scenes, page lengths in eighths, stats
  production   script breakdown, shot list, shooting schedule, call sheet, budget, take log, storyboard PDF
  timeline     an edit decision list as data: EDL CMX3600, FCPXML, Premiere XML (xmeml), OpenTimelineIO (.otio),
               MLT XML (Kdenlive / Shotcut) written and read; the ffmpeg render of a timeline
  roughcut     transcribed takes matched to the script lines, the best take per line, a first cut
  analysis     shot / scene cuts (ffmpeg scdet or PySceneDetect), cut statistics (ASL, cutting rhythm), beat grid
               for cuts on the beat (engine/domains/arts/music), multicam sync by audio cross-correlation
  color        3D LUTs (.cube / .3dl) read / write, shot matching LUT from two frames, frame statistics
  processing   ffmpeg command builders: stabilisation (vidstab), chroma key, LUT, slow motion, proxies, delivery
               presets, titles, loudness to spec (EBU R128 / web), music ducking, dialogue clean-up, vertical reframe

Reused, not duplicated: engine/formats/subtitles (subtitle files), engine/domains/arts/music (beats, loudness passes), the speakers tool
(diarized transcripts), engine/tools/media/video_editing.py (ffprobe), the ComfyUI video / image tools.
"""

from __future__ import annotations


class FilmError(ValueError):
    """A request the film computations cannot satisfy; the text says why (shown to the model)."""
