"""
The closed HTML subset a document's Markdown may carry (kinds/document.py), and its strict allow-list sanitizer.
assets/doc_markup.js is the same code for the page's editor: the two give the same answer for every input (a node test
compares them, tests/unit/assistant/artifacts/kinds/test_doc_markup.py).

  text colour      <span style="color: #c5221f">words</span>
  highlight        <span style="background-color: #fef7c3">words</span>      (both in one span: color first)
  alignment        <div align="center">                                     (center, right or justify; left is the
                                                                             default and written as nothing)
                   ## A heading

                   A paragraph.

                   </div>
Nothing else: no other tag, attribute or CSS property, no other colour syntax (no url(), expression(), var(), comment,
escape or !important). A colour is a preset's name (PRESETS: written as that preset's colour), #rgb, #rrggbb or
rgb(r, g, b) (what a browser reports), always written as lowercase #rrggbb. Reading (markdown.py) and writing
(md_convert.js) go through the same rules: a <span>, <div> or <p> keeps only what is allowed and, when nothing is
left, loses its tags but keeps its content; any other tag, or one that is malformed or unpaired, stays text.

Dark theme: a preset has a dark variant of its own; any other colour is mixed with white (text) or black (highlight),
in steps of 5%, until it reads at 4.5:1 on the dark page (text) or under the dark page's ink (highlight); a text colour
too pale for the light page is darkened the same way. The rendered span carries the variants as custom properties
(--tc-light / --tc-dark, --hl-light / --hl-dark) that CSS applies with the theme; the colour as written stays the
span's own `color` (what Word, LibreOffice and the .md get).

  color(value, highlight=False)   "#rrggbb" or None
  style(text)                     the canonical style ("color: #..; background-color: #..") or ""
  align(value)                    "center" | "right" | "justify" | ""
  tag(text)                       the canonical tag, "" (allowed tag, nothing allowed in it: dropped) or None (text)
  clean(markdown)                 the Markdown with every allowed tag canonical (code left alone; for the source)
  variants(hex, highlight)        (light, dark) colours shown on the page
  rendered_span(style)            the opening <span> the page shows for a canonical style
"""

from __future__ import annotations

import re

# name: (text light, text dark, highlight light, highlight dark); text >= 4.5:1 on the light / dark page, the page's
# ink >= 4.5:1 on a highlight (tests/unit/assistant/artifacts/kinds/test_doc_markup.py checks every pair)
PRESETS = {
    "grey": ("#5f6368", "#bdc1c6", "#e8eaed", "#4a4d52"),
    "red": ("#c5221f", "#f28b82", "#fce8e6", "#6e2620"),
    "orange": ("#b45309", "#fbbc6a", "#fdebd3", "#6b3d12"),
    "yellow": ("#856404", "#fdd663", "#fef7c3", "#5c4f0e"),
    "green": ("#137333", "#81c995", "#e6f4ea", "#1f5332"),
    "teal": ("#00796b", "#6fd3c6", "#ddf3f0", "#16514a"),
    "blue": ("#1a5fb4", "#8ab4f8", "#e3eefc", "#1f4470"),
    "purple": ("#7b3fbf", "#c58af9", "#f1e7fd", "#4b3170"),
    "pink": ("#b80672", "#f78fc6", "#fde7f3", "#6a1f4a"),
}
ALIGNS = ("center", "right", "justify")
LIGHT_BG, DARK_BG = "#f9f9f7", "#262624"           # the pages' backgrounds (theme.py, office.css): the harder ones
LIGHT_INK, DARK_INK = "#28251f", "#ece8e0"         # the pages' inks over a highlight: the harder ones
MIN_CONTRAST = 4.5
_TEXT_DARK = {light: dark for light, dark, _, _ in PRESETS.values()}
_FILL_DARK = {light: dark for _, _, light, dark in PRESETS.values()}

