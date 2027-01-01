"""
The infographic kind ("Infographic"): a single-page visual built from numbers and short texts, light and dark.

  infographic.json  {"title", "subtitle", "accent", "source", "blocks": [{"type": "stats" | "bars" | "share" |
                    "pie" | "donut" | "line" | "pictogram" | "steps" | "facts" | "quote" | "text", "title", "unit",
                    "items" | "text", "by"}]}
  infographic.md    the simple source (infographic_text.parse): '# Title', 'stat: 72% | label', 'bar: Italy | 42',
                    'share: Mobile | 61', 'pie: / donut: Mobile | 61', 'point: 2020 | 42', 'icons: 7 | 10 | label',
                    'step: Plan | text', 'fact: ...', 'quote: words | who', '## Heading', 'source: ...'; Markdown
                    written as the content of infographic.json is kept as infographic.md; a valid infographic.json
                    wins
  render            {"index.html": the page, drawn here and escaped, with no script: a header on the accent colour,
                    big numbers, bar charts and a 100% bar scaled from the values, pies, donuts, a line chart and
                    pictograms (infographic_charts.py, inline SVG), a numbered timeline, facts, a quotation, text,
                    the source; the blocks rise in one after the other (none with reduced motion), so
                    the page exports as a short video too}
  colours           the accent (a theme name or #hex) is checked in both modes (accent_problems): >= 3:1 as big
                    numbers, bars and marks on the card and the page, white text >= 4.5:1 on the hero's lightest
                    stop; a failing #hex is replaced by blue with a small note. A share block keeps 7 parts and
                    "Other" (the theme's 8 colours, never cycled)
  editor            for the owner or an editor only (kinds/edit_kit.py, assets/infographic_edit.js and
                    infographic_view.js): the title, subtitle, colour, source and blocks added, written, reordered,
                    duplicated and deleted in a panel beside the infographic, drawn again as you type by the page's
                    own copy of this drawing; saved as infographic.json (cleaned as normalize cleans it: read back the
                    same), an infographic.md it was made from removed. A reader's page carries only the boot
  EXPORTS           html, png (the whole page, page_media.py), png-square (1080 x 1080) and png-story (1080 x 1920:
                    the page scaled to fit the frame and centred, page_media.page_png_framed), pdf (pdf.py, A4: the
                    page's @page rule), mp4 (its entrance, then a scroll down to its end: the whole infographic),
                    json, md (infographic.md)
"""

from __future__ import annotations

import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds import infographic_charts as charts
from engine.assistant.artifacts.kinds.infographic_text import normalize, parse, to_text
from engine.assistant.artifacts.kinds.theme import page
from engine.core.i18n import mark

ENTRY = "infographic.json"
SIMPLE = "infographic.md"
FRAMES = {"png-square": (1080, 1080), "png-story": (1080, 1920)}     # social sizes of the PNG
HERO_BLACK, HERO_GLOW = 0.30, 0.08    # assets/infographic.css: the hero's lightest stop and its glow
EDIT_LABELS = (
    mark("Infographic"), mark("Subtitle"), mark("Colour"), mark("Source"), mark("Blocks"), mark("Add a block"),
    mark("This infographic has no blocks yet."), mark("Big numbers"), mark("Bar chart"), mark("100% bar"),
    mark("Pie chart"), mark("Donut chart"), mark("Line chart"), mark("Pictogram"), mark("Steps"), mark("List of facts"),
    mark("Quote"), mark("Text"), mark("Chart"), mark("Unit"), mark("Value"), mark("Label"), mark("Note"), mark("Out of"),
    mark("Icon"), mark("Step"), mark("Fact"), mark("Who said it"), mark("Add a row"), mark("Remove the row"),
    mark("Not a number"), mark("Only numbers of 0 or more"), mark("Custom colour"), mark("Blue"), mark("Green"),
    mark("Orange"), mark("Violet"), mark("Pink"), mark("Teal"), mark("Red"), mark("Amber"), mark("Person"),
    mark("Drop"), mark("Leaf"), mark("House"), mark("Car"), mark("Heart"), mark("Star"), mark("Circle"),
)
EDIT_SCRIPTS = ("infographic_view.js", "infographic_edit.js")
EDIT_STYLES = ("infographic_edit.css",)
SERIES = {"blue": "var(--s1)", "orange": "var(--s2)", "green": "var(--s3)", "amber": "var(--s4)",
          "pink": "var(--s5)", "teal": "var(--s6)", "violet": "var(--s7)", "red": "var(--s8)"}


