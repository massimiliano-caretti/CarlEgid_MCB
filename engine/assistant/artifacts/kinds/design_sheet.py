"""
The design kind's page parts: the toolbar (shapes, fill colour, the token colours as swatches, arrange, save) and the
token sheet of a design system (its colours, fonts, spacing, radii and text sizes, edited in place by
assets/design_tokens.js). Every value comes checked by design.py / design_tokens.py and is escaped here again.

  toolbar(design)       the office-style toolbar
  token_sheet(design)   the sheet ("" for a design that is not a system)
  LABELS                the page's labels (translated in the page: page_text.island)
"""

from __future__ import annotations

import re
from html import escape

from engine.assistant.artifacts.kinds.office_icons import button, icon
from engine.core.i18n import mark

GROUP_NAMES = {"colors": mark("Colours"), "fonts": mark("Fonts"), "spacing": mark("Spacing"), "radii": mark("Radii"),
               "sizes": mark("Text sizes")}
LABELS = (
    mark("Rectangle"), mark("Ellipse"), mark("Line"), mark("Text"), mark("Fill"), mark("Bring to front"),
    mark("Delete"), mark("Design tokens"), mark("Design system"), mark("Tokens from {title}"),
    mark("Other designs and decks use these tokens by naming this AppliCE in their source (\"system\": its id)."),
    mark("Add"), mark("Name"), mark("Token colours"), mark("Edited in the design"), mark("Added {type}"),
    mark("Drag to move, the corner handle resizes, double-click a text to edit it; arrows nudge, Del removes."),
    *GROUP_NAMES.values(),
)
_HEX6 = re.compile(r"^#[0-9a-fA-F]{6}$")


def _a(value) -> str:
    return escape(str(value), quote=True)


def _swatches(design: dict) -> str:
    tokens = {**design.get("imported", {}).get("colors", {}), **design.get("tokens", {}).get("colors", {})}
    items = "".join(f'<button type="button" class="tk-swatch" data-token="{{colors.{_a(name)}}}" '
                    f'title="{_a(name)}" aria-label="{_a(name)}" style="background: {_a(value)}"></button>'
                    for name, value in tokens.items())
    return (f'<span class="group tk-swatches" role="group" data-t-label="Token colours" aria-label="Token colours">'
            f'{items}</span>')


def toolbar(design: dict) -> str:
    shapes = "".join(f'<button type="button" data-tool="{tool}" data-t-title="{label}" title="{label}">'
                     f'{icon(name)}<span data-t="{label}">{label}</span></button>'
                     for tool, label, name in (("rect", "Rectangle", "rect"), ("ellipse", "Ellipse", "ellipse"),
                                               ("line", "Line", "line"), ("text", "Text", "text")))
    source = ""
    if design.get("system_title"):
        source = (f'<span class="tk-from" data-t="Tokens from {{title}}" data-title="{_a(design["system_title"])}">'
                  f'Tokens from {escape(design["system_title"])}</span>')
    fill = ('<label class="tool tk-fill"><span data-t="Fill">Fill</span>'
            '<input type="color" data-prop="fill" value="#2a78d6" data-t-title="Fill" title="Fill"></label>')
    history = (button("undo", "Undo", "undo", extra=' data-tool="undo" disabled')
               + button("redo", "Redo", "redo", extra=' data-tool="redo" disabled'))
    arrange = history + (f'<button type="button" data-tool="front" data-t-title="Bring to front" title="Bring to front">'
               f'{icon("front")}</button><button type="button" data-tool="delete" data-t-title="Delete" '
               f'title="Delete (Del)">{icon("trash")}</button>')
    return ('<div class="office-bar design-bar toolbar" role="toolbar" '
            f'aria-label="Design tools"><span class="group">{shapes}</span><span class="group">{fill}</span>'
            f'{_swatches(design)}<span class="group">{arrange}</span>{source}<span class="spacer"></span>'
            '<span class="office-status status" aria-live="polite"></span><span class="office-dot"></span>'
            + button("save", "Save", primary=True).replace('data-act="save"', 'data-tool="save" data-act="save"')
            + "</div>")


def _item(group: str, name: str, value) -> str:
    key = f'data-group="{group}" data-name="{_a(name)}"'
    if group == "colors":
        field = (f'<input type="color" {key} value="{_a(value)}" aria-label="{_a(name)}">' if _HEX6.match(str(value))
                 else f'<input type="text" {key} value="{_a(value)}" aria-label="{_a(name)}">')
        sample = f'<span class="tk-chip" style="background: {_a(value)}"></span>'
    elif group == "fonts":
        field = f'<input type="text" {key} value="{_a(value)}" aria-label="{_a(name)}">'
        sample = f'<span class="tk-sample" style="font-family: {_a(value)}">Aa Bb 123</span>'
    else:
        field = f'<input type="number" min="0" max="10000" step="1" {key} value="{_a(value)}" aria-label="{_a(name)}">'
        sample = (f'<span class="tk-measure tk-{group}" style="--tk-value: {float(value)}px"></span>')
    return f'<div class="tk-item">{sample}<code>{escape(name)}</code>{field}</div>'


def token_sheet(design: dict) -> str:
    if design.get("role") != "system":
        return ""
    tokens = design.get("tokens", {})
    groups = []
    for group, label in GROUP_NAMES.items():
        items = "".join(_item(group, name, value) for name, value in tokens.get(group, {}).items())
        groups.append(f'<div class="tk-group" data-group="{group}"><h3 data-t="{label}">{label}</h3>'
                      f'<div class="tk-items">{items}</div><button type="button" class="tk-add" data-add="{group}">'
                      f'{icon("plus")}<span data-t="Add">Add</span></button></div>')
    note = ('Other designs and decks use these tokens by naming this AppliCE in their source ("system": its id).')
    return (f'<section class="tk-sheet" aria-label="Design system"><h2 data-t="Design system">Design system</h2>'
            f'<p class="muted" data-t="{_a(note)}">{escape(note)}</p>{"".join(groups)}</section>')