# explicit ASCII classes only (no \s, \d or re.I over Unicode): assets/doc_markup.js reads them the same way
_WS = "[ \\t\\n\\r\\f]"
_NAME = "[^ \\t\\n\\r\\f=<>/\"'`]+"
_BARE = "[^ \\t\\n\\r\\f\"'=<>`]+"
_HEX = re.compile(r"#([0-9a-f]{3}|[0-9a-f]{6})")
_RGB = re.compile(rf"rgb\({_WS}*([0-9]{{1,3}}){_WS}*,{_WS}*([0-9]{{1,3}}){_WS}*,{_WS}*([0-9]{{1,3}}){_WS}*\)")
_ATTRS = rf"(?:{_WS}+{_NAME}(?:{_WS}*={_WS}*(?:\"[^\"<>]*\"|'[^'<>]*'|{_BARE}))?)*"
_TAG = re.compile(rf"<(/?)([Ss][Pp][Aa][Nn]|[Dd][Ii][Vv]|[Pp])({_ATTRS}){_WS}*>")
_ATTR = re.compile(rf"{_WS}+({_NAME})(?:{_WS}*={_WS}*(?:\"([^\"<>]*)\"|'([^'<>]*)'|({_BARE})))?")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INLINE_CODE = re.compile(r"(`+)(?:(?!\n[ \t]*\n)[\s\S])+?(?<!`)\1(?!`)")


def _strip(text: str) -> str:
    return text.strip(" \t\n\r\f")


def color(value: str, highlight: bool = False) -> str | None:
    """The colour as lowercase #rrggbb, None when it is not one of the allowed forms."""
    text = _strip(str(value or "")).lower()
    if text in PRESETS:
        return PRESETS[text][2 if highlight else 0]
    found = _HEX.fullmatch(text)
    if found:
        digits = found.group(1)
        return "#" + ("".join(c * 2 for c in digits) if len(digits) == 3 else digits)
    found = _RGB.fullmatch(text)
    if found and all(int(part) <= 255 for part in found.groups()):
        return "#" + "".join(f"{int(part):02x}" for part in found.groups())
    return None


def style(text: str) -> str:
    """Only `color` and `background-color` with an allowed colour; the last valid one of each wins (as in CSS)."""
    found: dict[str, str] = {}
    for declaration in str(text or "").split(";"):
        name, colon, value = declaration.partition(":")
        name = _strip(name).lower()
        if not colon or name not in ("color", "background-color"):
            continue
        parsed = color(value, name == "background-color")
        if parsed:
            found[name] = parsed
    return "; ".join(f"{name}: {found[name]}" for name in ("color", "background-color") if name in found)


def align(value: str) -> str:
    text = _strip(str(value or "")).lower()
    return text if text in ALIGNS else ""


def _attributes(text: str) -> dict[str, str] | None:
    found: dict[str, str] = {}
    at = 0
    for match in _ATTR.finditer(text):
        if match.start() != at:
            return None
        at = match.end()
        name = match.group(1).lower()
        if name not in found:                                   # the first one counts, as in a browser
            found[name] = next((group for group in match.groups()[1:] if group is not None), "")
    return found if _strip(text[at:]) == "" else None


def _block_align(attributes: dict[str, str]) -> str:
    """align="center", else a style's text-align (the last valid one)."""
    if "align" in attributes:
        return align(attributes["align"])
    chosen = ""
    for declaration in attributes.get("style", "").split(";"):
        name, colon, value = declaration.partition(":")
        if colon and _strip(name).lower() == "text-align" and align(value):
            chosen = align(value)
    return chosen


def tag(text: str) -> str | None:
    """One tag as it may stay: the canonical form, "" when the tag is allowed but nothing in it is (dropped, its
    content kept), None when it is not an allowed tag at all (left as text)."""
    found = _TAG.fullmatch(str(text or ""))
    if not found:
        return None
    closing, name, rest = found.group(1), found.group(2).lower(), found.group(3)
    if closing:
        return None if _strip(rest) else ("</span>" if name == "span" else "</div>")
    attributes = _attributes(rest)
    if attributes is None:
        return None
    if name == "span":
        kept = style(attributes.get("style", ""))
        return f'<span style="{kept}">' if kept else ""
    kept = _block_align(attributes)
    return f'<div align="{kept}">' if kept else ""


def _code_spans(text: str) -> list[tuple[int, int]]:
    """Where code is: fenced blocks (line by line) and `inline code` (not across a blank line)."""
    spans: list[tuple[int, int]] = []
    at, fence, fence_start = 0, "", 0
    for line in re.findall(r"[^\n]*\n|[^\n]+$", text):
        found = _FENCE.match(line)
        if fence:
            if found and found.group(1)[0] == fence[0] and len(found.group(1)) >= len(fence):
                spans.append((fence_start, at + len(line)))
                fence = ""
        elif found:
            fence, fence_start = found.group(1), at
        at += len(line)
    if fence:
        spans.append((fence_start, len(text)))
    inline: list[tuple[int, int]] = []
    last = 0
    for start, end in spans + [(len(text), len(text))]:
        inline += [(last + m.start(), last + m.end()) for m in _INLINE_CODE.finditer(text[last:start])]
        last = end
    return sorted(spans + inline)


