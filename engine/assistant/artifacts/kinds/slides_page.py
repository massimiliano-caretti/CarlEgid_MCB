"""
The slides kind's page: the editor (a toolbar, the thumbnail strip, the slide being edited, the speaker notes), the
deck itself (one <section> per slide: what prints, and the page without script), the presentation and the presenter
view; and the same deck without the editor for the html / pdf / png exports.

  render_page(deck, title, images, editor=True, extra_style="", marker="")   the whole HTML page
  LABELS        the page's labels (translated in the page: page_text.island)
  OBJECT_SCRIPTS, OBJECT_STYLES, OBJECT_LABELS   the charts and shapes tools, loaded only for the owner or an editor
The page's scripts: office.js (save, Ask CarlEgid, newer version), md_convert.js (the edited regions back to
Markdown), slides_model.js (a slide's markup, slides.md / slides.json written back), slides_editor.js,
slides_show.js (presentation, presenter view), slides_fit.js (a slide's text made smaller when it is taller than the
slide); the export page carries slides_show.js and slides_fit.js only. The tools for charts and
shapes (insert, move, resize, the data grid: slides_objects.js, slides_chart_grid.js, slides_objects_edit.js) and the
motion popover (transitions and animations, slides_motion_edit.js) are not in the page: edit_kit's boot loads them after the page, for the owner or an editor only (`marker`, slides.render); a
reader's page shows the charts and shapes the engine drew (slides_draw.py).
"""

from __future__ import annotations

import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code
from engine.assistant.artifacts.kinds.base import asset
from engine.assistant.artifacts.kinds.office_icons import icon as office_icon
from engine.assistant.artifacts.kinds.page_text import island
from engine.assistant.artifacts.kinds.slides_layouts import deck_style, slide_html, theme_css
from engine.assistant.artifacts.kinds.slides_model import INLINE, LAYOUTS, THEMES, Deck
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark

EDITOR_SCRIPTS = ("office.js", "asset_address.js", "md_convert.js", "slides_model.js", "slides_show.js", "slides_fit.js",
                  "slides_editor.js", "slides_tools.js")
OBJECT_SCRIPTS = ("slides_objects.js", "slides_chart_grid.js", "slides_objects_edit.js", "slides_motion_edit.js")
OBJECT_STYLES = ("slides_objects_edit.css",)
OBJECT_LABELS = (
    mark("Insert a chart or a shape"), mark("Chart"), mark("Shape"), mark("Column chart"),
    mark("Bar chart"), mark("Line chart"), mark("Pie chart"), mark("Doughnut chart"), mark("Rectangle"),
    mark("Rounded rectangle"), mark("Ellipse"), mark("Line"), mark("Arrow"), mark("Chart type"), mark("Shape type"),
    mark("Title"), mark("Fill colour"), mark("Outline colour"), mark("Line colour"), mark("Text"), mark("Accent colour"),
    mark("Text colour"), mark("Soft text colour"), mark("Surface colour"), mark("No colour"), mark("Black"), mark("White"), mark("Red"), mark("Orange"), mark("Green"),
    mark("Blue"), mark("Purple"), mark("Grey"), mark("Duplicate"), mark("Bring to front"), mark("Send to back"),
    mark("Delete"), mark("Deleted: {name}"), mark("At most {count} objects on a slide"),
    mark("Arrows move it (Shift: faster), Alt+arrows resize it, Delete removes it"), mark("Chart data"),
    mark("Category"), mark("Value"), mark("Series {number}"), mark("Row {number}"), mark("Delete row {number}"),
    mark("Delete the series {name}"), mark("Add a row"), mark("Add a series"),
    # stacking, axis titles, rotation
    mark("Stacking"), mark("Side by side"), mark("Stacked"), mark("Stacked to 100%"), mark("X axis title"),
    mark("Y axis title"), mark("Rotation (degrees)"), mark("Rotation: {degrees}°"),
    mark("] and [ turn it by 15° ({ and }: by 1°); the round handle turns it, Shift in steps of 15°"),
    # motion (slides_motion_edit.js)
    mark("Transitions and animations"), mark("Slide transition"), mark("No transition"), mark("Fade"),
    mark("Slide in"), mark("Zoom"), mark("Apply to all slides"), mark("Every slide: {name}"), mark("Animation"),
    mark("Animation: {name}"), mark("Click a text box, a chart or a shape first"), mark("No animation"),
    mark("Appear"), mark("Fade in"), mark("Fly in"), mark("One paragraph at a time"), mark("Order on this slide"),
    mark("Preview"), mark("Move up"), mark("Move down"), mark("Subtitle"), mark("Text"), mark("Left column"),
    mark("Right column"), mark("Quote"), mark("Who said it"), mark("Big number"), mark("Caption"),
)
# a text box's colour presets (slides_tools.js has the same list; slides_model.clean_styles keeps any #hex and -2..3)
TEXT_COLOURS = {"": mark("Default colour"), "#1a1714": mark("Black"), "#ffffff": mark("White"), "#b91c1c": mark("Red"),
                "#c2410c": mark("Orange"), "#15803d": mark("Green"), "#1d4ed8": mark("Blue"), "#7e22ce": mark("Purple"),
                "#6b7280": mark("Grey")}
