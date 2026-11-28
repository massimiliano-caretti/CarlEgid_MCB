"""
The labels of the office kinds' pages (document editor, spreadsheet, whiteboard, slides) in every language.

A page runs sandboxed and offline, so it cannot load the interface's catalogs: the kind puts the translations of the
labels it uses into the page, as the JSON island #carlegid-texts {language: {English: translation}}, and
assets/office.js picks the browser's language (English when a catalog lacks a label). The labels are marked here, so
scripts/i18n/extract_i18n.py collects them into interface/i18n/<code>.json like every other text.

  island(labels)    the escaped JSON of the translations of those labels (for theme.page's body)
  COMMON            the labels of office.js (save, unsaved, ask, newer version)
"""

from __future__ import annotations

import json
from functools import cache

from engine.core.i18n import CATALOG_DIR, catalog_codes, mark
from engine.assistant.artifacts.kinds.theme import json_island

COMMON = (
    mark("Save"), mark("Saving…"), mark("Saved"), mark("Saved as version {version}"), mark("Not saved: {reason}"),
    mark("Unsaved changes"), mark("Downloaded {name} (open it in CarlEgid to save versions)"), mark("Ask CarlEgid"),
    mark("Sent to the chat"), mark("There is a newer version"), mark("Reload"), mark("Keep my changes"),
    mark("Undo"), mark("Redo"), mark("Edited in the page"),
)


@cache
def _catalog(code: str) -> dict[str, str]:
    try:
        value = json.loads((CATALOG_DIR / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def translations(labels: tuple[str, ...], common: bool = True) -> dict[str, dict[str, str]]:
    wanted = tuple(dict.fromkeys((COMMON if common else ()) + tuple(labels)))
    return {code: {label: _catalog(code)[label] for label in wanted if _catalog(code).get(label)}
            for code in catalog_codes()}


def island(labels: tuple[str, ...], common: bool = True) -> str:
    """The <script type="application/json" id="carlegid-texts"> element with the translations (COMMON's too, unless
    the page has no editor)."""
    text = json_island(json.dumps(translations(tuple(labels), common), ensure_ascii=False, separators=(",", ":")))
    return f'<script type="application/json" id="carlegid-texts">{text}</script>'
