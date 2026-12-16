"""
The small line icons of the office kinds' toolbars, drawn for CarlEgid (24 x 24, stroke = currentColor), and the
toolbar button markup that uses them.

  icon(name)                              the inline <svg> of an icon ("" for an unknown name)
  button(action, label, icon_name, ...)   a toolbar button: data-act, a translated title (data-t-title) and either the
                                          icon or the label as its text (data-t)
"""

from __future__ import annotations

from html import escape

PATHS = {
    "undo": "M9 14 4 9l5-5M4 9h10.5a5.5 5.5 0 0 1 0 11H11",
    "redo": "m15 14 5-5-5-5M20 9H9.5a5.5 5.5 0 0 0 0 11H13",
    "bold": "M7 5h6a3.5 3.5 0 0 1 0 7H7zM7 12h7a3.5 3.5 0 0 1 0 7H7z",
    "italic": "M14 5h-4M14 19h-4M14 5l-4 14",
    "underline": "M7 4v6a5 5 0 0 0 10 0V4M5 20h14",
    "strike": "M16 6.5C15.3 5 13.8 4 12 4c-2.5 0-4 1.4-4 3.2 0 4.3 8 2.7 8 7.6 0 2-1.8 3.2-4 3.2-2 0-3.6-1-4.3-2.6M4 12h16",
    "align-left": "M4 6h16M4 10h10M4 14h16M4 18h10",
    "align-center": "M4 6h16M7 10h10M4 14h16M7 18h10",
    "align-right": "M4 6h16M10 10h10M4 14h16M10 18h10",
    "list": "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
    "list-ordered": "M10 6h10M10 12h10M10 18h10M4 5l1.5-1v5M3.5 14.5a1.5 1.5 0 0 1 3 .5c0 1-3 2-3 3.5h3",
    "checklist": "M3.5 6.5 5 8l2.5-3M3.5 14.5 5 16l2.5-3M11 7h9M11 15h9",
    "quote": "M6 17c-1.5 0-2.5-1.2-2.5-3 0-3.5 2.5-6.5 5.5-7M15 17c-1.5 0-2.5-1.2-2.5-3 0-3.5 2.5-6.5 5.5-7M4 13h4v4H4zM13 13h4v4h-4z",
    "code": "m9 8-4 4 4 4M15 8l4 4-4 4",
    "code-block": "M4 5h16v14H4zM10 10l-2 2 2 2M14 10l2 2-2 2",
    "link": "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
    "table": "M4 5h16v14H4zM4 10h16M4 15h16M10 5v14",
    "image": "M4 5h16v14H4zM4 16l5-5 4 4 2-2 5 5M15.5 9.5h.01",
    "row-insert": "M4 4h16v6H4zM12 14v6M9 17h6",
    "row-delete": "M4 4h16v6H4zM9 17h6",
    "col-insert": "M4 4h6v16H4zM14 12h6M17 9v6",
    "col-delete": "M4 4h6v16H4zM14 12h6",
    "sort-asc": "M7 4v16M3.5 16.5 7 20l3.5-3.5M14 6h3M14 11h5M14 16h7",
    "sort-desc": "M7 4v16M3.5 16.5 7 20l3.5-3.5M14 6h7M14 11h5M14 16h3",
    "sort-range": "M6 4v16M3 17l3 3 3-3M3 7l3-3 3 3M12 6h9M12 11h7M12 16h5M18 15l2 2 2-2",
    "freeze": "M4 5h16v14H4zM4 9h16",
    "decimals-more": "M4 17h.01M8 13a2 2 0 1 1 4 0v2a2 2 0 1 1-4 0zM15 15h6M18 12v6",
    "decimals-less": "M4 17h.01M8 13a2 2 0 1 1 4 0v2a2 2 0 1 1-4 0zM15 15h6",
    "select": "M5 4l12 6-5 1.5L9.5 17z",
    "pen": "M4 20l1-4L16 5a2.1 2.1 0 0 1 3 3L8 19zM14 7l3 3",
    "rect": "M4 6h16v12H4z",
    "ellipse": "M12 6c4.4 0 8 2.7 8 6s-3.6 6-8 6-8-2.7-8-6 3.6-6 8-6z",
    "arrow": "M5 19 19 5M10 5h9v9",
    "line": "M5 19 19 5",
    "note": "M5 4h14v10l-6 6H5zM13 20v-6h6",
    "text": "M5 6V4h14v2M12 4v16M9 20h6",
    "eraser": "M8 20h12M5.5 14.5l8-8a2 2 0 0 1 2.8 0l2.2 2.2a2 2 0 0 1 0 2.8L11 19H8z",
    "fit": "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
    "plus": "M12 5v14M5 12h14",
    "minus": "M5 12h14",
    "trash": "M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3",
    "edit": "M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16zM13.5 6.5l4 4",
    "eye": "M2.5 12S6 5 12 5s9.5 7 9.5 7-3.5 7-9.5 7S2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
    "heading": "M6 4v16M18 4v16M6 12h12",
    "front": "M8 8h12v12H8zM4 16V4h12",
    "text-color": "M6 16 11 4h2l5 12M8 12h8",
    "fill": "M5 11 12 4l7 7-7 7zM5 11h14M19 15s2 2.2 2 3.5a2 2 0 0 1-4 0c0-1.3 2-3.5 2-3.5",
    "borders": "M4 4h16v16H4zM4 12h16M12 4v16",
    "wrap": "M4 6h16M4 12h13a3 3 0 0 1 0 6h-4M15 16l-2 2 2 2M4 18h5",
    "merge": "M4 5h16v14H4zM8 12h8M10 9.5 7.5 12l2.5 2.5M14 9.5l2.5 2.5-2.5 2.5",
    "cell-note": "M5 4h14v12H9l-4 4zM8 8h8M8 12h5",
    "cf": "M4 5h16v14H4zM4 12h16M12 5v14M14.5 14.5h3v2h-3z",
    "validation": "M4 5h16v6H4zM15 7l1.5 1.5L18 7M4 14h7M4 18h7M14 16l2 2 4-4",
    "chart": "M4 20h16M7 16v-5M12 16V6M17 16v-8",
    "search": "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM15.5 15.5 20 20",
    "filter": "M4 5h16l-6 7.5V19l-4-2v-4.5z",
    "freeze-sel": "M4 5h16v14H4zM4 10h16M9 5v14",
    "hide-rows": "M4 6h16M4 18h16M7 10l10 4M17 10 7 14",
    "hide-cols": "M6 4v16M18 4v16M10 7l4 10M14 7l-4 10",
    "unhide": "M2.5 12S6 5 12 5s9.5 7 9.5 7-3.5 7-9.5 7S2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM4 4l16 16",
    "clear-format": "M6 4h12M12 4 9 20M4 20h8M15 14l5 5M20 14l-5 5",
}


def icon(name: str) -> str:
    path = PATHS.get(name)
    if not path:
        return ""
    return ('<svg class="ic" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" '
            'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'<path d="{path}"/></svg>')


def button(action: str, label: str, icon_name: str = "", extra: str = "", primary: bool = False,
           pressed: bool | None = None) -> str:
    """A toolbar button; the label (English, translated in the page) is its title, or its text without an icon."""
    classes = ' class="primary"' if primary else ""
    state = f' aria-pressed="{"true" if pressed else "false"}"' if pressed is not None else ""
    shown = icon(icon_name)
    inner = shown if shown else f'<span data-t="{escape(label, quote=True)}">{escape(label)}</span>'
    return (f'<button type="button" data-act="{escape(action, quote=True)}"{classes}{state} '
            f'data-t-title="{escape(label, quote=True)}" data-t-label="{escape(label, quote=True)}" '
            f'title="{escape(label, quote=True)}"{extra}>{inner}</button>')
