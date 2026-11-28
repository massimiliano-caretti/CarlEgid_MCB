"""
Screenplays in the standard format: Fountain (.fountain, plain text, https://fountain.io/syntax) and Final Draft
(.fdx, XML) read and written, as one list of elements.

Fountain rules followed: the title page ("Key: value" lines at the top), scene headings (INT / EXT / EST / INT./EXT /
I/E, or forced with a leading "."), optional scene numbers "#12#", characters (an upper-case line before dialogue, or
forced with "@", extensions such as (V.O.) / (CONT'D), dual dialogue "^"), parentheticals, transitions ("CUT TO:" or
forced ">"), centred text ">...<", sections "#", synopses "=", notes [[...]], boneyard /* ... */, page breaks "===",
lyrics "~", forced action "!".

Page length: the industry estimate of one page = 55 lines of 12-point Courier, with the standard column widths (action
61 characters, dialogue 35, parentheticals 26, one blank line between elements); scene lengths in EIGHTHS of a page
(at least 1/8), as on a breakdown sheet, and the runtime at the conventional one page = one minute. These are
estimates by rule, and the result says so.
"""

from __future__ import annotations

import re
import textwrap
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.arts.film import FilmError
from engine.formats.common.budget import check_size

LINES_PER_PAGE = 55
WIDTHS = {"action": 61, "dialogue": 35, "parenthetical": 26, "character": 38, "scene_heading": 61,
          "transition": 61, "centered": 61, "lyrics": 35}
MAX_SCRIPT_BYTES = 8 * 1024 * 1024

HEADING = re.compile(r"^(?:int|ext|est|int\.?/ext|i/e)[. ]", re.IGNORECASE)
SCENE_NUMBER = re.compile(r"\s*#([\w.\-]+)#\s*$")
TRANSITION = re.compile(r"^[A-Z0-9 .'\-]+TO:$")
CHARACTER = re.compile(r"^(?=.*[A-Z])[A-Z0-9 ._\-'À-ÖØ-Þ]+(?:\s*\([^)]*\))*\s*\^?$")
EXTENSION = re.compile(r"\s*\(([^)]*)\)")
NOTE = re.compile(r"\[\[(.*?)\]\]", re.DOTALL)
BONEYARD = re.compile(r"/\*.*?\*/", re.DOTALL)
EMPHASIS = re.compile(r"(\*{1,3}|_)(?=\S)(.+?)(?<=\S)\1")
TIME_WORDS = ("DAY", "NIGHT", "MORNING", "EVENING", "AFTERNOON", "DAWN", "DUSK", "SUNSET", "SUNRISE", "CONTINUOUS",
              "LATER", "MOMENTS LATER", "SAME", "GIORNO", "NOTTE", "MATTINA", "SERA", "POMERIGGIO", "ALBA", "TRAMONTO")
FDX_TYPES = {"scene_heading": "Scene Heading", "action": "Action", "character": "Character", "dialogue": "Dialogue",
             "parenthetical": "Parenthetical", "transition": "Transition", "centered": "Action",
             "lyrics": "Dialogue", "section": "General", "synopsis": "General", "page_break": "General"}
FDX_KINDS = {"scene heading": "scene_heading", "action": "action", "character": "character", "dialogue": "dialogue",
             "parenthetical": "parenthetical", "transition": "transition", "shot": "action", "general": "action",
             "cast list": "action", "new act": "section", "end of act": "section"}


@dataclass
class Element:
    kind: str                        # scene_heading, action, character, dialogue, parenthetical, transition,
    text: str                        # centered, lyrics, section, synopsis, page_break
    scene: int = 0                   # 1-based index of the scene it belongs to (0 = before the first heading)
    number: str = ""                 # scene number of a heading (#12#)
    extension: str = ""              # character extension: V.O., O.S., CONT'D
    dual: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class Scene:
    index: int
    heading: str
    number: str = ""
    int_ext: str = ""
    location: str = ""
    time: str = ""
    elements: list[Element] = field(default_factory=list)
    lines: int = 0

    @property
    def eighths(self) -> int:
        return max(1, int(round(self.lines * 8 / LINES_PER_PAGE)))

    def speaking(self) -> list[str]:
        seen: dict[str, None] = {}
        for element in self.elements:
            if element.kind == "character":
                seen.setdefault(element.text, None)
        return list(seen)


