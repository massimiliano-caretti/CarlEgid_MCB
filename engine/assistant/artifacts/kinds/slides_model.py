"""
The slides kind's deck model: the outline (slides.md or slides.json) read into one structure that the page, the
editor in the page (assets/slides_*.js) and the exports (pdf, pptx, odp, png) share.

  read(source) -> Deck      Deck(title, theme, accent, slides, format "md" | "json", system)
                            Slide(layout, regions {name: Markdown}, image, image_alt, notes, align, size, fit,
                                  background, styles {region: {"color": "#hex", "size": -2..3}})
  outline(source)           (deck title, [Outline(title, body, notes)]): the plain outline (labels, imports, md export)
  LAYOUTS                   {layout: its regions in order}; INLINE regions hold one line of inline Markdown, the
                            others Markdown blocks; image-text also holds the image
  THEMES                    the decks' own looks (slides_layouts.py has their colours)

slides.md: a new slide at every `# ` heading and every `---` line (outside code fences); a first heading of any level
is the slide's title; `Note:` / `Notes:` / `???` starts its speaker notes. Optional comment lines, never shown:
  <!-- layout: quote -->   <!-- align: center -->   <!-- size: 1 -->     (that slide; several with ";" in one comment)
  <!-- fit: cover -->      the image fills its frame, its edges cropped (by default it is shown whole: contain)
  <!-- background: #1f3a5f -->   the slide's own background colour (its text turns light or dark to stay readable)
  <!-- style: title color=#b91c1c size=2, body size=-1 -->   a text box's colour and size (-2..3), per region
  <!-- theme: dark -->     <!-- accent: #2a78d6 -->                     (the deck, on any slide)
  <!-- transition: fade --> <!-- build: title appear, body fly each -->   the slide's motion in the presentation
                           (slides_motion.py: a transition, and its text boxes coming in one click at a time)
  <!-- column -->          the split of a two-column slide's left and right
  ```chart column x=10 y=26 w=80 h=64 title="..."  and  <!-- shape: arrow x=10 y=50 w=30 h=0 -->   a chart and a
                           shape placed on the slide, after its text (slides_objects.py; "objects" in slides.json;
                           stacked=normal|percent, x_title / y_title on a chart, rot on a box shape)
The regions of a Markdown slide by layout: title / section -> subtitle = the text after the title; content -> body;
two-column -> left, <!-- column -->, right; image-text -> the first ![alt](src) is the image, the rest the body;
quote -> the "> " lines (or the text) and a last line "— name" as the attribution; big-number -> its first line is
the number, the rest the caption. A slide without a layout line: the first slide is a title slide when it is a few
plain lines, a slide with only a title (after the first) a section, else content.
slides.json: {"title", "theme", "accent", "system", "slides": [{"layout", "title", "subtitle", "body", "bullets",
"left", "right" (or "columns": [a, b]), "image", "image_alt", "quote", "attribution", "number", "caption", "notes",
"align", "size", "fit", "background", "styles": {"title": {"color": "#b91c1c", "size": 2}}, "transition",
"build"}]} or the bare list (a string is a body); a slide without layout gets one from what it holds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.assistant.artifacts.kinds import lenient, slides_motion, slides_objects
from engine.assistant.artifacts.kinds.base import Source, text_of

MARKDOWN_ENTRY = "slides.md"
JSON_ENTRY = "slides.json"
MAX_SLIDES = 500

LAYOUTS: dict[str, tuple[str, ...]] = {
    "title": ("title", "subtitle"),
    "content": ("title", "body"),
    "two-column": ("title", "left", "right"),
    "image-text": ("title", "body"),
    "section": ("title", "subtitle"),
    "quote": ("quote", "attribution"),
    "big-number": ("title", "number", "caption"),
}
INLINE = frozenset({"title", "attribution", "number", "caption"})
REGIONS = ("title", "subtitle", "body", "left", "right", "quote", "attribution", "number", "caption")
THEMES = ("warm", "dark", "minimal", "bold", "academic")
DEFAULT_THEME = "warm"
ALIGNS = ("left", "center", "right")
MIN_SIZE, MAX_SIZE = -2, 3

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_NOTES = re.compile(r"^\s*(?:notes?:|\?\?\?)\s*(.*)$", re.I)
_TITLE = re.compile(r"^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_DIRECTIVE = re.compile(r"^\s*<!--\s*((?:layout|theme|accent|align|size|fit|background|style|transition|build)\s*:[^>]*?)\s*-->\s*$",
                        re.I)
_STYLE = re.compile(r"^\s*([a-z]+)\s+(.*)$", re.I)
_COLUMN = re.compile(r"^\s*<!--\s*column\s*-->\s*$", re.I)
_IMAGE = re.compile(r"^\s*!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)\s*$")
_ATTRIBUTION = re.compile(r"^\s*(?:—|–|--|~)\s*(.+)$")
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_BLOCKY = re.compile(r"^\s*(?:[-*+]\s|\d{1,9}[.)]\s|\||```|~~~|>|!\[)")
_IMAGE_SOURCE = re.compile(r"^(?:[\w.@+ -]{1,128}/){0,7}[\w.@+ -]{1,128}\.(?:png|jpe?g|gif|webp|avif|svg)$", re.I)
_ASSET = re.compile(r"^/a/[A-Za-z0-9_-]{1,64}/(?:@[A-Za-z0-9_-]{16,200}/)?_assets/[A-Za-z0-9_-]{1,64}$")
_DATA_IMAGE = re.compile(r"^data:image/(?:png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$")


@dataclass(frozen=True)
class Outline:
    title: str
    body: str          # Markdown, the title heading included
    notes: str = ""    # Markdown


@dataclass
class Slide:
    layout: str = "content"
    regions: dict[str, str] = field(default_factory=dict)      # region -> Markdown
    image: str = ""
    image_alt: str = ""
    notes: str = ""
    align: str = "left"
    size: int = 0
    fit: str = "contain"                # the image: whole (contain) or filling its frame (cover)
    background: str = ""                # the slide's own background colour (#hex), "" for the theme's
    styles: dict[str, dict] = field(default_factory=dict)      # region -> {"color": "#hex", "size": -2..3}
    objects: list[dict] = field(default_factory=list)          # charts and shapes placed on it (slides_objects.py)
    transition: str = ""                                        # how it comes on screen (slides_motion.py)
    builds: list[dict] = field(default_factory=list)           # its text boxes coming in: [{region, effect, each?}]

    def text(self, region: str) -> str:
        return self.regions.get(region, "")


@dataclass
class Deck:
    title: str = ""
    theme: str = DEFAULT_THEME
    accent: str = ""
    slides: list[Slide] = field(default_factory=list)
    format: str = "md"
    system: str = ""


# ----- reading values ------------------------------------------------------------------------------------------- #

def clean_theme(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in THEMES else DEFAULT_THEME


def clean_accent(value) -> str:
    text = str(value or "").strip()
    return text if _HEX.match(text) else ""


def clean_align(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in ALIGNS else "left"


def clean_size(value) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 0
    return min(max(number, MIN_SIZE), MAX_SIZE)


def clean_fit(value) -> str:
    return "cover" if str(value or "").strip().lower() in ("cover", "fill", "crop") else "contain"


def clean_styles(value) -> dict[str, dict]:
    """{region: {"color": "#hex", "size": n}} of known regions, only what is set (a dict, or the directive's text)."""
    if isinstance(value, str):
        parsed: dict = {}
        for part in value.split(","):
            found = _STYLE.match(part)
            if found:
                pairs = dict(item.split("=", 1) for item in found.group(2).split() if "=" in item)
                parsed[found.group(1).lower()] = pairs
        value = parsed
    out: dict[str, dict] = {}
    for region, style in (value.items() if isinstance(value, dict) else ()):
        if region not in REGIONS or not isinstance(style, dict):
            continue
        kept = {}
        if clean_accent(style.get("color")):
            kept["color"] = clean_accent(style.get("color")).lower()
        if clean_size(style.get("size")):
            kept["size"] = clean_size(style.get("size"))
        if kept:
            out[region] = kept
    return out


def styles_text(styles: dict[str, dict]) -> str:
    """The style directive's value: 'title color=#b91c1c size=2, body size=-1'."""
    return ", ".join(name + "".join(f" {key}={value}" for key, value in style.items())
                     for name, style in styles.items())


def clean_image(value) -> str:
    """A relative file of the artifact, an address of its asset store, or a data: image; "" otherwise."""
    text = str(value or "").strip()
    if _IMAGE_SOURCE.match(text) and ".." not in text.split("/"):
        return text
    return text if _ASSET.match(text) or _DATA_IMAGE.match(text) else ""


def clean_layout(value) -> str:
    text = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    aliases = {"two-columns": "two-column", "columns": "two-column", "image": "image-text", "number": "big-number",
               "big-number": "big-number", "stat": "big-number", "cover": "title", "title-content": "content"}
    text = aliases.get(text, text)
    return text if text in LAYOUTS else ""


# ----- the plain outline ---------------------------------------------------------------------------------------- #

def _is_meta(line: str) -> bool:
    return bool(_DIRECTIVE.match(line)) or not line.strip()


# A separator line the model writes with a label ("--- Slide [content]", "--- Slide 3 [cover]", "---- Diapositiva 2"):
# a slide break like "---", never shown on the slide (the owner's Viterbo deck, 2026-11-16)
_LABELLED_BREAK = re.compile(r"^\s*-{3,}\s*(?:(?:slide|diapositiva)\b[^|]*)?$", re.IGNORECASE)


def _chunks(text: str) -> list[list[str]]:
    chunks: list[list[str]] = [[]]
    fence = ""
    for line in text.replace("\r\n", "\n").split("\n"):
        opener = _FENCE.match(line)
        if opener and (not fence or opener.group(1)[0] == fence[0]):
            fence = "" if fence else opener.group(1)
        elif not fence and (line.strip() == "---" or _LABELLED_BREAK.match(line)):
            chunks.append([])
            continue
        elif not fence and line.startswith("# ") and not all(_is_meta(part) for part in chunks[-1]):
            chunks.append([])
        chunks[-1].append(line)
    return [lines for lines in chunks if any(line.strip() for line in lines)]


def _split_notes(lines: list[str]) -> tuple[list[str], str]:
    fence = ""
    for at, line in enumerate(lines):
        opener = _FENCE.match(line)
        if opener and (not fence or opener.group(1)[0] == fence[0]):
            fence = "" if fence else opener.group(1)
            continue
        match = None if fence else _NOTES.match(line)
        if match:
            notes = ([match.group(1)] if match.group(1) else []) + lines[at + 1:]
            return lines[:at], "\n".join(notes).strip()
    return lines, ""


def _markdown_text(source: Source) -> str:
    text = lenient.strip_fences(text_of(source, MARKDOWN_ENTRY))
    if len(_chunks(text)) == 1 and len(re.findall(r"^## ", text, re.M)) > 1:      # a deck written with ## titles only
        text = re.sub(r"^## ", "# ", text, flags=re.M)
    return text


# A styling instruction the model writes as text ("*Sfondo*: rosso cremisi...", "**Tema**: caldo", "Font: elegante"):
# never shown on the slide, kept in its notes (the owner's Viterbo deck, 2026-11-16)
_STYLE_NOTE = re.compile(r"^\s*[*_]{0,2}(?:sfondo|background|font|tema|theme|colou?ri?|colors?|stile|style|palette|"
                         r"decorazion[ei]|decorations?)[*_]{0,2}\s*:", re.IGNORECASE)


def _markdown_slides(text: str) -> list[tuple[list[str], str, dict[str, str], list[dict]]]:
    """(body lines without the comment lines, notes, the slide's directives, its charts and shapes) of each slide."""
    found = []
    for lines in _chunks(text):
        body, notes = _split_notes(lines)
        body, objects = slides_objects.split(body)
        styling = [line.strip() for line in body if _STYLE_NOTE.match(line)]
        if styling:
            body = [line for line in body if not _STYLE_NOTE.match(line)]
            notes = "\n".join(part for part in (notes, *styling) if part)
        directives: dict[str, str] = {}
        kept = []
        for line in body:
            match = _DIRECTIVE.match(line)
            if not match:
                kept.append(line)
                continue
            for part in match.group(1).split(";"):
                key, _, value = part.partition(":")
                if key.strip():
                    directives[key.strip().lower()] = value.strip()
        found.append((kept, notes, directives, objects))
    return found


def outline(source: Source) -> tuple[str, list[Outline]]:
    """The deck's own title (JSON only) and its slides as plain outlines."""
    deck = read(source)
    if deck.format == "json":
        return deck.title, [Outline(_plain_title(slide), _slide_markdown(slide), slide.notes) for slide in deck.slides]
    slides = []
    for lines, notes, _, _ in _markdown_slides(_markdown_text(source)):
        body = "\n".join(line for line in lines if not _COLUMN.match(line)).strip()
        title = next((m.group(1) for line in lines if (m := _TITLE.match(line))), "")
        slides.append(Outline(title, body, notes))
    return "", slides


def _plain_title(slide: Slide) -> str:
    return slide.text("title") or slide.text("quote").split("\n")[0][:80] or slide.text("number")


def _slide_markdown(slide: Slide) -> str:
    """One slide as the Markdown body the md export and the plain outline use."""
    return body_markdown(slide)


# ----- Markdown slides into regions ----------------------------------------------------------------------------- #

def _title_and_rest(lines: list[str]) -> tuple[str, list[str]]:
    content = [at for at, line in enumerate(lines) if line.strip()]
    if content:
        match = _TITLE.match(lines[content[0]])
        if match:
            return match.group(1), lines[content[0] + 1:]
    return "", lines


def _auto_layout(index: int, title: str, rest: str, objects: bool = False) -> str:
    lines = [line for line in rest.split("\n") if line.strip()]
    if index == 0 and title and len(lines) <= 3 and not any(_BLOCKY.match(line) for line in lines):
        return "title"
    if index > 0 and title and not lines and not objects:          # a title with a chart is a content slide
        return "section"
    return "content"


def _regions_from_markdown(layout: str, title: str, rest_lines: list[str]) -> tuple[dict[str, str], str, str]:
    rest = "\n".join(rest_lines).strip()
    regions: dict[str, str] = {"title": title} if title else {}
    image = alt = ""
    if layout in ("title", "section"):
        regions["subtitle"] = rest
    elif layout == "two-column":
        split = next((at for at, line in enumerate(rest_lines) if _COLUMN.match(line)), None)
        regions["left"] = "\n".join(rest_lines[:split] if split is not None else rest_lines).strip()
        regions["right"] = "\n".join(rest_lines[split + 1:]).strip() if split is not None else ""
    elif layout == "image-text":
        kept = []
        for line in rest_lines:
            match = _IMAGE.match(line)
            if match and not image and clean_image(match.group(2)):
                alt, image = match.group(1), clean_image(match.group(2))
                continue
            kept.append(line)
        regions["body"] = "\n".join(kept).strip()
    elif layout == "quote":
        lines = [line for line in rest_lines if line.strip()]
        if title and not any(line.lstrip().startswith(">") for line in lines):
            lines = [title] + lines                 # a quote written as a heading
        attribution = ""
        if lines and _ATTRIBUTION.match(lines[-1]):
            attribution = _ATTRIBUTION.match(lines.pop()).group(1).strip()
        quoted = [re.sub(r"^\s*>\s?", "", line) for line in lines]
        regions = {"quote": "\n".join(quoted).strip(), "attribution": attribution}
    elif layout == "big-number":
        lines = [line for line in rest_lines if line.strip()]
        regions["number"] = lines[0].strip() if lines else ""
        regions["caption"] = " ".join(line.strip() for line in lines[1:])
    else:
        regions["body"] = rest
    return regions, image, alt


def _from_markdown(source: Source) -> Deck:
    deck = Deck(format="md")
    for index, (lines, notes, directives, objects) in enumerate(_markdown_slides(_markdown_text(source))[:MAX_SLIDES]):
        if "theme" in directives:
            deck.theme = clean_theme(directives["theme"])
        if "accent" in directives:
            deck.accent = clean_accent(directives["accent"]) or deck.accent
        title, rest = _title_and_rest(lines)
        layout = clean_layout(directives.get("layout")) or _auto_layout(index, title, "\n".join(rest), bool(objects))
        regions, image, alt = _regions_from_markdown(layout, title, rest)
        deck.slides.append(Slide(layout, regions, image, alt, notes, clean_align(directives.get("align")),
                                 clean_size(directives.get("size")), clean_fit(directives.get("fit")),
                                 clean_accent(directives.get("background")).lower(),
                                 clean_styles(directives.get("style", "")), objects,
                                 slides_motion.clean_transition(directives.get("transition")),
                                 slides_motion.clean_builds(directives.get("build", ""), LAYOUTS[layout])))
    return deck


# ----- JSON slides ---------------------------------------------------------------------------------------------- #

def _text(value) -> str:
    if isinstance(value, list):
        return "\n".join(f"- {item}" for item in value)
    return str(value).strip() if value is not None else ""


def _json_slide(item, index: int) -> Slide | None:
    if isinstance(item, str):
        item = {"body": item}
    if not isinstance(item, dict):
        return None
    regions = {name: _text(item.get(name)) for name in REGIONS if item.get(name) not in (None, "")}
    bullets = item.get("bullets") or item.get("points")
    if isinstance(bullets, list) and bullets:
        regions["body"] = "\n\n".join(part for part in (regions.get("body", ""), _text(bullets)) if part)
    columns = item.get("columns")
    if isinstance(columns, list) and columns:
        regions.setdefault("left", _text(columns[0]))
        if len(columns) > 1:
            regions.setdefault("right", _text(columns[1]))
    for alias, name in (("author", "attribution"), ("stat", "number"), ("value", "number"), ("text", "body")):
        if item.get(alias) and name not in regions:
            regions[name] = _text(item[alias])
    image = clean_image(item.get("image") or item.get("src"))
    layout = clean_layout(item.get("layout"))
    if not layout:
        layout = ("quote" if "quote" in regions else "big-number" if "number" in regions
                  else "two-column" if "left" in regions or "right" in regions else "image-text" if image
                  else "title" if index == 0 and not regions.get("body") else "content")
    if layout == "quote" and "quote" not in regions and regions.get("body"):
        regions["quote"] = regions.pop("body")
    return Slide(layout, regions, image, str(item.get("image_alt") or item.get("alt") or "")[:300],
                 _text(item.get("notes")), clean_align(item.get("align")), clean_size(item.get("size")),
                 clean_fit(item.get("fit")), clean_accent(item.get("background")).lower(),
                 clean_styles(item.get("styles")), slides_objects.from_json(item),
                 slides_motion.clean_transition(item.get("transition")),
                 slides_motion.clean_builds(item.get("build") or item.get("builds") or "", LAYOUTS[layout]))


def _from_json(source: Source) -> Deck:
    value, problems = lenient.loads(text_of(source, JSON_ENTRY), JSON_ENTRY)
    deck = Deck(format="json")
    if problems:
        return deck
    items = value.get("slides", []) if isinstance(value, dict) else value
    if isinstance(value, dict):
        deck.title = str(value.get("title") or "")[:300]
        deck.theme, deck.accent = clean_theme(value.get("theme")), clean_accent(value.get("accent"))
        deck.system = re.sub(r"[^A-Za-z0-9_-]", "", str(value.get("system") or ""))[:64]
    for index, item in enumerate(items[:MAX_SLIDES] if isinstance(items, list) else []):
        slide = _json_slide(item, index)
        if slide is not None:
            deck.slides.append(slide)
    return deck


def read(source: Source) -> Deck:
    return _from_json(source) if JSON_ENTRY in source else _from_markdown(source)


def json_problems(source: Source) -> list[str]:
    return lenient.loads(text_of(source, JSON_ENTRY), JSON_ENTRY)[1] if JSON_ENTRY in source else []


# ----- back to Markdown (the md export; the editor's own writer is assets/slides_model.js) -------------------- #

def body_markdown(slide: Slide) -> str:
    """The Markdown of one slide's regions (no directive line), as slides.md lays them out."""
    get = slide.text
    head = [f"# {get('title')}"] if get("title") and slide.layout != "quote" else []
    if slide.layout in ("title", "section"):
        parts = head + [get("subtitle")]
    elif slide.layout == "two-column":
        parts = head + [get("left"), "<!-- column -->", get("right")]
    elif slide.layout == "image-text":
        parts = head + ([f"![{slide.image_alt}]({slide.image})"] if slide.image else []) + [get("body")]
    elif slide.layout == "quote":
        quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in get("quote").split("\n"))
        parts = [quoted if get("quote") else "", f"— {get('attribution')}" if get("attribution") else ""]
    elif slide.layout == "big-number":
        parts = head + [get("number"), get("caption")]
    else:
        parts = head + [get("body")]
    return "\n\n".join(part for part in parts if part).strip()


