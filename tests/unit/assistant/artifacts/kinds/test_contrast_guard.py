"""
Readable text in a React AppliCE (engine/assistant/artifacts/kinds/assets/contrast_guard.js, appended by react.py).

Live 2026-12-14: a page about y = mx + q put its results in a fixed light box (#f5f5f5) and its exercise in another
(#eef2ff) without a text colour, and the dark theme's light ink made both unreadable. The guard measures the contrast
of every element with text against the first opaque background behind it and, below 3:1, gives it the near-black or
near-white that reads. Checked in a real headless Chromium (skipped when none starts).
"""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.kinds import react
from tests.support.kind_pages import whole

playwright = pytest.importorskip("playwright.sync_api")

APP = b"""import React, { useState } from 'react';
export default function App() {
  const [dark, setDark] = useState(false);
  return (
    <div>
      <p id="plain">Plain text on the page</p>
      <div id="box" style={{ background: '#f5f5f5', padding: '1rem' }}>
        <p id="inside">Light box, no colour of its own</p>
        <input id="field" defaultValue="3" />
      </div>
      <div id="chosen" style={{ background: '#1d4ed8', color: '#ffffff' }}>A colour the model chose well</div>
      <div id="later" style={{ background: dark ? '#111111' : 'transparent' }}><span id="late">Changes later</span></div>
      <button id="flip" onClick={() => setDark(true)}>flip</button>
      <svg><text id="svgtext" fill="#f5f5f5">svg</text></svg>
    </div>
  );
}
"""

PROBE = """() => {
  const rgb = (t) => t.match(/[\\d.]+/g).slice(0, 3).map(Number);
  const lum = (c) => { const v = c.map((x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]; };
  const ratio = (a, b) => { const x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };
  const back = (el) => { for (let n = el; n; n = n.parentElement) { const s = getComputedStyle(n).backgroundColor;
    const parts = s.match(/[\\d.]+/g); if (parts && (parts.length < 4 || +parts[3] >= 0.5)) return rgb(s); } return [255, 255, 255]; };
  const of = (id) => { const el = document.getElementById(id); return ratio(rgb(getComputedStyle(el).color), back(el)); };
  return { plain: of("plain"), inside: of("inside"), field: of("field"), chosen: getComputedStyle(document.getElementById("chosen")).color,
           late: of("late"), svg: document.getElementById("svgtext").style.color };
}"""


def _browser(p):
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def test_text_stays_readable_on_a_fixed_light_box_under_the_dark_theme(tmp_path):
    files = react.render({"App.jsx": APP}, "Contrast")
    assert "Readable text, always" in whole(files)
    for path, data in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page(color_scheme="dark")
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto((tmp_path / "index.html").as_uri())
            page.wait_for_selector("#box")
            page.wait_for_timeout(300)
            first = page.evaluate(PROBE)
            page.click("#flip")
            page.wait_for_timeout(300)
            second = page.evaluate(PROBE)
        finally:
            browser.close()
    assert not errors, errors
    assert first["plain"] >= 4.5                                  # the theme's own text: untouched and fine
    assert first["inside"] >= 4.5 and first["field"] >= 4.5      # light ink on the light box: made dark
    assert first["chosen"] == "rgb(255, 255, 255)"               # a good choice of the model is left alone
    assert second["late"] >= 4.5                                  # a background set after the first render
    assert first["svg"] == ""                                     # SVG text (charts) is never touched
