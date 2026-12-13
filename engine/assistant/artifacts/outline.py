"""
Large artifacts read in sections (docs/ARTIFACTS.md §6 "Large artifacts"): instead of the first few thousand
characters of a long file, the model gets its OUTLINE, and reads only the part a change needs.

  sections(path, text)        [Section(id, title, level, start, end, chars)], in order, every line of the file in
                              a section; a deeper one (level 2, 3...) lies inside its parent; by the file's type:
                                Markdown     its headings (outside code fences); the text above the first one
                                HTML, SVG    the elements of <head> worth naming (style, script) and the top-level
                                             elements of <body> (of <svg>), one level deeper when one element holds
                                             nearly everything (a single <main> or <div id="app">)
                                Python       top-level functions and classes (decorators included), the code between
                                JS / TS / other code   top-level declarations at the start of a line (function,
                                             class, const, export, def, fn, struct...)
                                CSV          the header and the rows in blocks of CSV_ROWS
                                a sheet.json its sheets (read as CSV: the formulas as =...)
                                anything else (JSON, Mermaid, text)   blocks of BLOCK_LINES lines, SPLIT_CHARS chars
                              a section over SPLIT_CHARS is cut into blocks of lines too
  outline_text(path, text)    "§3 <h2> Pricing · lines 40-88 · 2,140 chars" lines, with the file's size first
  read_part(path, text, part) (label, text) of "outline", a section ("3", "§3", its title) or a line range
                              ("120-180"); ValueError with one short line when the part names nothing
  large_view(path, text)      the turn note's view of a source over LARGE_CHARS: its outline (None below)
  reading(path, text, part)   artifact_read's lines: the part asked for, or the outline and the file's beginning
"""

from __future__ import annotations

import ast
import csv
import io
import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser

NOTE = ("its outline only, the file is large: artifact_read with part='§N', a title or lines 'a-b' reads a part; "
        "read it before edits (their old text is copied from it)")
LARGE_CHARS = 6000              # = chat_turn.MAX_NOTE_SOURCE_CHARS: above it the note gives the outline
MAX_PART_CHARS = 20_000         # = service.MAX_READ_CHARS: a part longer than this is cut (with the next range named)
MAX_SECTIONS = 120              # the outline lists at most this many (the rest folded into the last line)
SPLIT_CHARS = 12_000
BLOCK_LINES = 150
CSV_ROWS = 200
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_RANGE = re.compile(r"^\s*(?:lines?\s*)?(\d+)\s*(?:-|–|:|\.\.|to)\s*(\d+)\s*$", re.I)
_SECTION = re.compile(r"^\s*(?:§|#|section\s*|part\s*)?(\d+)\s*$", re.I)
_DECLARATION = re.compile(
    r"^(?:export\s+)?(?:default\s+)?(?:pub(?:\(\w+\))?\s+)?(?:async\s+)?(?:static\s+)?"
    r"(function\*?|class|const|let|var|interface|type|enum|def|fn|func|struct|impl|trait|module|namespace|mod|"
    r"object|record|procedure|sub)\s+([A-Za-z_$][\w$]*)")
_C_FUNCTION = re.compile(r"^[A-Za-z_][\w:<>,\*&\s]*?\b([A-Za-z_]\w*)\s*\([^;]*\)\s*(?:const\s*)?\{?\s*$")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
_NAMED_HEAD = {"style", "script", "template"}
CODE_SUFFIXES = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".rs", ".go", ".c", ".h", ".cpp", ".hpp", ".java",
                 ".kt", ".rb", ".php", ".sh", ".swift", ".cs", ".lua", ".r", ".jl", ".hs", ".scala", ".sql", ".css")


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    level: int
    start: int                  # first line, 1-based
    end: int                    # last line, inclusive
    chars: int


def _lines(text: str) -> list[str]:
    return text.split("\n")


def _chars(lines: list[str], start: int, end: int) -> int:
    return sum(len(line) + 1 for line in lines[start - 1:end])


def _short(text: str, limit: int = 60) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