LAYOUT_NAMES = {"title": mark("Title"), "content": mark("Title and content"), "two-column": mark("Two columns"),
                "image-text": mark("Image and text"), "section": mark("Section"), "quote": mark("Quote"),
                "big-number": mark("Big number")}
THEME_NAMES = {"warm": mark("Warm"), "dark": mark("Dark"), "minimal": mark("Minimal"), "bold": mark("Bold"),
               "academic": mark("Academic")}
PLACEHOLDERS = {"title": mark("Click to add a title"), "subtitle": mark("Click to add a subtitle"),
                "body": mark("Click to add text"), "left": mark("Click to add text"),
                "right": mark("Click to add text"), "quote": mark("Click to add a quote"),
                "attribution": mark("Who said it"), "number": "42%", "caption": mark("What the number means")}
LABELS = (
    mark("Slides"), mark("New slide"), mark("Duplicate slide"), mark("Delete slide"), mark("Layout"), mark("Bold"),
    mark("Italic"), mark("Bulleted list"), mark("Numbered list"), mark("Align left"), mark("Align centre"),
    mark("Align right"), mark("Smaller text"), mark("Larger text"), mark("Image"), mark("Theme"),
    mark("Accent colour"), mark("Default accent"), mark("Speaker notes"), mark("Click to add speaker notes"),
    mark("Present"), mark("Presenter view"), mark("Edited in the slides"), mark("Slide {number}"),
    mark("Slide {number} of {count}"), mark("Next slide"), mark("Previous slide"), mark("End of the deck"),
    mark("Notes"), mark("No notes for this slide"), mark("Full screen"), mark("Exit"), mark("Pause"),
    mark("Resume"), mark("Reset the timer"), mark("Elapsed"), mark("Next"),
    mark("Click to add an image"), mark("Choose an image"), mark("Images of this AppliCE"),
    mark("From this computer"), mark("Description"), mark("Insert image"), mark("Cancel"),
    mark("Remove image"), mark("Fill the frame (crops the edges)"), mark("The image is too large (at most {size} MB)"),
    mark("Not an image"),
    mark("Drag to reorder; Alt+arrows move the selected slide"), mark("Moved to position {number}"),
    mark("The popup was blocked: the presenter view opens here"), mark("Slide deleted"), mark("A deck keeps one slide"),
    mark("Slide background"), mark("Theme background"), mark("Colours and size"), mark("Text box colour"), mark("Text box size"),
    mark("Click a text box first"), mark("Slide sorter"), mark("Back to the slide"), mark("Laser pointer"),
    mark("Drag a slide to move it; Alt+arrows move the selected one; Enter opens it"), mark("Move"),
    *[name for name in TEXT_COLOURS.values()], mark("Default size"),
    *LAYOUT_NAMES.values(), *THEME_NAMES.values(), *PLACEHOLDERS.values(),
)

ICONS = {      # 24 x 24 line icons drawn for the slide editor (office_icons.py has the shared ones)
    "copy": "M8 8h11v11H8zM5 15V5h10",
    "present": "M4 5h16v11H4zM12 16v4M8 20h8M10 8.5v4l3.5-2z",
    "presenter": "M3 5h11v8H3zM17 5h4M17 9h4M17 13h4M6 17h5M8.5 13v4",
    "notes": "M5 4h14v16H5zM8 8h8M8 12h8M8 16h5",
    "smaller": "M3 18l4-10 4 10M4.5 14.5h5M15 12h6",
    "larger": "M3 18l4-10 4 10M4.5 14.5h5M15 12h6M18 9v6",
    "layout": "M4 5h16v14H4zM4 10h16M11 10v9",
    "reset": "M4 12a8 8 0 1 0 2.4-5.7M4 4v4h4",
    "sorter": "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
    "laser": "M12 12h.01M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1",
    "fill": "M5 11l7-7 7 7-7 7zM19 15s2 2.3 2 3.5a2 2 0 0 1-4 0c0-1.2 2-3.5 2-3.5",
    "text-colour": "M6 16l6-12 6 12M8.2 12h7.6M4 20h16",
}


