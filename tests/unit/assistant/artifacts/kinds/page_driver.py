"""Shared by the kinds' page tests: a kind rendered into a folder and opened in headless Chrome, driven with real mouse
and keyboard events, over a fake runtime bridge (the owner's role; publish, storage, db and downloads recorded in
window.__log). Skips when no Chrome build is installed."""

from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds

BRIDGE = r"""
(function () {
  var L = window.__log = { publish: [], storage: {}, db: {}, downloads: [] }, version = 1;
  function collection(name) {
    var docs = function () { return L.db[name] = L.db[name] || {}; };
    return {
      get: function (id) { var d = docs()[id]; return Promise.resolve({ found: !!d, document: d || null }); },
      set: function (id, data) {
        var old = docs()[id], d = { collection: name, id: id, data: JSON.parse(JSON.stringify(data)), version: old ? old.version + 1 : 1 };
        docs()[id] = d;
        return Promise.resolve(d);
      },
      update: function (id, data) { return this.set(id, data); },
      delete: function (id) { delete docs()[id]; return Promise.resolve({ deleted: true }); },
      list: function () { return Promise.resolve({ documents: Object.values(docs()), next: null }); },
      query: function () { return Promise.resolve({ documents: Object.values(docs()), next_offset: null }); }
    };
  }
  window.carlegid = {
    version: 1,
    capabilities: function () { return Promise.resolve({ role: "owner", capabilities: { storage: true, db: true, files: true } }); },
    viewer: function () { return Promise.resolve({ role: "owner", can_edit: true, owner: true }); },
    storage: {
      get: function (k) { return Promise.resolve(k in L.storage ? { key: k, found: true, value: L.storage[k] } : { key: k, found: false, value: null }); },
      set: function (k, v) { L.storage[k] = JSON.parse(JSON.stringify(v)); return Promise.resolve({ key: k, found: true, value: v }); },
      delete: function (k) { delete L.storage[k]; return Promise.resolve({ deleted: true }); },
      keys: function () { return Promise.resolve(Object.keys(L.storage)); }
    },
    db: {
      collection: collection,
      get: function (n, i) { return collection(n).get(i); }, set: function (n, i, d) { return collection(n).set(i, d); },
      update: function (n, i, d) { return collection(n).update(i, d); }, delete: function (n, i) { return collection(n).delete(i); },
      list: function (n) { return collection(n).list(); }, query: function (n) { return collection(n).query(); },
      collections: function () { return Promise.resolve([]); }, batch: function () { return Promise.resolve({}); }
    },
    publish: function (change) {
      version += 1;
      L.publish.push({ files: change.files, label: change.label, version: version });
      return Promise.resolve({ version: version });
    },
    ask: function () { return Promise.reject(new Error("no ask")); },
    selection: function () { return true; }, notify: function () {}, refresh: function () {},
    files: { download: function (n, c, t) { L.downloads.push({ name: n, type: t, content: c }); return Promise.resolve({ ok: true }); } }
  };
})();
"""


def browser(p):
    for options in ({"channel": "chrome"}, {}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chrome not available: {reason}")


def render(folder: Path, kind: str, files: dict, title: str = "") -> Path:
    for name, data in kinds.render(kind, files, title).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return folder / "index.html"


@contextlib.contextmanager
def opened(tmp_path: Path, kind: str, files: dict, title: str = "", bridge: bool = True, width: int = 1280,
           height: int = 900, locale: str = "en-US", **context):
    """(page, errors) for the kind's page; errors collects the page's uncaught exceptions."""
    playwright = pytest.importorskip("playwright.sync_api")
    index = render(tmp_path / "page", kind, files, title)
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            ctx = chrome.new_context(viewport={"width": width, "height": height}, locale=locale, **context)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            if bridge:
                page.add_init_script(BRIDGE)
            page.goto(index.as_uri())
            yield page, errors
        finally:
            chrome.close()


def published(page, name: str) -> str | None:
    """The last saved text of `name`, None when nothing was published."""
    log = page.evaluate("window.__log.publish")
    return log[-1]["files"][name] if log else None