# --------------------------------------------------------------------------- the spans of each file type
def _markdown(lines: list[str]) -> list[tuple[str, int, int]]:
    found, fenced = [], False
    for number, line in enumerate(lines, 1):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        match = None if fenced else _HEADING.match(line)
        if match:
            found.append((f"{match.group(1)} {match.group(2)}", len(match.group(1)), number))
    ends = []
    for index, (title, level, start) in enumerate(found):          # a heading holds its sub-headings
        after = next((other[2] for other in found[index + 1:] if other[1] <= level), len(lines) + 1)
        ends.append((title, level, start, after - 1))
    return ends


class _Tree(HTMLParser):
    """Elements with their lines, as written (no repair beyond closing what the file left open)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = {"tag": "#root", "attrs": {}, "start": 1, "end": 0, "children": [], "text": ""}
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = {"tag": tag, "attrs": dict(attrs), "start": self.getpos()[0], "end": self.getpos()[0], "children": [],
                "text": ""}
        self.stack[-1]["children"].append(node)
        if tag not in _VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1]["children"].append({"tag": tag, "attrs": dict(attrs), "start": self.getpos()[0],
                                           "end": self.getpos()[0], "children": [], "text": ""})

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index]["tag"] == tag:
                for node in self.stack[index:]:
                    node["end"] = max(node["end"], self.getpos()[0])
                del self.stack[index:]
                return

    def handle_data(self, data):
        for node in self.stack[1:]:
            if len(node["text"]) < 80:
                node["text"] += " " + data


def _label(node: dict) -> str:
    attrs = node["attrs"]
    name = f"<{node['tag']}"
    if attrs.get("id"):
        name += f" #{attrs['id']}"
    elif attrs.get("class"):
        name += " ." + str(attrs["class"]).split()[0]
    name += ">"
    text = _short(node["text"], 50) if node["tag"] not in ("style", "script") else ""
    return f"{name} {text}".strip()


def _html(text: str, lines: list[str]) -> list[tuple[str, int, int]]:
    tree = _Tree()
    try:
        tree.feed(text)
        tree.close()
    except (AssertionError, ValueError):
        return []
    last = len(lines)
    for node in tree.stack[1:]:                     # left open: they end with the file
        node["end"] = last

    def children(node: dict) -> list[dict]:
        return [child for child in node["children"] if child["tag"] not in ("meta", "link", "title", "base")]

    top = children(tree.root)
    document = next((node for node in top if node["tag"] == "html"), None)
    picked: list[tuple[dict, int]] = []
    for node in (children(document) if document else top):
        if node["tag"] == "head":
            picked += [(child, 1) for child in children(node) if child["tag"] in _NAMED_HEAD]
        elif node["tag"] in ("body", "svg") and children(node):
            inner = children(node)
            span = max(1, node["end"] - node["start"])
            big = [child for child in inner if child["end"] - child["start"] + 1 > 0.6 * span]
            for child in inner:
                picked.append((child, 1))
                if child in big and len(children(child)) >= 2:
                    picked += [(grand, 2) for grand in children(child)]
        else:
            picked.append((node, 1))
    return [(_label(node), level, node["start"], node["end"]) for node, level in picked]


def _python(text: str) -> list[tuple[str, int, int]] | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    found = []
    for node in tree.body:
        start = min([node.lineno] + [item.lineno for item in getattr(node, "decorator_list", [])])
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append((f"def {node.name}", 1, start))
        elif isinstance(node, ast.ClassDef):
            found.append((f"class {node.name}", 1, start))
        elif not found or found[-1][0] != "(module code)":
            found.append(("(module code)", 1, start))
    return found


def _code(lines: list[str]) -> list[tuple[str, int, int]]:
    found = []
    for number, line in enumerate(lines, 1):
        if not line or line[0] in " \t}/*#)]" or line.startswith(("import ", "from ", "use ", "#include", "package ")):
            continue
        match = _DECLARATION.match(line)
        if match:
            found.append((f"{match.group(1)} {match.group(2)}", 1, number))
            continue
        function = _C_FUNCTION.match(line)
        if function and not line.rstrip().endswith(";") and function.group(1) not in ("if", "for", "while", "switch"):
            found.append((f"{function.group(1)}()", 1, number))
    return found


def _csv(lines: list[str]) -> list[tuple[str, int, int]]:
    found = [("header", 1, 1)]
    for first in range(2, len(lines) + 1, CSV_ROWS):
        found.append((f"rows {first - 1}-{min(len(lines), first + CSV_ROWS - 1) - 1}", 1, first))
    return found


def _blocks(lines: list[str], start: int, end: int, level: int = 1) -> list[tuple[str, int, int, int]]:
    """Blocks of at most BLOCK_LINES lines and SPLIT_CHARS characters (a longer single line is a block alone)."""
    found, first, size = [], start, 0
    for number in range(start, end + 1):
        grown = size + len(lines[number - 1]) + 1
        if number > first and (number - first >= BLOCK_LINES or grown > SPLIT_CHARS):
            found.append(("block", level, first, number - 1))
            first, grown = number, len(lines[number - 1]) + 1
        size = grown
    return found + ([("block", level, first, end)] if first <= end else [])


def _spans(path: str, text: str, lines: list[str]) -> list[tuple[str, int, int]]:
    name = path.lower()
    if name.endswith((".md", ".markdown")):
        return _markdown(lines)
    if name.endswith((".html", ".htm", ".svg", ".xml")):
        return _html(text, lines)
    if name.endswith(".py"):
        found = _python(text)
        return found if found is not None else _code(lines)
    if name.endswith(CODE_SUFFIXES):
        return _code(lines)
    if name.endswith((".csv", ".tsv")):
        return _csv(lines)
    return []


def sections(path: str, text: str) -> list[Section]:
    """A section ends where its own content ends: a Markdown heading with its sub-headings, an element at its closing
    tag (so a section may hold the ones listed under it); the others at the next section."""
    lines = _lines(text)
    total = len(lines)
    spans = sorted({span[2]: span for span in _spans(path, text, lines) if 1 <= span[2] <= total}.values(),
                   key=lambda span: span[2])
    if not spans or spans[0][2] > 1:
        head = spans[0][2] - 1 if spans else total
        if not spans or any(line.strip() for line in lines[:head]):
            spans = ([("(top)", 1, 1)] if spans else _blocks(lines, 1, total)) + spans
        else:
            spans[0] = (spans[0][0], spans[0][1], 1) + tuple(spans[0][3:])
    found: list[Section] = []
    for index, span in enumerate(spans):
        title, level, start = span[:3]
        following = spans[index + 1][2] - 1 if index + 1 < len(spans) else total
        end = max(start, min(total, span[3])) if len(span) > 3 and span[3] else following
        leaf = index + 1 >= len(spans) or spans[index + 1][1] <= level
        size = _chars(lines, start, end)
        if leaf and size > SPLIT_CHARS and end > start:
            for part, (_, _, first, last) in enumerate(_blocks(lines, start, end)):
                found.append(Section("", f"{title} ({part + 1})", level, first, last, _chars(lines, first, last)))
        else:
            found.append(Section("", title, level, start, end, size))
    return [Section(str(number), section.title, section.level, section.start, section.end, section.chars)
            for number, section in enumerate(found, 1)]


# --------------------------------------------------------------------------- a sheet's book
def _book(path: str, text: str) -> list[dict] | None:
    if not path.endswith("sheet.json"):
        return None
    try:
        from engine.assistant.artifacts.kinds import sheet_model
        return list(sheet_model.load(text).get("sheets") or []) or None
    except (ValueError, TypeError, KeyError):
        return None


def _sheet_csv(sheet: dict) -> str:
    from engine.assistant.artifacts.kinds import sheet_model

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in sheet_model.grid(sheet):
        writer.writerow([(cell or {}).get("f") or sheet_model.shown(cell) for cell in row])
    return out.getvalue()


# --------------------------------------------------------------------------- what the model reads
def outline_text(path: str, text: str) -> str:
    lines = _lines(text)
    book = _book(path, text)
    if book is not None:
        rows = [f"§{number} sheet \"{sheet.get('name', number)}\" · {len(sheet.get('cells') or {})} cells"
                for number, sheet in enumerate(book, 1)]
        return "\n".join([f"{path}: {len(book)} sheets, {len(text):,} chars"] + rows)
    found = sections(path, text)
    rows = [f"{'  ' * (section.level - 1)}§{section.id} {_short(section.title, 70)} · lines "
            f"{section.start}-{section.end} · {section.chars:,} chars" for section in found[:MAX_SECTIONS]]
    if len(found) > MAX_SECTIONS:
        rows.append(f"… {len(found) - MAX_SECTIONS} more sections, lines {found[MAX_SECTIONS].start}-{len(lines)}")
    if path.endswith(".json"):                        # an object: its keys too (part=<key> reads one)
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if isinstance(value, dict):
            rows.append("keys: " + ", ".join(f"{key} ({len(json.dumps(item, ensure_ascii=False)):,} chars)"
                                             for key, item in list(value.items())[:40]))
    return "\n".join([f"{path}: {len(lines):,} lines, {len(text):,} chars"] + rows)


def _cut(label: str, lines: list[str], start: int, end: int, budget: int = MAX_PART_CHARS) -> tuple[str, str]:
    body, last = [], start - 1
    size = 0
    budget = max(2000, budget)
    for number in range(start, end + 1):
        line = lines[number - 1]
        if size + len(line) + 1 > budget and body:
            break
        if len(line) > budget:                          # one very long line (a minified file): its beginning only
            return (f"{label}, line {number} of {len(lines)}, its first {budget:,} of {len(line):,} chars",
                    line[:budget])
        body.append(line)
        size += len(line) + 1
        last = number
    more = f"; cut at line {last}: read part='{last + 1}-{end}' next" if last < end else ""
    return f"{label}, lines {start}-{last} of {len(lines)}{more}", "\n".join(body)


def read_part(path: str, text: str, part: str) -> tuple[str, str]:
    wanted = str(part or "").strip()
    if not wanted or wanted.lower() == "outline":
        return "outline", outline_text(path, text)
    lines = _lines(text)
    book = _book(path, text)
    if book is not None:
        number = _SECTION.match(wanted)
        index = int(number.group(1)) - 1 if number else next(
            (i for i, sheet in enumerate(book) if str(sheet.get("name", "")).lower() == wanted.lower()), -1)
        if not 0 <= index < len(book):
            names = ", ".join(str(sheet.get("name")) for sheet in book)
            raise ValueError(f"no sheet {wanted!r}: the book has {len(book)} ({names})")
        return f"sheet \"{book[index].get('name', index + 1)}\" as CSV", _sheet_csv(book[index])[:MAX_PART_CHARS]
    found = _RANGE.match(wanted)
    if found:
        start, end = sorted((int(found.group(1)), int(found.group(2))))
        if start > len(lines):
            raise ValueError(f"{path} has {len(lines)} lines: no line {start}")
        return _cut(f"{path}", lines, max(1, start), min(len(lines), end))
    every = sections(path, text)
    number = _SECTION.match(wanted)
    chosen = next((section for section in every if number and section.id == number.group(1)), None)
    if chosen is None and not number and path.endswith(".json"):
        try:
            return _json_key(path, text, wanted)                  # a key of a JSON object first
        except ValueError:
            pass
    if chosen is None and not number:
        key = wanted.lower().lstrip("#§ ").strip()
        named = [section for section in every if key and key in section.title.lower()]
        chosen = max(named, key=lambda section: section.level) if named else None     # the most specific one
    if chosen is None:
        if path.endswith(".json") and not number:
            return _json_key(path, text, wanted)
        raise ValueError(f"no section {wanted!r} in {path} (it has §1-§{len(every)}): read part='outline'")
    return _cut(f"§{chosen.id} {_short(chosen.title, 70)}", lines, chosen.start, chosen.end)


def _json_key(path: str, text: str, key: str) -> tuple[str, str]:
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, dict) or key not in value:
        raise ValueError(f"no section or key {key!r} in {path}: read part='outline'")
    return f"{path}: key {key!r}", json.dumps(value[key], ensure_ascii=False, indent=1)[:MAX_PART_CHARS]


def large_view(path: str, text: str) -> str | None:
    """The outline the turn note shows in place of a source over LARGE_CHARS; None for a smaller one."""
    return outline_text(path, text) if isinstance(text, str) and len(text) > LARGE_CHARS else None


def reading(path: str, text: str, part: str) -> list[str]:
    """What artifact_read shows: the part asked for, or (no part) the outline and the beginning of the file."""
    if part:
        label, body = read_part(path, text, part)
        return [f"--- {label} ---", body]
    listing = outline_text(path, text)
    lines = _lines(text)
    label, body = _cut(path, lines, 1, len(lines), MAX_PART_CHARS - len(listing))
    return ["--- outline (the file is large: read a part with part='§N', a title or lines 'a-b') ---", listing,
            f"--- {label} ---", body]