@dataclass
class Screenplay:
    title_page: dict[str, str] = field(default_factory=dict)
    elements: list[Element] = field(default_factory=list)
    scenes: list[Scene] = field(default_factory=list)

    @property
    def title(self) -> str:
        return self.title_page.get("Title", "").replace("\n", " ").strip()

    def characters(self) -> list[str]:
        seen: dict[str, None] = {}
        for element in self.elements:
            if element.kind == "character":
                seen.setdefault(element.text, None)
        return list(seen)


def eighths_text(eighths: int) -> str:
    pages, rest = divmod(int(eighths), 8)
    if not rest:
        return str(pages)
    return f"{pages} {rest}/8" if pages else f"{rest}/8"


# --------------------------------------------------------------------------- #
# Fountain
# --------------------------------------------------------------------------- #

def _title_page(lines: list[str]) -> tuple[dict[str, str], int]:
    if not lines or not re.match(r"^[A-Za-z][\w ]*:", lines[0]):
        return {}, 0
    page: dict[str, str] = {}
    key = ""
    index = 0
    for index, line in enumerate(lines):
        if not line.strip():
            return page, index + 1
        match = re.match(r"^([A-Za-z][\w ]*):\s*(.*)$", line)
        if match and not line.startswith((" ", "\t")):
            key = match.group(1).strip().title()
            page[key] = match.group(2).strip()
        elif key:
            page[key] = (page[key] + "\n" + line.strip()).strip()
        else:
            return {}, 0
    return page, len(lines)


def _clean(text: str) -> str:
    return EMPHASIS.sub(r"\2", text).replace("\\*", "*").replace("\\_", "_")


