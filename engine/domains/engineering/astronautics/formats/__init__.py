"""
File formats of the field, read and written with the standard library (no dependency):

  TLE / 3LE           parse_tle (checksums verified, epoch to JD), format_tle (lines with checksums)
  OMM                 parse_omm: CCSDS Orbit Mean-elements Message as KVN, XML or the CelesTrak JSON
  CCSDS OEM / OPM     parse_oem / write_oem (ephemeris, KVN), parse_opm / write_opm (state + Keplerian, KVN)
  RASP .eng           parse_eng / write_eng (rocket motor thrust curves: ThrustCurve.org, OpenRocket, RockSim)
  OpenRocket .ork     summarise_ork: components, lengths, motors and the stored simulation results
  RockSim .rkt        summarise_rkt: the component tree (names, lengths)
  GMAT .script        gmat_script (a spacecraft, a propagator, a report file) / summarise_gmat (Create objects)
  CZML                czml_track (Cesium: a satellite path with time-tagged positions)
  KML                 kml_track (ground track as a line, through engine/formats/geodata, split at the antimeridian)
  Capella             summarise_capella (.capella / .aird XML: element types and names)
  SysML v2 text       sysml_requirements (requirements package) / summarise_sysml (definitions and usages)

Readers raise FormatError with a precise message; writers return text (the tool writes it to a NEW file).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, orbit_messages, rocketry, missions, systems, reader. Every name of the old
# module stays importable from here: its imports, then its definitions (re-exports).
import gzip
import io
import json
import math
import re
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from engine.domains.engineering.astronautics import AstronauticsError

from engine.domains.engineering.astronautics.formats.common import FormatError, MAX_BYTES
from engine.domains.engineering.astronautics.formats.orbit_messages import (
    _OMM_KEYS, _exp_field, _jd, _kvn_header, _tle_epoch, _tle_float, format_tle, parse_oem, parse_omm, parse_opm,
    parse_tle, tle_checksum, write_oem, write_opm,
)
from engine.domains.engineering.astronautics.formats.rocketry import (
    _is_number, _ork_xml, parse_eng, summarise_ork, summarise_rkt, write_eng,
)
from engine.domains.engineering.astronautics.formats.missions import (
    _gmat_epoch, czml_track, gmat_script, summarise_gmat, track_geodata,
)
from engine.domains.engineering.astronautics.formats.systems import (
    _sysml_name, summarise_capella, summarise_sysml, sysml_requirements,
)
from engine.domains.engineering.astronautics.formats.reader import READ_SUFFIXES, read_any
