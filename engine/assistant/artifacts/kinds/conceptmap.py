"""
The concept map kind ("Mappa concettuale"): an idea tree, a central topic with branches and sub-branches, laid out
with no overlaps, coloured by branch, folded and unfolded, zoomed and moved with the mouse, a finger or the keyboard.

  conceptmap.md   the simple source (conceptmap_text.parse): '# Topic', then '- branch' lines nested by two spaces a
                  level; 'layout: radial' or 'layout: tree' optional. JSON written as its content is read forgivingly
                  (conceptmap_text.normalize) and kept as conceptmap.md
  render          {"index.html": the page, the source kept}: the map is drawn here as an SVG (conceptmap_layout, the
                  layout the page computes too), so it reads without the script, with an outline (a nested list)
                  folded under it. assets/conceptmap.js takes over: folds a branch (click, Enter), lays the map out
                  again with a short animation (none with reduced motion), zooms (wheel, pinch, + / -), moves (drag,
                  arrows), fits (0), switches radial / tree; the ideas are a tree for screen readers (role tree,
                  arrows move through it as in a file tree)
  EXPORTS         html (the page), svg (the whole map, colours written out, light), png (that SVG through the
                  headless browser or the built-in rasterizer, svg.rasterize), md (conceptmap.md), json (the data)
"""

from __future__ import annotations

import json
from html import escape

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.conceptmap_layout import ROOT_LINE, LINE, choose, layout
from engine.assistant.artifacts.kinds.conceptmap_text import count, normalize, parse, to_markdown
from engine.assistant.artifacts.kinds.page_text import island, span
from engine.assistant.artifacts.kinds.theme import LIGHT_COLOURS, json_island, page
from engine.core.i18n import mark

ENTRY = "conceptmap.md"
PALETTE = 8
LABELS = (
    mark("Concept map"), mark("Zoom in"), mark("Zoom out"), mark("Fit to screen"), mark("Expand all"),
    mark("Collapse all"), mark("Radial"), mark("Tree"), mark("Layout"), mark("Outline"), mark("Keys"),
    mark("move around"), mark("open / close"), mark("zoom"), mark("fit"), mark("{n} hidden"),
    mark("This map has no branches yet."),
)
LIGHT = LIGHT_COLOURS                         # the light theme's colours, written into the exported SVG


def read(source: Source) -> tuple[dict, list[str]]:
    """(the data, problems that stop it)."""
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source:
        return parse(""), [f"a concept map needs {ENTRY}: '# Topic', then '- branch' lines, two spaces more for a "
                           "sub-branch"]
    if lenient.looks_like_json(text):
        value, problems = lenient.loads(text, ENTRY)
        return normalize(value), problems
    data = parse(text)
    problems = [] if data["root"]["text"] or not text.strip() else [
        f"{ENTRY}: no topic found (write '# Topic' first, then '- branch' lines)"]
    return data, problems


def load(source: Source) -> dict:
    return read(source)[0]


def _mix(colour: str, base: str, share: float) -> str:
    """colour mixed into base (share of colour), as #rrggbb: the exported SVG names no variable."""
    a, b = (tuple(int(value[index:index + 2], 16) for index in (1, 3, 5)) for value in (colour, base))
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in zip(a, b))


def _paint(item: dict) -> tuple[str, str, str]:
    """(fill, stroke, text colour) of a node in the exported SVG."""
    if item["depth"] == 0:
        return LIGHT["ink"], LIGHT["ink"], LIGHT["bg"]
    colour = LIGHT[f"s{item['branch'] % PALETTE + 1}"]
    return _mix(colour, LIGHT["surface"], 0.24 if item["depth"] == 1 else 0.1), colour, LIGHT["ink"]


def _node(item: dict, written: bool) -> str:
    line_h = ROOT_LINE if item["depth"] == 0 else LINE
    top = -item["h"] / 2 + (item["h"] - len(item["lines"]) * line_h) / 2
    spans = "".join(f'<tspan x="0" y="{top + (index + 0.5) * line_h:.1f}">{escape(line)}</tspan>'
                    for index, line in enumerate(item["lines"]))
    weight = 700 if item["depth"] == 0 else 600 if item["depth"] == 1 else 400
    if written:
        fill, stroke, ink = _paint(item)
        rect = f'fill="{fill}" stroke="{stroke}" stroke-width="{2 if item["depth"] < 2 else 1.5}"'
        text = f'fill="{ink}" font-size="{item["font"]}" font-weight="{weight}"'
        group = ""
    else:
        rect = text = ""
        branch = "cm-root" if item["depth"] == 0 else f"cm-b{item['branch'] % PALETTE + 1}"
        group = f' class="cm-n {branch} cm-d{min(item["depth"], 3)}" data-id="{item["id"]}"'
    radius = min(item["h"] / 2, 14 if item["depth"] else 22)
    return (f'<g{group} transform="translate({item["x"]} {item["y"]})"><rect x="{-item["w"] / 2:.1f}" '
            f'y="{-item["h"] / 2:.1f}" width="{item["w"]}" height="{item["h"]}" rx="{radius:.1f}" {rect}/>'
            f'<text text-anchor="middle" dominant-baseline="central" {text}>{spans}</text></g>')


def _edge(edge: dict, written: bool) -> str:
    width = 3.2 if edge["depth"] == 1 else 2.2 if edge["depth"] == 2 else 1.5
    if written:
        colour = LIGHT[f"s{edge['branch'] % PALETTE + 1}"]
        return (f'<path d="{edge["d"]}" fill="none" stroke="{colour}" stroke-opacity="0.6" stroke-width="{width}" '
                'stroke-linecap="round"/>')
    return (f'<path class="cm-e cm-b{edge["branch"] % PALETTE + 1}" data-id="{edge["to"]}" d="{edge["d"]}" '
            f'stroke-width="{width}"/>')