def _icon(name: str) -> str:
    path = ICONS.get(name)
    if not path:
        return office_icon(name)
    return ('<svg class="ic" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" '
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'<path d="{path}"/></svg>')


def _button(action: str, label: str, icon_name: str = "", extra: str = "", text: bool = False,
            primary: bool = False) -> str:
    shown = _icon(icon_name)
    words = f'<span data-t="{escape(label, quote=True)}">{escape(label)}</span>' if text or not shown else ""
    classes = ' class="primary"' if primary else ""
    return (f'<button type="button" data-act="{action}"{classes} data-t-title="{escape(label, quote=True)}" '
            f'data-t-label="{escape(label, quote=True)}" title="{escape(label, quote=True)}"{extra}>'
            f'{shown}{words}</button>')


def _select(action: str, label: str, options: dict[str, str], chosen: str) -> str:
    items = "".join(f'<option value="{value}"{" selected" if value == chosen else ""} data-t="{escape(name)}">'
                    f'{escape(name)}</option>' for value, name in options.items())
    return (f'<select data-act="{action}" data-t-title="{escape(label)}" data-t-label="{escape(label)}" '
            f'title="{escape(label)}">{items}</select>')


def _toolbar(deck: Deck) -> str:
    groups = (
        _button("undo", "Undo", "undo") + _button("redo", "Redo", "redo"),
        _button("add", "New slide", "plus", text=True) + _button("duplicate", "Duplicate slide", "copy")
        + _button("delete", "Delete slide", "trash"),
        _select("layout", "Layout", LAYOUT_NAMES, "content"),
        _button("bold", "Bold", "bold") + _button("italic", "Italic", "italic")
        + _button("bullets", "Bulleted list", "list") + _button("numbers", "Numbered list", "list-ordered"),
        _button("align-left", "Align left", "align-left") + _button("align-center", "Align centre", "align-center")
        + _button("align-right", "Align right", "align-right"),
        _button("smaller", "Smaller text", "smaller") + _button("larger", "Larger text", "larger")
        + _button("style", "Colours and size", "text-colour", extra=' aria-haspopup="dialog"'),
        _button("image", "Image", "image"),
        _select("theme", "Theme", THEME_NAMES, deck.theme)
        + f'<input type="color" data-act="accent" value="{escape(deck.accent or "#ae5630")}" '
          'data-t-title="Accent colour" data-t-label="Accent colour" title="Accent colour">'
        + _button("accent-reset", "Default accent", "reset"),
        _button("notes", "Speaker notes", "notes", extra=' aria-pressed="true"'),
    )
    tools = "".join(f'<span class="group">{group}</span>' for group in groups)
    return ('<div class="office-bar sl-bar" role="toolbar" aria-label="Slides" hidden>'
            f'{tools}<span class="spacer"></span><span class="office-status" aria-live="polite"></span>'
            '<span class="office-dot"></span>'
            + _button("present", "Present", "present", text=True)
            + _button("presenter", "Presenter view", "presenter")
            + _button("save", "Save", "", text=True, primary=True) + "</div>")


def _workspace() -> str:
    return ('<div class="sl-work" hidden>'
            '<nav class="sl-strip" aria-label="Slides" data-t-label="Slides">'
            '<ol class="sl-thumbs" role="listbox" aria-label="Slides" data-t-label="Slides"></ol>'
            f'<button type="button" class="sl-add" data-act="add">{_icon("plus")}'
            '<span data-t="New slide">New slide</span></button>'
            f'<button type="button" class="sl-sort-open" data-act="sorter" aria-pressed="false">{_icon("sorter")}'
            '<span data-t="Slide sorter">Slide sorter</span></button>'
            '<p class="sl-hint" data-t="Drag to reorder; Alt+arrows move the selected slide">'
            'Drag to reorder; Alt+arrows move the selected slide</p></nav>'
            '<div class="sl-center"><div class="sl-stage"><div class="sl-canvas"></div></div>'
            '<div class="sl-notes-pane"><div class="sl-notes-head" data-t="Speaker notes">Speaker notes</div>'
            '<div class="sl-notes-edit" contenteditable="true" role="textbox" aria-multiline="true" '
            'data-t-label="Speaker notes"></div></div></div>'
            '<span class="sl-live visually-hidden" aria-live="polite"></span></div>')


