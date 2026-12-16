"""
Helpers for the tests that drive an AppliCE page in headless Chrome with real mouse and keyboard events: launch the
browser (the system's Chrome when the bundled build is not installed, else skip), render a kind's page into a folder,
and a fake runtime bridge (window.carlegid) that records what the page publishes and downloads.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.assistant.artifacts import kinds

BRIDGE = """window.__published = []; window.__downloads = []; window.__store = {};
window.carlegid = { version: 1,
  capabilities: function () { return Promise.resolve({ role: "owner" }); },
  publish: function (change) { window.__published.push(JSON.parse(JSON.stringify(change)));
    return Promise.resolve({ version: window.__published.length + 1 }); },
  storage: { get: function (k) { return Promise.resolve(k in window.__store ? { found: true, value: window.__store[k] }
                                                                            : { found: false }); },
             set: function (k, v) { window.__store[k] = v; return Promise.resolve({ ok: true }); },
             delete: function (k) { delete window.__store[k]; return Promise.resolve({ ok: true }); },
             keys: function () { return Promise.resolve(Object.keys(window.__store)); } },
  selection: function () { return true; }, notify: function () {}, refresh: function () {} };"""


def browser(p, args: tuple[str, ...] = ()):
    reason: Exception | None = None
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(args=list(args), **options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def render(folder: Path, kind: str, files: dict, title: str) -> Path:
    """The kind's page written into `folder`; the path of its index.html."""
    for name, data in kinds.render(kind, files, title).items():
        target = folder / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return folder / "index.html"


def watch_errors(page) -> list[str]:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    return errors
