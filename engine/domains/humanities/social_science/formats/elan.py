"""ELAN annotation files (.eaf): read, write, and one tier per speaker from a timed transcript."""

from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from engine.formats.common.safety import safe_xml

from engine.domains.humanities.social_science.formats.common import _iter, _local


# --------------------------------------------------------------------------- #
# ELAN
# --------------------------------------------------------------------------- #

def read_eaf(path: Path) -> dict:
    root = safe_xml(path.read_bytes())
    if _local(root.tag) != "ANNOTATION_DOCUMENT":
        raise ValueError("not an ELAN file (no ANNOTATION_DOCUMENT)")
    slots = {slot.get("TIME_SLOT_ID"): int(slot.get("TIME_VALUE")) if slot.get("TIME_VALUE") else None
             for slot in _iter(root, "TIME_SLOT")}
    times: dict[str, tuple] = {}
    tiers: dict[str, list[dict]] = {}
    refs: list[tuple[str, str, str]] = []
    for tier in _iter(root, "TIER"):
        name = tier.get("TIER_ID") or "tier"
        items = tiers.setdefault(name, [])
        for annotation in _iter(tier, "ALIGNABLE_ANNOTATION"):
            start, end = slots.get(annotation.get("TIME_SLOT_REF1")), slots.get(annotation.get("TIME_SLOT_REF2"))
            value = "".join(_iter(annotation, "ANNOTATION_VALUE")[0].itertext()) if _iter(annotation, "ANNOTATION_VALUE") else ""
            times[annotation.get("ANNOTATION_ID")] = (start, end)
            items.append({"start_ms": start, "end_ms": end, "text": value.strip()})
        for annotation in _iter(tier, "REF_ANNOTATION"):
            value = "".join(_iter(annotation, "ANNOTATION_VALUE")[0].itertext()) if _iter(annotation, "ANNOTATION_VALUE") else ""
            refs.append((name, annotation.get("ANNOTATION_REF") or "", value.strip()))
    for name, ref, value in refs:
        start, end = times.get(ref, (None, None))
        tiers[name].append({"start_ms": start, "end_ms": end, "text": value, "refers_to": ref})
    header = _iter(root, "MEDIA_DESCRIPTOR")
    return {"media": [m.get("MEDIA_URL") for m in header], "tiers": tiers,
            "annotations": sum(len(items) for items in tiers.values())}


def write_eaf(tiers: dict[str, list[tuple[int, int, str]]], media_url: str = "", author: str = "CarlEgid") -> str:
    """An ELAN 3.0 document: one time-aligned tier per key (annotations (start_ms, end_ms, text))."""
    slots, lines, slot_id, ann_id = [], [], 0, 0
    tier_xml = []
    for name, items in tiers.items():
        annotations = []
        for start, end, text in items:
            slot_id += 2
            ann_id += 1
            slots.append(f'    <TIME_SLOT TIME_SLOT_ID="ts{slot_id - 1}" TIME_VALUE="{int(start)}"/>')
            slots.append(f'    <TIME_SLOT TIME_SLOT_ID="ts{slot_id}" TIME_VALUE="{int(end)}"/>')
            annotations.append(
                f'    <ANNOTATION><ALIGNABLE_ANNOTATION ANNOTATION_ID="a{ann_id}" TIME_SLOT_REF1="ts{slot_id - 1}" '
                f'TIME_SLOT_REF2="ts{slot_id}"><ANNOTATION_VALUE>{escape(text)}</ANNOTATION_VALUE>'
                '</ALIGNABLE_ANNOTATION></ANNOTATION>')
        tier_xml.append(f'  <TIER LINGUISTIC_TYPE_REF="default-lt" TIER_ID={quoteattr(name)}>\n'
                        + "\n".join(annotations) + "\n  </TIER>")
    media = (f'    <MEDIA_DESCRIPTOR MEDIA_URL={quoteattr(media_url)} '
             f'MIME_TYPE={quoteattr(_mime(media_url))}/>\n') if media_url else ""
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<ANNOTATION_DOCUMENT AUTHOR={quoteattr(author)} FORMAT="3.0" VERSION="3.0" '
             'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
             'xsi:noNamespaceSchemaLocation="http://www.mpi.nl/tools/elan/EAFv3.0.xsd">',
             f'  <HEADER MEDIA_FILE="" TIME_UNITS="milliseconds">\n{media}  </HEADER>',
             "  <TIME_ORDER>", *slots, "  </TIME_ORDER>", *tier_xml,
             '  <LINGUISTIC_TYPE GRAPHIC_REFERENCES="false" LINGUISTIC_TYPE_ID="default-lt" TIME_ALIGNABLE="true"/>',
             "</ANNOTATION_DOCUMENT>"]
    return "\n".join(lines) + "\n"


def _mime(url: str) -> str:
    suffix = Path(url).suffix.lower()
    return {".wav": "audio/x-wav", ".mp3": "audio/mpeg", ".mp4": "video/mp4", ".m4a": "audio/mp4",
            ".ogg": "audio/ogg", ".mov": "video/quicktime", ".mkv": "video/x-matroska"}.get(suffix, "unknown")


TIMECODE = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")
CUE = re.compile(rf"^{TIMECODE.pattern}\s*-->\s*{TIMECODE.pattern}")


def _ms(parts) -> int:
    h, m, s, frac = parts
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac.ljust(3, "0"))


def eaf_from_transcript(text: str, default_speaker: str = "Speaker") -> dict[str, list[tuple[int, int, str]]]:
    """SRT / VTT cues with "Name: words" (or [SPEAKER_00] words) as one ELAN tier per speaker."""
    tiers: dict[str, list[tuple[int, int, str]]] = {}
    blocks = re.split(r"\n\s*\n", text.replace("\r", ""))
    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        cue_index = next((i for i, line in enumerate(lines) if CUE.match(line)), None)
        if cue_index is None:
            continue
        match = CUE.match(lines[cue_index])
        start, end = _ms(match.groups()[:4]), _ms(match.groups()[4:])
        said = " ".join(lines[cue_index + 1:])
        speaker = default_speaker
        tagged = re.match(r"^\[?([A-Za-zÀ-ÿ][\wÀ-ÿ .'-]{0,40}?)\]?\s*:\s*(.+)$", said) or \
            re.match(r"^\[([A-Z_]+\d*)\]\s*(.+)$", said)
        if tagged:
            speaker, said = tagged.group(1).strip(), tagged.group(2).strip()
        if said:
            tiers.setdefault(speaker, []).append((start, end, said))
    if not tiers:
        raise ValueError("no timed cue found (give an SRT / VTT transcript with time codes)")
    return tiers
