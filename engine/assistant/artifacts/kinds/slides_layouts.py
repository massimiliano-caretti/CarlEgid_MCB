"""
The slides kind's looks: its themes (colours and fonts, one source for the page's CSS and the .pptx) and the HTML of
one slide by its layout (the same markup assets/slides_model.js builds in the editor).

  THEME_COLOURS        {theme: {bg, surface, ink, ink2, accent, head, body, weight}}
  theme_css()          the CSS custom properties of every theme (body.sl-theme-<name>)
  colours(deck)        the deck's colours with its accent applied (the .pptx export)
  on_colour(hex)       a readable ink (#ffffff or #1a1714) on that colour
  slide_html(slide, index)   <section class="slide" data-layout ...> with a [data-region] element per region and its
                       charts and shapes (slides_draw.py) over them
  series_colours(theme)  a chart's series colours after the accent (--sl-c2..6)
"""

from __future__ import annotations

from html import escape

from engine.assistant.artifacts.kinds.markdown import render_inline, render_markdown
from engine.assistant.artifacts.kinds.slides_draw import objects_html
from engine.assistant.artifacts.kinds.slides_motion import region_attributes, section_attributes
from engine.assistant.artifacts.kinds.slides_model import INLINE, LAYOUTS, Deck, Slide
from engine.assistant.artifacts.kinds.slides_objects import on_colour  # noqa: F401  (this module's API too)

SERIF = 'Georgia, "Iowan Old Style", "Times New Roman", serif'
SANS = 'system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif'
THEME_COLOURS: dict[str, dict[str, str]] = {
    "warm": {"bg": "#faf6ef", "surface": "#f1e9dc", "ink": "#2b2620", "ink2": "#6b6052", "accent": "#ae5630",
             "head": SERIF, "body": SANS, "weight": "600"},
    "dark": {"bg": "#1f1d1a", "surface": "#2c2a26", "ink": "#f2ede4", "ink2": "#bfb6a8", "accent": "#e0975f",
             "head": SANS, "body": SANS, "weight": "650"},
    "minimal": {"bg": "#ffffff", "surface": "#f3f3f1", "ink": "#121212", "ink2": "#5c5c5c", "accent": "#2a6fd6",
                "head": SANS, "body": SANS, "weight": "500"},
    "bold": {"bg": "#fffaf3", "surface": "#ffe6d2", "ink": "#1a1410", "ink2": "#4a3f36", "accent": "#d9480f",
             "head": SANS, "body": SANS, "weight": "800"},
    "academic": {"bg": "#fbfaf6", "surface": "#eceff4", "ink": "#1d2433", "ink2": "#4a5468", "accent": "#1f4e8c",
                 "head": SERIF, "body": SERIF, "weight": "600"},
}


# a chart's series colours after the accent (--sl-c2..6), checked at 3:1 or more on the theme's background
SERIES_LIGHT = ("#2f6db3", "#2e7d4f", "#a86b12", "#7b4fa8", "#0f766e")
SERIES_DARK = ("#7fb2ec", "#7cc79a", "#e3b25c", "#b99be6", "#5cc8bd")


def series_colours(theme: str) -> tuple[str, ...]:
    return SERIES_DARK if theme == "dark" else SERIES_LIGHT


def colours(deck: Deck) -> dict[str, str]:
    found = dict(THEME_COLOURS.get(deck.theme, THEME_COLOURS["warm"]))
    if deck.accent:
        found["accent"] = deck.accent
    found["on_accent"] = on_colour(found["accent"])
    return found


def theme_css() -> str:
    rules = []
    for name, theme in THEME_COLOURS.items():
        rules.append(f".sl-theme-{name} {{ --sl-bg: {theme['bg']}; --sl-surface: {theme['surface']}; "
                     f"--sl-ink: {theme['ink']}; --sl-ink-2: {theme['ink2']}; --sl-accent: {theme['accent']}; "
                     f"--sl-on-accent: {on_colour(theme['accent'])}; --sl-head: {theme['head']}; "
                     f"--sl-body: {theme['body']}; --sl-weight: {theme['weight']}; "
                     + "".join(f"--sl-c{at}: {colour}; " for at, colour in enumerate(series_colours(name), 2)) + "}")
    return "\n".join(rules) + "\n"


def _a(value) -> str:
    return escape(str(value), quote=True)


def region_html(name: str, markdown: str) -> str:
    if not markdown:
        return ""
    if name in INLINE:
        return render_inline(" ".join(markdown.split("\n")))
    return render_markdown(markdown)[0]


def background_attributes(colour: str) -> str:
    """data-bg and the style of a slide with its own background: the theme's surfaces, inks and a chart's series
    colours (the dark theme's on a dark colour) follow it."""
    if not colour:
        return ""
    ink = on_colour(colour)
    series = "".join(f" --sl-c{at}: {tone};" for at, tone in
                     enumerate(SERIES_DARK if ink == "#ffffff" else SERIES_LIGHT, 2))
    return (f'data-bg="{_a(colour)}" style="--sl-bg: {colour}; --sl-surface: {colour}; --sl-ink: {ink}; '
            f'--sl-ink-2: color-mix(in srgb, {ink} 78%, {colour});{series}" ')


def region_style(style: dict | None) -> str:
    """A text box's own colour and size (checked by slides_model.clean_styles: #hex and -2..3 only)."""
    if not style:
        return ""
    size = f' data-rsize="{int(style["size"])}"' if style.get("size") else ""
    colour = f' style="color: {style["color"]}"' if style.get("color") else ""
    return size + colour


def slide_html(slide: Slide, index: int) -> str:
    """One slide, safe HTML: every region (empty ones too, the editor fills them) and its notes."""
    label = _a(f"{index + 1}. {slide.text('title')}" if slide.text("title") else f"Slide {index + 1}")
    parts = []
    for name in LAYOUTS[slide.layout]:
        tag = "h1" if name == "title" else "div"
        parts.append(f'<{tag} class="sl-r sl-{name}" data-region="{name}"{region_style(slide.styles.get(name))}'
                     f'{region_attributes(slide.builds, name)}>'
                     f'{region_html(name, slide.text(name))}</{tag}>')
    if slide.layout == "image-text":
        image = (f'<img src="{_a(slide.image)}" alt="{_a(slide.image_alt)}">' if slide.image else "")
        parts.append(f'<figure class="sl-figure" data-region="image">{image}</figure>')
    notes = render_markdown(slide.notes)[0] if slide.notes else ""
    return (f'<section class="slide" data-layout="{slide.layout}" data-align="{slide.align}" data-size="{slide.size}" data-fit="{slide.fit}"'
            f'{section_attributes(slide.transition)} {background_attributes(slide.background)}aria-label="{label}" aria-roledescription="slide">\n<div class="slide-inner">{"".join(parts)}</div>\n'
            f'{objects_html(slide.objects)}<aside class="notes">{notes}</aside>\n</section>')


def deck_style(deck: Deck) -> str:
    """The body's theme class and its accent (a style attribute value, already checked: #hex only)."""
    if not deck.accent:
        return ""
    return f"--sl-accent: {deck.accent}; --sl-on-accent: {on_colour(deck.accent)};"
