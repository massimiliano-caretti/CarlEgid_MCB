"""MEI names, durations and accidentals, and the element helpers shared by the reader and the writer."""

from __future__ import annotations

from fractions import Fraction
from xml.etree import ElementTree

from engine.formats.notation.layout import clef_from
from engine.formats.notation.model import parse_int


MAX_FILE_BYTES = 64 * 1024 * 1024
MEI_NS = "http://www.music-encoding.org/ns/mei"
DURATIONS = {"long": Fraction(16), "breve": Fraction(8), "1": Fraction(4), "2": Fraction(2), "4": Fraction(1),
             "8": Fraction(1, 2), "16": Fraction(1, 4), "32": Fraction(1, 8), "64": Fraction(1, 16),
             "128": Fraction(1, 32), "256": Fraction(1, 64)}
TYPE_DURATIONS = {"breve": "breve", "whole": "1", "half": "2", "quarter": "4", "eighth": "8", "16th": "16",
                  "32nd": "32", "64th": "64", "128th": "128"}
ACCIDENTALS = {"s": 1, "f": -1, "ss": 2, "x": 2, "ff": -2, "n": 0, "nf": -1, "ns": 1, "su": 1, "fu": -1, "sd": 1,
               "fd": -1, "ts": 3, "tf": -3}
ACCIDENTAL_NAMES = {1: "s", -1: "f", 2: "x", -2: "ff", 0: "n"}
WORDPOS = {"i": "begin", "m": "middle", "t": "end", "s": "single"}
WORDPOS_OF = {"begin": "i", "middle": "m", "end": "t"}
CONTAINERS = ("beam", "beamSpan", "graceGrp", "fTrem", "bTrem", "ligature", "app", "lem", "rdg", "choice", "sic",
              "corr", "orig", "reg", "supplied", "unclear", "add", "subst", "restore", "abbr", "expan", "seg")


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _children(element: ElementTree.Element, name: str):
    return [child for child in element if _local(child.tag) == name]


def _first(element: ElementTree.Element, name: str):
    return next((child for child in element.iter() if _local(child.tag) == name), None)


def _int(text, default: int = 0) -> int:
    return parse_int(text, default)


def is_mei_bytes(head: bytes) -> bool:
    return b"<mei" in head and (b"music-encoding.org" in head or b"meiversion" in head)


def _key_of(text: str) -> int | None:
    """Fifths of a key.sig value: "0", "2s", "3f" (also "mixed" -> None)."""
    text = (text or "").strip()
    if not text:
        return None
    if text == "0":
        return 0
    number, kind = text[:-1], text[-1:]
    if number.isdigit() and kind in ("s", "f"):
        return max(-7, min(7, int(number) * (1 if kind == "s" else -1)))
    return None


def _definition(element: ElementTree.Element) -> dict:
    """Key, mode, meter and clef of a scoreDef / staffDef (attributes or keySig / meterSig / clef children)."""
    out: dict = {}
    key = _key_of(element.get("key.sig") or element.get("keysig") or "")
    mode = element.get("key.mode") or element.get("mode") or ""
    for child in element:
        name = _local(child.tag)
        if name == "keySig":
            key = _key_of(child.get("sig") or "") if key is None else key
            mode = mode or child.get("mode") or ""
        elif name == "meterSig" and child.get("count"):
            out["meter"] = (child.get("count"), child.get("unit") or "4")
        elif name == "clef" and child.get("shape"):
            out["clef"] = (child.get("shape"), _int(child.get("line"), 2), child.get("dis"), child.get("dis.place"))
        elif name == "instrDef":
            if child.get("midi.instrnum", "").strip().isdigit():
                out["program"] = max(0, min(127, int(child.get("midi.instrnum"))))
            if child.get("midi.channel", "").strip() == "9":
                out["drums"] = True
    if key is not None:
        out["key"] = (key, mode == "minor")
    if element.get("meter.count"):
        out["meter"] = (element.get("meter.count"), element.get("meter.unit") or "4")
    if element.get("clef.shape"):
        out["clef"] = (element.get("clef.shape"), _int(element.get("clef.line"), 2), element.get("clef.dis"),
                       element.get("clef.dis.place"))
    if "meter" in out:
        count = sum(_int(x) for x in str(out["meter"][0]).split("+"))
        unit = _int(out["meter"][1], 4)
        out["meter"] = (count, unit) if 1 <= count <= 64 and unit in (1, 2, 4, 8, 16, 32, 64) else None
        if out["meter"] is None:
            del out["meter"]
    return out


def _clef_name(spec) -> str:
    shape, line, dis, place = spec
    octave = 0
    if dis in ("8", "15"):
        octave = (-1 if place != "above" else 1) * (1 if dis == "8" else 2)
    return clef_from(shape, line, octave)


def _label(element: ElementTree.Element) -> str:
    if element.get("label"):
        return element.get("label").strip()
    for child in element:
        if _local(child.tag) == "label":
            return "".join(child.itertext()).strip()
    return ""
