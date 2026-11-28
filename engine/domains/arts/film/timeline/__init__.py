"""
An edit as data (Timeline: tracks of clips placed on a record timeline, all positions in frames at one exact rate)
and its exchange formats, so a cut made by CarlEgid opens in the user's editor:

  EDL CMX3600 (.edl)            DaVinci Resolve, Premiere, Avid, Final Cut (via tools); cuts, 1 video + audio tracks
  FCPXML 1.10 (.fcpxml)          Final Cut Pro, DaVinci Resolve; the first video track is the primary storyline, the
                                 others connected clips (lanes)
  Premiere XML / xmeml (.xml)    Premiere Pro, DaVinci Resolve, Kdenlive import
  OpenTimelineIO (.otio)         every OTIO-aware tool (Resolve, Kdenlive, Blender through the plugin, Hiero...)
  MLT XML (.mlt / .kdenlive)     Shotcut and Kdenlive open it; `melt` renders it headless
  AAF (.aaf)                     Avid / Pro Tools: only through OpenTimelineIO + its AAF adapter (pyaaf2) when installed

EDL, OTIO, FCPXML and MLT are also read back. The ffmpeg render of a timeline (render_command) needs no editor at
all: the first video track (black for its gaps) with its sound, plus the audio tracks mixed at their places.
Cuts only: transitions and effects are left to the editor (the result says so).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, edl, xml_editors, otio, mlt, exchange. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.domains.arts.film.mlt_tracks import mlt_tracks
from engine.domains.arts.film.timecode import frames_to_tc, nominal, parse_rate, tc_to_frames, to_frames
from engine.formats.common.budget import check_size

from engine.domains.arts.film.timeline.model import (
    Clip, EDL_EVENT, FORMATS, MAX_CLIPS, SUFFIXES, Timeline, _clip_name, _tc, build, check_overlaps,
)
from engine.domains.arts.film.timeline.edl import _reel, read_edl, write_edl
from engine.domains.arts.film.timeline.xml_editors import (
    _fcp_clip, _safe_xml, _seconds_text, _seconds_value, _url, _xmeml_rate, read_fcpxml, write_fcpxml, write_xmeml,
)
from engine.domains.arts.film.timeline.otio import _range, _rt, read_otio, write_otio
from engine.domains.arts.film.timeline.mlt import read_mlt, write_mlt
from engine.domains.arts.film.timeline.exchange import detect_format, read, render_command, write, write_aaf