def deck_markdown(deck: Deck) -> str:
    out = []
    for index, slide in enumerate(deck.slides):
        lines = []
        body = body_markdown(slide)
        title, rest = _title_and_rest(body.split("\n"))
        auto = _auto_layout(index, title, "\n".join(rest), bool(slide.objects))
        settings = [] if slide.layout == auto else [f"layout: {slide.layout}"]
        if slide.align != "left":
            settings.append(f"align: {slide.align}")
        if slide.size:
            settings.append(f"size: {slide.size}")
        if slide.fit == "cover" and slide.image:
            settings.append("fit: cover")
        if slide.background:
            settings.append(f"background: {slide.background}")
        if slide.styles:
            settings.append(f"style: {styles_text(slide.styles)}")
        if slide.transition:
            settings.append(f"transition: {slide.transition}")
        if slide.builds:
            settings.append(f"build: {slides_motion.builds_text(slide.builds)}")
        if index == 0 and deck.theme != DEFAULT_THEME:
            settings.append(f"theme: {deck.theme}")
        if index == 0 and deck.accent:
            settings.append(f"accent: {deck.accent}")
        if body.startswith("# "):
            first, _, rest = body.partition("\n")
            lines.append(first)
            body = rest.strip()
        if settings:
            lines.append(f"<!-- {'; '.join(settings)} -->")
        if body:
            lines += ["", body]
        if slide.objects:
            lines += ["", slides_objects.markdown(slide.objects)]
        if slide.notes:
            lines += ["", f"Notes: {slide.notes}"]
        out.append("\n".join(lines).strip())
    return "\n\n---\n\n".join(out) + "\n"


def deck_json(deck: Deck) -> dict:
    slides = []
    for slide in deck.slides:
        item: dict = {"layout": slide.layout}
        item.update({name: slide.text(name) for name in LAYOUTS[slide.layout] if slide.text(name)})
        if slide.layout == "image-text" and slide.image:
            item["image"], item["image_alt"] = slide.image, slide.image_alt
        if slide.notes:
            item["notes"] = slide.notes
        if slide.align != "left":
            item["align"] = slide.align
        if slide.size:
            item["size"] = slide.size
        if slide.fit == "cover" and slide.image:
            item["fit"] = "cover"
        if slide.background:
            item["background"] = slide.background
        if slide.styles:
            item["styles"] = slide.styles
        if slide.objects:
            item["objects"] = slides_objects.to_json(slide.objects)
        if slide.transition:
            item["transition"] = slide.transition
        if slide.builds:
            item["build"] = slides_motion.builds_text(slide.builds)
        slides.append(item)
    out: dict = {"title": deck.title, "theme": deck.theme}
    if deck.accent:
        out["accent"] = deck.accent
    if deck.system:
        out["system"] = deck.system
    out["slides"] = slides
    return out
