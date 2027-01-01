"""
The in-page editor of the small kinds (quiz, timeline, tracker, code, form, dashboard): what a page carries so that
its owner (or an editor) can change it without the language model, and a reader pays nothing for it. The slides use
it too, without the core, for their chart and shape tools (slides_page.py).

A reader's page gets only a hidden marker and a few lines of script (assets/edit_boot.js). After the page has loaded,
the boot asks the runtime bridge who is looking (window.carlegid.capabilities(): the owner or an editor edit; a page
opened alone, without the bridge, edits too and its Save downloads the source file); only then it loads two files of
the version, as react loads its compiled component:

  _vendor/carlegid-<kind>-edit.<sha>.js   the editor: its style sheet, the translations of its labels, assets/edit_core.js (Edit
                                / Done, Save and Ctrl+S, autosave, the unsaved dot, undo / redo, the draft kept per
                                viewer and offered back, the newer-version notice, publish through the bridge) and the
                                kind's own script. The same bytes at every publish and for every page of the kind
                                (the store keeps one blob; a kind of kind_code.SHARED lists it in its Code's parts, so
                                the artifacts origin serves it at its one shared address, kept once by the browser)
  _build/<kind>-data.<sha>.js   the version's data as the editor reads it (window.CarlEgidEditData)

  editor(kind, scripts, styles, labels, data)   (the marker for the page's body, the two files for the version)
  code(kind, scripts, styles, labels, core)     (path, bytes) of the editor alone (what editor() adds)
  on_demand(kind, name, scripts, labels, styles) (_vendor/carlegid-<kind>-<name>.<sha>.js, bytes) of scripts a page
                                                loads when a reader first needs them,
                                                with the translations of their labels (window.CarlEgidDemandTexts)
                                                and their style sheets (added to the page's head)
  BOOT                                          the boot script, inlined after the kind's own script
  LABELS                                        the labels of edit_core.js (every kind's editor carries them)
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from html import escape

from engine.assistant.artifacts.kinds.base import Files, asset
from engine.assistant.artifacts.kinds.kind_code import named
from engine.assistant.artifacts.kinds.page_text import translations
from engine.assistant.artifacts.kinds.vendored import BUILD
from engine.core.i18n import mark

BOOT = "edit_boot.js"
LABELS = (
    mark("Edit"), mark("Done"), mark("Editing"), mark("Unsaved changes from your last visit"), mark("Restore"),
    mark("Discard"), mark("Move up"), mark("Move down"), mark("Delete"), mark("Duplicate"), mark("Title"),
    mark("Preview"), mark("Deleted: {name}"),
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


@lru_cache(maxsize=32)
def code(kind: str, scripts: tuple[str, ...], styles: tuple[str, ...], labels: tuple[str, ...],
         core: bool = True) -> tuple[str, bytes]:
    """(_vendor/carlegid-<kind>-edit.<sha>.js, its bytes): the editor of editor(), the same for every page."""
    css = "\n".join(asset(name) for name in (("edit_core.css",) if core else ()) + styles)
    texts = translations(tuple(dict.fromkeys((LABELS if core else ()) + labels)), core)
    script = ("(function () { var s = document.createElement(\"style\"); s.textContent = "
              + json.dumps(css, ensure_ascii=False) + "; document.head.appendChild(s); })();\n"
              "window.CarlEgidEditTexts = " + json.dumps(texts, ensure_ascii=False, separators=(",", ":")) + ";\n"
              + "\n".join(asset(name) for name in (("edit_core.js",) if core else ()) + scripts) + "\n")
    return named(kind, "js", script.encode("utf-8"), "edit")


@lru_cache(maxsize=32)
def on_demand(kind: str, name: str, scripts: tuple[str, ...], labels: tuple[str, ...] = (),
              styles: tuple[str, ...] = ()) -> tuple[str, bytes]:
    """(_vendor/carlegid-<kind>-<name>.<sha>.js, its bytes): scripts a page loads only when a reader first needs them
    (the dashboard's PNG / CSV download, the code kind's Run and Preview); the same bytes at every publish. `labels` ride
    along translated, merged into window.CarlEgidDemandTexts {language: {English: translation}}, so the page's own
    island does not carry them."""
    texts = ""
    if labels:
        found = json.dumps(translations(tuple(labels), False), ensure_ascii=False, separators=(",", ":"))
        texts = ("(function (all) { var T = window.CarlEgidDemandTexts = window.CarlEgidDemandTexts || {};\n"
                 "  Object.keys(all).forEach(function (l) { T[l] = Object.assign(T[l] || {}, all[l]); }); })("
                 + found + ");\n")
    if styles:
        css = "\n".join(asset(style) for style in styles)
        texts += ("(function () { var s = document.createElement(\"style\"); s.textContent = "
                  + json.dumps(css, ensure_ascii=False) + "; document.head.appendChild(s); })();\n")
    data = (texts + "\n".join(asset(script) for script in scripts) + "\n").encode("utf-8")
    return named(kind, "js", data, name)


def editor(kind: str, scripts: tuple[str, ...], styles: tuple[str, ...], labels: tuple[str, ...],
           data: object, core: bool = True) -> tuple[str, Files]:
    """(the hidden marker the boot reads, {path: bytes} of the editor and of the data, to add to the version);
    core=False leaves edit_core out: a kind whose page already is an editor (slides) adds only its own tools."""
    code_path, built = code(kind, scripts, styles, labels, core)
    payload = ("window.CarlEgidEditData = " + json.dumps(data, ensure_ascii=False, separators=(",", ":"))
               + ";\n").encode("utf-8")
    data_path = f"{BUILD}{kind}-data.{_sha(payload)}.js"
    marker = (f'<div id="ce-edit" data-kind="{escape(kind)}" data-code="{escape(code_path)}" '
              f'data-data="{escape(data_path)}" hidden></div>')
    return marker, {code_path: built, data_path: payload}