def _escaped(text: str, at: int) -> bool:
    slashes = 0
    while at - slashes - 1 >= 0 and text[at - slashes - 1] == "\\":
        slashes += 1
    return slashes % 2 == 1


def clean(markdown: str) -> str:
    """The Markdown with each allowed tag that pairs up (outside code, not escaped) in its canonical form or dropped
    (its content kept); an unpaired or unknown tag stays as written (the page shows it as text)."""
    text = str(markdown or "")
    code = _code_spans(text)
    pieces: list[str] = []
    stack: list[tuple[str, int, str, str]] = []      # (span | div, index in pieces, as written, canonical)
    at, skip = 0, 0
    for match in _TAG.finditer(text):
        while skip < len(code) and code[skip][1] <= match.start():
            skip += 1
        if skip < len(code) and code[skip][0] <= match.start() or _escaped(text, match.start()):
            continue
        made = tag(match.group(0))
        if made is None:
            continue
        pieces.append(text[at:match.start()])
        at = match.end()
        family = "span" if match.group(2).lower() == "span" else "div"
        if not match.group(1):
            stack.append((family, len(pieces), match.group(0), made))
            pieces.append(made)
            continue
        opened = next((i for i in range(len(stack) - 1, -1, -1) if stack[i][0] == family), None)
        if opened is None:
            pieces.append(match.group(0))                # a closing without its opening: as written
            continue
        for _, index, written, _ in stack[opened + 1:]:   # openings inside it never closed: as written
            pieces[index] = written
        pieces.append(made if stack[opened][3] else "")
        del stack[opened:]
    for _, index, written, _ in stack:
        pieces[index] = written
    pieces.append(text[at:])
    return "".join(pieces)


# ----- what the page shows ------------------------------------------------------------------------------------------

def _channel(value: float) -> float:
    value /= 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def luminance(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(one: str, two: str) -> float:
    a, b = luminance(one), luminance(two)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _mix(hex_colour: str, toward: int, step: int) -> str:
    parts = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    return "#" + "".join(f"{(part * (20 - step) + toward * step + 10) // 20:02x}" for part in parts)


def _readable(hex_colour: str, other: str, toward: int) -> str:
    """The colour mixed toward white (255) or black (0), 5% a step, until it reads at MIN_CONTRAST with `other`."""
    for step in range(21):
        mixed = _mix(hex_colour, toward, step)
        if contrast(mixed, other) >= MIN_CONTRAST:
            return mixed
    return _mix(hex_colour, toward, 20)


def variants(hex_colour: str, highlight: bool = False) -> tuple[str, str]:
    """(light, dark): what the page shows of a canonical colour in each theme."""
    if highlight:
        dark = _FILL_DARK.get(hex_colour) or _readable(hex_colour, DARK_INK, 0)
        return _readable(hex_colour, LIGHT_INK, 255), dark
    dark = _TEXT_DARK.get(hex_colour) or _readable(hex_colour, DARK_BG, 255)
    return _readable(hex_colour, LIGHT_BG, 0), dark


def rendered_span(canonical: str) -> str:
    """The opening <span> of a canonical style, with the theme variants the page's CSS applies (DOCUMENT_CSS)."""
    found = dict(part.split(": ") for part in canonical.split("; ")) if canonical else {}
    extra = []
    for name, prefix in (("color", "tc"), ("background-color", "hl")):
        if name in found:
            light, dark = variants(found[name], name == "background-color")
            if light != found[name]:
                extra.append(f"--{prefix}-light: {light}")
            extra.append(f"--{prefix}-dark: {dark}")
    return f'<span style="{"; ".join([canonical, *extra])}">'


CSS = """main.document [style*="--tc-light"] { color: var(--tc-light) !important; }
main.document [style*="--hl-light"] { background-color: var(--hl-light) !important; }
@media screen and (prefers-color-scheme: dark) { :root:not([data-theme="light"]) main.document [style*="--tc-dark"] {
  color: var(--tc-dark) !important; } :root:not([data-theme="light"]) main.document [style*="--hl-dark"] {
  background-color: var(--hl-dark) !important; } }
@media screen { :root[data-theme="dark"] main.document [style*="--tc-dark"] { color: var(--tc-dark) !important; }
  :root[data-theme="dark"] main.document [style*="--hl-dark"] { background-color: var(--hl-dark) !important; } }
main.document span[style*="background-color"] { padding: 0 .05em; border-radius: 2px;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }
"""