def svg(data: dict, mode: str, written: bool = False) -> str:
    """The whole map as SVG: classes the page's CSS colours (light and dark), or written=True colours written out
    (the export, readable anywhere)."""
    placed = layout(data["root"], mode)
    x, y, w, h = placed["box"]
    edges = "".join(_edge(edge, written) for edge in placed["edges"])
    nodes = "".join(_node(item, written) for item in placed["nodes"])
    title = escape(data["title"] or data["root"]["text"])
    if written:
        font = 'font-family="system-ui, -apple-system, Segoe UI, Roboto, Noto Sans, sans-serif"'
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}" width="{w}" height="{h}" {font}>'
                f'<title>{title}</title><rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{LIGHT["bg"]}"/>'
                f'<g>{edges}</g><g>{nodes}</g></svg>')
    return (f'<svg class="cm-svg" xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}" role="img" '
            f'aria-label="{title}"><g class="cm-view"><g class="cm-edges">{edges}</g><g class="cm-nodes">{nodes}</g>'
            '</g></svg>')


def _outline(node: dict) -> str:
    if not node["children"]:
        return ""
    return "<ul>" + "".join(f"<li>{escape(child['text'])}{_outline(child)}</li>" for child in node["children"]) + "</ul>"


def render_page(source: Source, title: str = "") -> str:
    data = load(source)
    root = data["root"]
    name = data["title"] or title.strip() or root["text"] or "Concept map"
    root = {**root, "text": root["text"] or name}
    data = {**data, "root": root}
    mode = choose(root) if data["layout"] == "auto" else data["layout"]
    empty = "" if root["children"] else f'<p class="cm-empty">{span("This map has no branches yet.")}</p>'
    tool = '<button type="button" class="cm-{0}" data-t-label="{1}" data-t-title="{1}" aria-label="{1}" title="{1}">{2}</button>'
    tools = (tool.format("zoom-in", "Zoom in", "+") + tool.format("zoom-out", "Zoom out", "−")
             + tool.format("fit", "Fit to screen", "⤢")
             + '<span class="cm-sep" aria-hidden="true"></span>'
             + tool.format("open-all", "Expand all", "⊕") + tool.format("close-all", "Collapse all", "⊖")
             + '<span class="cm-sep" aria-hidden="true"></span>'
             + f'<span class="cm-modes" role="group" data-t-label="Layout" aria-label="Layout">'
             f'<button type="button" class="cm-mode" data-mode="radial" aria-pressed="{str(mode == "radial").lower()}">'
             f'{span("Radial")}</button><button type="button" class="cm-mode" data-mode="tree" '
             f'aria-pressed="{str(mode == "tree").lower()}">{span("Tree")}</button></span>')
    keys = (f'<p class="cm-keys" aria-hidden="true">{span("Keys")}: <kbd>↑</kbd><kbd>↓</kbd><kbd>←</kbd><kbd>→</kbd> '
            f'{span("move around")} · <kbd>Enter</kbd> {span("open / close")} · <kbd>+</kbd><kbd>−</kbd> {span("zoom")} · '
            f'<kbd>0</kbd> {span("fit")}</p>')
    payload = json.dumps({"title": name, "mode": mode, "auto": data["layout"] == "auto", "root": root,
                          "nodes": count(root)}, ensure_ascii=False)
    body = (f'<div class="cm" data-mode="{mode}"><header class="cm-head"><h1>{escape(name)}</h1>'
            f'<div class="cm-tools" role="toolbar" hidden>{tools}</div></header>'
            f'<div class="cm-stage">{svg(data, mode)}{empty}</div>'
            f'<footer class="cm-foot"><details class="cm-outline"><summary>{span("Outline")}</summary>'
            f'<div class="cm-list"><p><strong>{escape(root["text"])}</strong></p>{_outline(root)}</div></details>'
            f'{keys}<p class="cm-live" aria-live="polite"></p></footer></div>'
            f'<script type="application/json" id="cm-data">{json_island(payload)}</script>'
            + island(LABELS, common=False))
    script = asset("applice_kit.js") + "\n" + asset("conceptmap_layout.js") + "\n" + asset("conceptmap.js")
    return page(name, body, asset("conceptmap.css"), script)


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    text = lenient.strip_fences(text_of(source, ENTRY))
    if lenient.looks_like_json(text):                      # JSON given as the source: kept as conceptmap.md
        files[ENTRY] = to_markdown(load(source)).encode("utf-8")
    files["index.html"] = render_page(source, title).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Topic'}\n- Idea\n  - Detail\n- Another idea\n"}


def export_svg(source: Source) -> str:
    data = load(source)
    return svg(data, choose(data["root"]) if data["layout"] == "auto" else data["layout"], written=True)


def _png(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.svg import rasterize
    return rasterize(export_svg(source), f"{slug(title or 'concept_map')}.png")


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "svg": text_export("svg", "image/svg+xml", lambda source, title: export_svg(source).encode("utf-8")),
    "png": Export("png", "image/png", _png),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(load(source)).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
}

KIND = Kind("conceptmap", ENTRY, render, validate, EXPORTS,
            "a concept map: a central topic, branches and sub-branches, folded, zoomed and moved, radial or left to "
            "right, exported as svg / png (conceptmap.md)", blank=blank)