def parse_fountain(text: str) -> Screenplay:
    if len(text.encode("utf-8", "ignore")) > MAX_SCRIPT_BYTES:
        raise FilmError("the screenplay is larger than 8 MB")
    text = BONEYARD.sub("", text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿"))
    lines = text.split("\n")
    title_page, start = _title_page(lines)
    script = Screenplay(title_page=title_page)
    elements = script.elements
    scene = 0
    in_dialogue = False
    index = start
    while index < len(lines):
        raw = lines[index]
        notes = [n.strip() for n in NOTE.findall(raw)]
        line = NOTE.sub("", raw).rstrip()
        stripped = line.strip()
        before_blank = index == start or not lines[index - 1].strip()
        after_blank = index + 1 >= len(lines) or not lines[index + 1].strip()
        index += 1
        if not stripped:
            in_dialogue = False
            if notes and elements:
                elements[-1].notes += notes
            continue
        if in_dialogue:
            kind = "parenthetical" if stripped.startswith("(") and stripped.endswith(")") else "dialogue"
            if kind == "dialogue" and elements[-1].kind == "dialogue":
                elements[-1].text += "\n" + _clean(stripped)
                elements[-1].notes += notes
            else:
                elements.append(Element(kind, _clean(stripped), scene, notes=notes))
            continue
        if re.fullmatch(r"={3,}", stripped):
            elements.append(Element("page_break", "", scene))
            continue
        if stripped.startswith("#"):
            elements.append(Element("section", stripped.lstrip("#").strip(), scene, notes=notes))
            continue
        if stripped.startswith("=") and not stripped.startswith("=="):
            elements.append(Element("synopsis", stripped[1:].strip(), scene, notes=notes))
            continue
        if stripped.startswith("~"):
            elements.append(Element("lyrics", stripped[1:].strip(), scene, notes=notes))
            continue
        if stripped.startswith(">") and stripped.endswith("<"):
            elements.append(Element("centered", _clean(stripped[1:-1].strip()), scene, notes=notes))
            continue
        if stripped.startswith("!"):
            elements.append(Element("action", _clean(stripped[1:]), scene, notes=notes))
            _absorb_action(lines, index, elements)
            index = _skip_paragraph(lines, index)
            continue
        forced_heading = stripped.startswith(".") and not stripped.startswith("..")
        if before_blank and (forced_heading or HEADING.match(stripped)):
            heading = stripped[1:] if forced_heading else stripped
            number = ""
            match = SCENE_NUMBER.search(heading)
            if match:
                number, heading = match.group(1), heading[:match.start()]
            scene += 1
            elements.append(Element("scene_heading", heading.strip().upper() if not forced_heading else heading.strip(),
                                    scene, number=number, notes=notes))
            continue
        if stripped.startswith(">") or (before_blank and after_blank and TRANSITION.match(stripped)):
            elements.append(Element("transition", stripped.lstrip(">").strip(), scene, notes=notes))
            continue
        forced_character = stripped.startswith("@")
        if before_blank and not after_blank and (forced_character or CHARACTER.match(stripped)):
            name = stripped[1:] if forced_character else stripped
            dual = name.endswith("^")
            name = name.rstrip("^").strip()
            extensions = [e.strip() for e in EXTENSION.findall(name)]
            name = EXTENSION.sub("", name).strip()
            elements.append(Element("character", name.upper() if not forced_character else name, scene,
                                    extension=", ".join(extensions), dual=dual, notes=notes))
            in_dialogue = True
            continue
        if elements and elements[-1].kind == "action" and not before_blank:
            elements[-1].text += "\n" + _clean(line)
            elements[-1].notes += notes
        else:
            elements.append(Element("action", _clean(line), scene, notes=notes))
    _build_scenes(script)
    return script


def _absorb_action(lines: list[str], index: int, elements: list[Element]) -> None:
    while index < len(lines) and lines[index].strip():
        elements[-1].text += "\n" + _clean(NOTE.sub("", lines[index]).rstrip())
        index += 1


def _skip_paragraph(lines: list[str], index: int) -> int:
    while index < len(lines) and lines[index].strip():
        index += 1
    return index


def _split_heading(heading: str) -> tuple[str, str, str]:
    text = heading.strip().lstrip(".").strip()
    match = re.match(r"^(INT\.?/EXT\.?|INT/EXT|I/E\.?|INT\.?|EXT\.?|EST\.?)\s*(.*)$", text, re.IGNORECASE)
    if not match:
        return "", text, ""
    prefix = match.group(1).upper().rstrip(".")
    int_ext = {"INT": "INT", "EXT": "EXT", "EST": "EXT"}.get(prefix, "INT/EXT")
    rest = match.group(2).strip()
    location, time = rest, ""
    parts = re.split(r"\s+[-–—]\s+", rest)
    if len(parts) > 1:
        location, time = " - ".join(parts[:-1]).strip(), parts[-1].strip().upper()
    else:
        for word in sorted(TIME_WORDS, key=len, reverse=True):
            if rest.upper().endswith(" " + word):
                location, time = rest[:-len(word)].strip(" -"), word
                break
    return int_ext, location.upper(), time


def element_lines(element: Element) -> int:
    """Printed lines of an element plus the blank line after it (the page estimate)."""
    if element.kind in ("section", "synopsis", "page_break"):
        return 0
    width = WIDTHS.get(element.kind, 61)
    count = 0
    for paragraph in element.text.split("\n"):
        count += max(1, len(textwrap.wrap(paragraph, width)) if paragraph.strip() else 1)
    if element.kind in ("character", "parenthetical", "dialogue"):
        return count               # the blank line comes after the whole speech
    return count + 1


def _build_scenes(script: Screenplay) -> None:
    current: Scene | None = None
    previous_kind = ""
    for element in script.elements:
        if element.kind == "scene_heading":
            int_ext, location, time = _split_heading(element.text)
            current = Scene(len(script.scenes) + 1, element.text, element.number, int_ext, location, time)
            script.scenes.append(current)
        if current is None:
            previous_kind = element.kind
            continue
        current.elements.append(element)
        current.lines += element_lines(element)
        if previous_kind in ("dialogue", "parenthetical") and element.kind not in ("dialogue", "parenthetical"):
            current.lines += 1
        previous_kind = element.kind
    if previous_kind in ("dialogue", "parenthetical") and current is not None:
        current.lines += 1


def write_fountain(script: Screenplay) -> str:
    out: list[str] = []
    for key, value in script.title_page.items():
        first, *rest = value.split("\n")
        out.append(f"{key}: {first}")
        out += [f"    {line}" for line in rest]
    if script.title_page:
        out.append("")
    previous = ""
    for element in script.elements:
        speech = element.kind in ("dialogue", "parenthetical")
        if not (speech and previous in ("character", "dialogue", "parenthetical")) and out and out[-1] != "":
            out.append("")
        if element.kind == "scene_heading":
            heading = element.text if HEADING.match(element.text) else "." + element.text
            out.append(heading + (f" #{element.number}#" if element.number else ""))
        elif element.kind == "character":
            name = element.text if CHARACTER.match(element.text) else "@" + element.text
            out.append(name + (f" ({element.extension})" if element.extension else "") + (" ^" if element.dual else ""))
        elif element.kind == "transition":
            out.append(element.text if TRANSITION.match(element.text) else "> " + element.text)
        elif element.kind == "centered":
            out.append(f"> {element.text} <")
        elif element.kind == "section":
            out.append("# " + element.text)
        elif element.kind == "synopsis":
            out.append("= " + element.text)
        elif element.kind == "lyrics":
            out.append("~" + element.text)
        elif element.kind == "page_break":
            out.append("===")
        elif element.kind == "action":
            text = element.text
            first = text.split("\n", 1)[0].strip()
            needs_force = bool(HEADING.match(first) or (CHARACTER.match(first) and "\n" in text)
                               or TRANSITION.match(first))
            out.append(("!" if needs_force else "") + text)
        else:
            out.append(element.text)
        for note in element.notes:
            out[-1] += f" [[{note}]]"
        previous = element.kind
    return "\n".join(out).strip() + "\n"


# --------------------------------------------------------------------------- #
# Final Draft (.fdx)
# --------------------------------------------------------------------------- #

def parse_fdx(data: bytes) -> Screenplay:
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    if len(data) > MAX_SCRIPT_BYTES:
        raise FilmError("the screenplay is larger than 8 MB")
    try:
        root = safe_xml(data)
    except UnsafeDocument as exc:
        raise FilmError(f"FDX refused: {exc}") from exc
    except ET.ParseError as exc:
        raise FilmError(f"not a valid FDX file: {exc}") from exc
    if root.tag != "FinalDraft":
        raise FilmError("not a Final Draft file (no <FinalDraft> root)")
    script = Screenplay()
    title = root.find("TitlePage/Content")
    if title is not None:
        texts = [_fdx_text(p) for p in title.findall("Paragraph")]
        texts = [t for t in texts if t.strip()]
        if texts:
            script.title_page["Title"] = texts[0]
            if len(texts) > 1:
                script.title_page["Credit"] = "\n".join(texts[1:])
    content = root.find("Content")
    scene = 0
    for paragraph in (content.iter("Paragraph") if content is not None else []):
        if paragraph.find("DualDialogue") is not None:
            continue                                     # its inner paragraphs are visited by iter()
        kind = FDX_KINDS.get(str(paragraph.get("Type") or "Action").strip().lower(), "action")
        text = _fdx_text(paragraph)
        if kind == "scene_heading":
            scene += 1
            script.elements.append(Element(kind, text.strip().upper(), scene, number=str(paragraph.get("Number") or "")))
        elif kind == "character":
            extensions = [e.strip() for e in EXTENSION.findall(text)]
            script.elements.append(Element(kind, EXTENSION.sub("", text).strip().upper(), scene,
                                           extension=", ".join(extensions)))
        elif kind in ("dialogue", "parenthetical") and script.elements and \
                script.elements[-1].kind == kind == "dialogue":
            script.elements[-1].text += "\n" + text
        elif text.strip() or kind == "action":
            if text.strip():
                script.elements.append(Element(kind, text.strip(), scene))
    _build_scenes(script)
    return script


def _fdx_text(paragraph) -> str:
    return "".join("".join(node.itertext()) for node in paragraph.findall("Text"))


def write_fdx(script: Screenplay) -> str:
    root = ET.Element("FinalDraft", DocumentType="Script", Template="No", Version="5")
    content = ET.SubElement(root, "Content")
    for element in script.elements:
        if element.kind in ("page_break",):
            continue
        attributes = {"Type": FDX_TYPES.get(element.kind, "Action")}
        if element.kind == "scene_heading" and element.number:
            attributes["Number"] = element.number
        if element.kind == "centered":
            attributes["Alignment"] = "Center"
        paragraph = ET.SubElement(content, "Paragraph", attributes)
        text = element.text
        if element.kind == "character" and element.extension:
            text += f" ({element.extension})"
        ET.SubElement(paragraph, "Text").text = text
    if script.title_page:
        title = ET.SubElement(ET.SubElement(root, "TitlePage"), "Content")
        for key in ("Title", "Credit", "Author", "Authors", "Source", "Draft Date", "Contact"):
            if key in script.title_page:
                for line in script.title_page[key].split("\n"):
                    paragraph = ET.SubElement(title, "Paragraph", Alignment="Center", Type="General")
                    ET.SubElement(paragraph, "Text").text = line
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n' + ET.tostring(root, encoding="unicode") + "\n"


# --------------------------------------------------------------------------- #
# Loading, statistics
# --------------------------------------------------------------------------- #

def load(path: Path | None = None, text: str = "") -> Screenplay:
    if path is not None:
        if not path.is_file():
            raise FilmError(f"{path} does not exist")
        check_size(path, MAX_SCRIPT_BYTES, FilmError, "the screenplay is larger than 8 MB")
        data = path.read_bytes()
        if path.suffix.lower() == ".fdx" or data.lstrip()[:200].find(b"<FinalDraft") >= 0:
            return parse_fdx(data)
        return parse_fountain(data.decode("utf-8", errors="replace"))
    if not text.strip():
        raise FilmError("give the path of a .fountain / .fdx file or the screenplay text")
    if text.lstrip().startswith("<?xml") or "<FinalDraft" in text[:500]:
        return parse_fdx(text.encode("utf-8"))
    return parse_fountain(text)


def stats(script: Screenplay) -> dict:
    lines = sum(scene.lines for scene in script.scenes)
    eighths = sum(scene.eighths for scene in script.scenes)
    words: dict[str, int] = {}
    speeches: dict[str, int] = {}
    current = ""
    for element in script.elements:
        if element.kind == "character":
            current = element.text
            speeches[current] = speeches.get(current, 0) + 1
        elif element.kind == "dialogue" and current:
            words[current] = words.get(current, 0) + len(element.text.split())
        elif element.kind not in ("parenthetical",):
            current = ""
    dialogue_words = sum(words.values())
    action_words = sum(len(e.text.split()) for e in script.elements if e.kind == "action")
    total_words = dialogue_words + action_words
    pages = lines / LINES_PER_PAGE
    locations: dict[str, int] = {}
    for scene in script.scenes:
        locations[scene.location or scene.heading] = locations.get(scene.location or scene.heading, 0) + scene.eighths
    return {
        "title": script.title, "scenes": len(script.scenes), "pages_estimate": round(pages, 2),
        "eighths_total": eighths_text(eighths), "runtime_estimate_min": round(pages, 1),
        "characters": [{"name": n, "speeches": speeches.get(n, 0), "dialogue_words": words.get(n, 0)}
                       for n in sorted(speeches, key=lambda n: -words.get(n, 0))],
        "dialogue_share": round(dialogue_words / total_words, 3) if total_words else 0.0,
        "int_ext": {k: sum(1 for s in script.scenes if s.int_ext == k) for k in ("INT", "EXT", "INT/EXT")},
        "day_night": _day_night(script.scenes),
        "locations_by_eighths": [{"location": k, "eighths": eighths_text(v)}
                                 for k, v in sorted(locations.items(), key=lambda kv: -kv[1])][:40],
        "method": f"page estimate: {LINES_PER_PAGE} lines per page of 12-point Courier, standard column widths; "
                  "runtime: one page = one minute (a convention, not a measurement)",
    }


def _day_night(scenes: list[Scene]) -> dict:
    counts: dict[str, int] = {}
    for scene in scenes:
        key = scene.time or "unspecified"
        counts[key] = counts.get(key, 0) + 1
    return counts


def outline(script: Screenplay) -> list[dict]:
    rows = []
    for scene in script.scenes:
        synopsis = next((e.text for e in scene.elements if e.kind == "synopsis"), "")
        action = next((e.text for e in scene.elements if e.kind == "action"), "")
        rows.append({"scene": scene.number or str(scene.index), "heading": scene.heading,
                     "int_ext": scene.int_ext, "location": scene.location, "time": scene.time,
                     "length": eighths_text(scene.eighths), "characters": scene.speaking(),
                     "summary": (synopsis or action).split("\n")[0][:160]})
    return rows


def dialogue_lines(script: Screenplay) -> list[dict]:
    """Every speech in order (scene, character, text): the targets of the rough cut."""
    out = []
    current = ""
    for element in script.elements:
        if element.kind == "character":
            current = element.text
        elif element.kind == "dialogue" and current:
            out.append({"line": len(out) + 1, "scene": element.scene, "character": current,
                        "text": " ".join(element.text.split())})
    return out