def read(source: Source) -> tuple[dict, str, list[str]]:
    """(the data, "md" when it was read from the simple source else "json", problems that stop it)."""
    text = text_of(source, ENTRY)
    if ENTRY in source and text.strip() and lenient.looks_like_json(text):
        value, problems = lenient.loads(text, ENTRY)
        return normalize(value), "json", problems
    path = ENTRY if ENTRY in source and text.strip() else SIMPLE
    if path not in source:
        return normalize({}), "json", [f"an infographic needs {ENTRY} or {SIMPLE} (lines like 'stat: 72% | label', "
                                       "'bar: Italy | 42', 'step: Plan | text')"]
    data = parse(lenient.strip_fences(text_of(source, path)))
    return data, "md", []


def load(source: Source) -> dict:
    return read(source)[0]


def _number(value: float, unit: str) -> str:
    return escape(charts.amount(value, unit))


def _stats(block: dict) -> str:
    cells = "".join(f'<div class="ig-stat"><strong>{escape(item["value"])}</strong>'
                    f'<span>{escape(item["label"])}</span>'
                    + (f'<small>{escape(item["note"])}</small>' if item["note"] else "") + "</div>"
                    for item in block["items"])
    return f'<div class="ig-stats">{cells}</div>'


def _bars(block: dict) -> str:
    top = max((item["value"] for item in block["items"]), default=0) or 1
    rows = "".join(f'<div class="ig-row"><span class="ig-label">{escape(item["label"])}</span>'
                   f'<span class="ig-track"><span class="ig-fill" style="--w:{100 * item["value"] / top:.2f}%;'
                   f'--d:{index * 70}ms"></span></span><span class="ig-value">{_number(item["value"], block["unit"])}'
                   f'</span></div>' for index, item in enumerate(block["items"]))
    return f'<div class="ig-bars" role="list">{rows}</div>'


def share_items(items: list[dict]) -> list[dict]:
    """At most 8 parts: past the 8th, the 7 first and "Other" (their sum), so no colour is used twice."""
    if len(items) <= len(SERIES):
        return items
    return [*items[:len(SERIES) - 1], {"label": "Other", "value": sum(item["value"] for item in items[len(SERIES) - 1:])}]


def accent_problems(accent: str) -> list[str]:
    """Why the accent (a theme name or #hex) is not readable in the light or the dark theme ([] = it is)."""
    from engine.assistant.artifacts.charts import check, colour, palette

    slot = list(SERIES).index(accent) if accent in SERIES else None
    problems: list[str] = []
    for mode in palette.MODES:
        tokens = palette.surfaces(mode)
        value = palette.categorical(mode)[slot] if slot is not None else accent
        try:
            fill = colour.over(value, tokens["surface"])
        except colour.ColourError as error:
            return [str(error)]
        hero = colour.mix(colour.mix(fill, (0, 0, 0), HERO_BLACK), (255, 255, 255), HERO_GLOW)
        verdict = check.check([colour.hex_of(fill)], tokens["surface"], mode=mode,
                              text=[("#ffffff", colour.hex_of(hero), False)])
        verdict.problems += check.check([colour.hex_of(fill)], tokens["bg"], mode=mode).problems
        problems += [f"{mode} theme: {problem}" for problem in verdict.problems]
    return list(dict.fromkeys(problems))


def _share(block: dict) -> str:
    items = share_items(block["items"])
    total = sum(item["value"] for item in items) or 1
    colours = list(SERIES.values())
    parts = "".join(f'<span style="--w:{100 * item["value"] / total:.2f}%;--c:{colours[index % len(colours)]}" '
                    f'title="{escape(item["label"])}"></span>' for index, item in enumerate(items))
    legend = "".join(f'<li><i style="--c:{colours[index % len(colours)]}"></i>{escape(item["label"])} '
                     f'<b>{round(100 * item["value"] / total)}%</b></li>' for index, item in enumerate(items))
    return f'<div class="ig-share" aria-hidden="true">{parts}</div><ul class="ig-legend">{legend}</ul>'


def _steps(block: dict) -> str:
    wide = " ig-steps-row" if len(block["items"]) <= 5 else ""
    items = "".join(f'<li><span class="ig-n" aria-hidden="true">{number}</span><div><b>{escape(item["title"])}</b>'
                    + (f'<p>{escape(item["text"])}</p>' if item["text"] else "") + "</div></li>"
                    for number, item in enumerate(block["items"], 1))
    return f'<ol class="ig-steps{wide}">{items}</ol>'


def _facts(block: dict) -> str:
    return '<ul class="ig-facts">' + "".join(f'<li>{escape(item["text"])}</li>' for item in block["items"]) + "</ul>"