def _show() -> str:
    """The presentation (full window) and the presenter view used when no second window can open."""
    bar = ('<div class="sl-show-bar">'
           + _button("show-prev", "Previous slide", "", text=False) + '<span class="sl-show-count"></span>'
           + _button("show-next", "Next slide", "", text=False) + _button("show-notes", "Notes", "notes")
           + _button("show-presenter", "Presenter view", "presenter") + _button("show-full", "Full screen", "fit")
           + _button("show-laser", "Laser pointer", "laser", extra=' aria-pressed="false"')
           + _button("show-exit", "Exit", "", text=True) + "</div>")
    return ('<div class="sl-show" hidden role="dialog" aria-roledescription="presentation">'
            '<div class="sl-show-stage"></div><div class="sl-show-notes" hidden></div>'
            '<div class="sl-progress" aria-hidden="true"><div class="sl-progress-bar"></div></div>'
            + bar + '<span class="sl-show-live visually-hidden" aria-live="polite"></span></div>')


def page_data(deck: Deck, images: tuple[str, ...]) -> dict:
    """The editor's island: the deck's settings and each slide's Markdown regions (their HTML is the deck's)."""
    slides = [{"layout": slide.layout, "align": slide.align, "size": slide.size, "fit": slide.fit, "image": slide.image,
               "image_alt": slide.image_alt, "md": dict(slide.regions), "notes": slide.notes,
               "background": slide.background, "styles": slide.styles, **({"objects": slide.objects} if slide.objects else {}),
               **({"transition": slide.transition} if slide.transition else {}),
               **({"builds": slide.builds} if slide.builds else {})}
              for slide in deck.slides]
    return {"title": deck.title, "theme": deck.theme, "accent": deck.accent, "format": deck.format,
            "system": deck.system, "layouts": {name: list(regions) for name, regions in LAYOUTS.items()},
            "inline": sorted(INLINE), "themes": list(THEMES), "placeholders": PLACEHOLDERS,
            "images": list(images), "slides": slides}


def render_page(deck: Deck, title: str, images: tuple[str, ...] = (), editor: bool = True,
                extra_style: str = "", marker: str = "") -> str:
    """The page; `marker` is the charts and shapes tools' (edit_kit.editor), left out of the exports."""
    sections = "\n".join(slide_html(slide, index) for index, slide in enumerate(deck.slides))
    if not sections:
        sections = '<section class="slide" data-layout="section"><div class="slide-inner"><h1>(empty deck)</h1></div></section>'
    style = deck_style(deck) + extra_style
    attribute = f' style="{escape(style, quote=True)}"' if style else ""
    deck_html = f'<main class="deck" aria-label="{escape(title, quote=True)}">\n{sections}\n</main>'
    if not editor:
        css = asset("office.css") + theme_css() + asset("slides.css")
        present = ('<div class="sl-export-bar">' + _button("export-present", "Present", "present", text=True)
                   + "</div>")
        root = f'<div class="sl-root sl-theme-{deck.theme} sl-export"{attribute}>{present}{deck_html}{_show()}</div>'
        return page(title, root + island(LABELS, common=False), css,
                    asset("office.js") + "\n" + asset("slides_show.js") + "\n" + asset("slides_fit.js")
                    + "\nwindow.CarlEgidSlideShow.standalone();")
    root = (f'<div class="sl-root sl-theme-{deck.theme}"{attribute}>{_toolbar(deck)}{_workspace()}{deck_html}'
            f'{_show()}</div>')
    data = json_island(json.dumps(page_data(deck, images), ensure_ascii=False))
    return kind_code.page(page_code(), title, root + marker, data, standalone=not marker)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every deck's editor page (kind_code.py): its scripts and labels, its style sheet
    and the charts and shapes tools it loads for the owner; the same bytes for every deck."""
    css = asset("office.css") + theme_css() + asset("slides.css") + asset("slides_editor.css")
    script = "\n".join(asset(name) for name in EDITOR_SCRIPTS + (edit_kit.BOOT,))
    return kind_code.build("slides", script, css, LABELS,
                           parts=(edit_kit.code("slides", OBJECT_SCRIPTS, OBJECT_STYLES, OBJECT_LABELS, False),))
