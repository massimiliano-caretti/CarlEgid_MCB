"""One reader for the tool: the format from the argument, the suffix or the content."""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.engineering.astronautics.formats.common import FormatError
from engine.domains.engineering.astronautics.formats.missions import summarise_gmat
from engine.domains.engineering.astronautics.formats.orbit_messages import parse_oem, parse_omm, parse_opm, parse_tle
from engine.domains.engineering.astronautics.formats.rocketry import parse_eng, summarise_ork, summarise_rkt
from engine.domains.engineering.astronautics.formats.systems import summarise_capella, summarise_sysml

# --------------------------------------------------------------------------- #
# One reader for the tool
# --------------------------------------------------------------------------- #

READ_SUFFIXES = (".tle", ".3le", ".txt", ".omm", ".xml", ".json", ".oem", ".opm", ".eng", ".ork", ".rkt",
                 ".script", ".capella", ".aird", ".sysml", ".czml", ".kvn")


def read_any(path: Path, kind: str = "") -> dict:
    """Reads a file of the field; the kind comes from the argument, else the suffix, else the content."""
    from engine.domains.engineering.astronautics import formats     # MAX_BYTES read on the package, where it is tuned

    path = Path(path)
    size = path.stat().st_size
    if size > formats.MAX_BYTES:
        raise FormatError(f"{path.name} is too large ({size:,} bytes)")
    suffix = path.suffix.lower()
    kind = (kind or "").lower()
    if kind == "ork" or suffix == ".ork":
        return {"format": "OpenRocket .ork", **summarise_ork(path)}
    if kind == "rkt" or suffix == ".rkt":
        return {"format": "RockSim .rkt", **summarise_rkt(path)}
    if kind == "capella" or suffix in (".capella", ".aird"):
        return {"format": f"Capella {suffix}", **summarise_capella(path)}
    text = path.read_text(encoding="utf-8", errors="replace")
    if kind == "eng" or suffix == ".eng":
        return {"format": "RASP .eng motor file", "motors": parse_eng(text)}
    if kind == "oem" or suffix == ".oem" or "CCSDS_OEM_VERS" in text[:400]:
        data = parse_oem(text)
        for segment in data["segments"]:
            if len(segment["states"]) > 20:
                segment["states"] = segment["states"][:10] + [{"...": f"{len(segment['states']) - 20} more"}] + \
                    segment["states"][-10:]
        return {"format": "CCSDS OEM", **data}
    if kind == "opm" or suffix == ".opm" or "CCSDS_OPM_VERS" in text[:400]:
        return {"format": "CCSDS OPM", **parse_opm(text)}
    if kind == "omm" or suffix == ".omm" or "CCSDS_OMM_VERS" in text[:400] or "MEAN_MOTION" in text[:4000]:
        return {"format": "CCSDS OMM", "satellites": parse_omm(text)}
    if kind == "gmat" or suffix == ".script":
        return {"format": "GMAT script", **summarise_gmat(text)}
    if kind == "sysml" or suffix == ".sysml":
        return {"format": "SysML v2 text", **summarise_sysml(text)}
    if kind == "czml" or suffix == ".czml":
        data = json.loads(text)
        return {"format": "CZML", "packets": len(data), "ids": [p.get("id") for p in data[:50]]}
    if kind == "tle" or suffix in (".tle", ".3le", ".txt"):
        return {"format": "TLE", "satellites": parse_tle(text)}
    raise FormatError(f"{path.name}: unknown format (kinds: tle, omm, oem, opm, eng, ork, rkt, gmat, capella, "
                      "sysml, czml)")