def _block(block: dict, index: int) -> str:
    kind = block["type"]
    title = f'<h2>{escape(block["title"])}</h2>' if block["title"] else ""
    if kind == "quote":
        by = f'<figcaption>— {escape(block["by"])}</figcaption>' if block["by"] else ""
        inner = f'<figure class="ig-quote"><blockquote>{escape(block["text"])}</blockquote>{by}</figure>'
    elif kind == "text":
        inner = f'<p class="ig-text">{escape(block["text"])}</p>'
    elif kind in ("pie", "donut"):
        inner = charts.pie(block, share_items(block["items"]), donut=kind == "donut")
    elif kind == "line":
        inner = charts.line(block)
    elif kind == "pictogram":
        inner = charts.pictogram(block, index)
    else:
        inner = {"stats": _stats, "bars": _bars, "share": _share, "steps": _steps, "facts": _facts}[kind](block)
    return f'<section class="ig-block ig-{kind}-block" style="--i:{index}">{title}{inner}</section>'


def render_page(source: Source, title: str = "", marker: str = "") -> str:
    """The page; `marker` is the editor's (edit_kit.editor), left out of the exports."""
    data = load(source)
    name = data["title"] or title.strip() or "Infographic"
    from engine.assistant.artifacts.charts.check import note_html

    accent = data["accent"] if data["accent"] in SERIES or data["accent"].startswith("#") else "blue"
    problems = accent_problems(accent)
    colour = SERIES["blue"] if problems else SERIES.get(accent, accent)
    subtitle = f'<p class="ig-sub">{escape(data["subtitle"])}</p>' if data["subtitle"] else ""
    blocks = "".join(_block(block, index + 1) for index, block in enumerate(data["blocks"]))
    footer = f'<footer class="ig-foot"><p>{escape(data["source"])}</p></footer>' if data["source"] else ""
    icons = {item["icon"] for block in data["blocks"] if block["type"] == "pictogram" for item in block["items"]}
    body = (f'{marker}{charts.symbols(icons)}<article class="ig" style="--ig-accent:{escape(colour)}"><header class="ig-hero">'
            f'<h1>{escape(name)}</h1>{subtitle}</header>{note_html(problems)}<div class="ig-body">{blocks}</div>{footer}'
            "</article>")
    if not marker:                    # an export (html, png, pdf): the page alone, no script at all
        return page(name, body, asset("infographic.css"))
    return kind_code.page(page_code(), name, body)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every infographic page (kind_code.py): its style sheet, the editor's boot and the
    editor it loads for the owner; the same bytes for every infographic."""
    return kind_code.build("infographic", asset(edit_kit.BOOT), asset("infographic.css"),
                           parts=(edit_kit.code("infographic", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS),))


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    _, form, _ = read(source)
    files: dict = kept_sources(source)
    given = text_of(source, ENTRY)
    if form == "md" and given.strip():                    # the simple source given as infographic.json: kept as .md
        files[SIMPLE] = given.encode("utf-8")
        files[ENTRY] = None
    elif form == "md" and ENTRY in source:
        files[ENTRY] = None
    elif form == "json" and SIMPLE in source:             # a valid infographic.json wins
        files[SIMPLE] = None
    data = load(source)
    marker, built = edit_kit.editor("infographic", EDIT_SCRIPTS, EDIT_STYLES, EDIT_LABELS,
                                    {"infographic": data, "title": data["title"] or title.strip() or "Infographic",
                                     "symbols": charts.symbols(set(charts.ICON_PATHS))})
    files.update(built)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, marker).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: json.dumps({"title": title, "blocks": []}, ensure_ascii=False)}


def _png(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.page_media import page_png
    return page_png({"index.html": render_page(source, title).encode("utf-8")}, f"{slug(title or 'infographic')}.png")


def _framed(name: str):
    def run(source: Source, title: str) -> ExportResult:
        from engine.assistant.artifacts.kinds.page_media import page_png_framed
        width, height = FRAMES[name]
        return page_png_framed({"index.html": render_page(source, title).encode("utf-8")},
                               f"{slug(title or 'infographic')}-{name[4:]}.png", width, height)
    return run


def _pdf(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.pdf import html_to_pdf
    return html_to_pdf(render_page(source, title), f"{slug(title or 'infographic')}.pdf")


def _mp4(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.page_media import page_mp4
    return page_mp4({"index.html": render_page(source, title).encode("utf-8")}, f"{slug(title or 'infographic')}.mp4",
                    tour=True)


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "png": Export("png", "image/png", _png),
    "png-square": Export("png", "image/png", _framed("png-square")),
    "png-story": Export("png", "image/png", _framed("png-story")),
    "pdf": Export("pdf", "application/pdf", _pdf),
    "mp4": Export("mp4", "video/mp4", _mp4),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_text(load(source)).encode("utf-8")),
}

KIND = Kind("infographic", ENTRY, render, validate, EXPORTS,
            "a single-page visual from numbers and short texts: big numbers, bars, shares, pies, donuts, a line "
            "chart, pictograms, steps, facts, a quote "
            "(infographic.json or infographic.md)", blank=blank)
