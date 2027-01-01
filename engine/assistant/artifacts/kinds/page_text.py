"""
The labels of the office kinds' pages (document editor, spreadsheet, whiteboard, slides) in every language.

A page runs sandboxed and offline, so it cannot load the interface's catalogs: the kind puts the translations of the
labels it uses into the page, as the JSON island #carlegid-texts {language: {English: translation}}, and
assets/office.js picks the browser's language (English when a catalog lacks a label). The labels are marked here, so
scripts/i18n/extract_i18n.py collects them into interface/i18n/<code>.json like every other text.

  island(labels)    the escaped JSON of the translations of those labels (for theme.page's body)
  span(label, **params)   a <span data-t> showing the English label (params filled in), which the page's script
                    translates (assets/applice_kit.js); the params ride as data-* attributes
  COMMON            the labels of office.js (save, unsaved, ask, newer version)
  NO_DOWNLOAD       what a page says where its frame starts no download (office.js, applice_kit.js)
"""

from __future__ import annotations

import json
from functools import lru_cache
from html import escape

from engine.core.i18n import _read, catalog_codes, mark
from engine.assistant.artifacts.kinds.theme import json_island

NO_DOWNLOAD = mark("Download is not available in this preview: open the AppliCE on its own page")
COMMON = (
    NO_DOWNLOAD, mark("Save"), mark("Saving…"), mark("Saved"), mark("Saved as version {version}"), mark("Not saved: {reason}"),
    mark("Unsaved changes"), mark("Downloaded {name} (open it in CarlEgid to save versions)"), mark("Ask CarlEgid"),
    mark("Sent to the chat"), mark("There is a newer version"), mark("Reload"), mark("Keep my changes"),
    mark("Undo"), mark("Redo"), mark("Edited in the page"),
)


@lru_cache(maxsize=32)
def translations(labels: tuple[str, ...], common: bool = True) -> dict[str, dict[str, str]]:
    """{language: {label: translation}} of the labels (and COMMON's), read once per set of labels; the catalogs are not
    kept (LANG-1: 17 of them, about 29 MB)."""
    wanted = tuple(dict.fromkeys((COMMON if common else ()) + tuple(labels)))
    found: dict[str, dict[str, str]] = {}
    for code in catalog_codes():
        catalog = _read(code)
        found[code] = {label: catalog[label] for label in wanted if catalog.get(label)}
    return found


def island(labels: tuple[str, ...], common: bool = True) -> str:
    """The <script type="application/json" id="carlegid-texts"> element with the translations (COMMON's too, unless
    the page has no editor)."""
    text = json_island(json.dumps(translations(tuple(labels), common), ensure_ascii=False, separators=(",", ":")))
    return f'<script type="application/json" id="carlegid-texts">{text}</script>'


def span(label: str, **params) -> str:
    """A label the page translates: data-t holds the English, the params ride as data-* attributes."""
    shown = label.format(**params) if params else label
    extra = "".join(f' data-{name}="{escape(str(value))}"' for name, value in params.items())
    return f'<span data-t="{escape(label)}"{extra}>{escape(shown)}</span>'
