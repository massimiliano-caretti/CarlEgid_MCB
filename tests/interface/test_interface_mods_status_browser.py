"""
RG-9 (third slice) in headless Chromium on the real index.html (skipped without a browser; no engine):
  - an enabled status segment shows its line in the top bar (after its spacer), never in the message box's area: the
    chat bar's markup, every computed style and its box (place and size) are the same before and after;
  - the line is filled from the values the interface already holds (the context meter's fill, the to-do count, the
    chat events: the model, the running agents) and written as text: a value with markup stays text;
  - a burst of changes is one shared tick (a few writes, never one per change); a draw's cost is measured;
  - its text is readable (4.5:1 or more) in the light and the dark theme; reduced motion: no fade;
  - a narrow window hides it; interface.mods off (or the segment disabled) removes it;
  - Settings > Mods previews a segment, and the template being written, without enabling it.
"""

from __future__ import annotations

import pytest

from tests.interface.test_appearance_browser import _open, site  # noqa: F401  (the module's browser fixture)
from tests.interface.test_interface_mods_panels_browser import COMPOSER

pytest.importorskip("playwright.sync_api")

SEGMENTS = [{"name": "context", "kind": "status", "version": "1.0", "title": "Model and context", "description": "",
             "enabled": True, "tokens": {}, "template": "{model} · {tokens} · {context}"},
            {"name": "work", "kind": "status", "version": "1", "title": "Work", "description": "", "enabled": True,
             "tokens": {}, "template": "Agents {agents} · To do {todos} · {branch}"},
            {"name": "off", "kind": "status", "version": "1", "title": "Off", "description": "", "enabled": False,
             "tokens": {}, "template": "{time}"}]
BOX = """() => { const r = document.querySelector(".composer").getBoundingClientRect();
  const a = document.querySelector(".composer-area").getBoundingClientRect();
  return [r.x, r.y, r.width, r.height, a.x, a.y, a.width, a.height]; }"""
APPLY = """async ([view]) => {
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ contextUsage: { used: 9800, window: 16384 }, todoCount: 3 });
  const { applyMods } = await import("/js/components/interface_mods_apply.js");
  await applyMods({ url: (p) => p, request: async () => { throw new Error("no engine"); } }, view);
  const line = document.getElementById("mod-status");
  return { parent: line?.parentElement?.className || "", afterSpacer: line?.previousElementSibling?.className || "",
           inComposer: !!document.querySelector(".composer-area #mod-status"),
           texts: [...(line?.children || [])].map((span) => span.textContent), label: line?.getAttribute("aria-label") };
}"""
EVENTS = """async () => {
  const { appState } = await import("/js/state/app_state.js");
  const { StatusBar } = await import("/js/components/status_bar.js");
  const bar = new StatusBar({ client: { statusLine: async () => ({ configured: false }) }, element: document.createElement("div") });
  const line = document.getElementById("mod-status");
  let writes = 0;
  new MutationObserver((records) => { writes += records.length; }).observe(line, { childList: true, subtree: true, characterData: true });
  bar.observe({ type: "message_start", model: '<img src=x onerror="window.__xss=1">' });
  bar.observe({ type: "agents", agents: [{ id: "a1" }, { id: "a2" }, { name: "no id" }] });
  for (let i = 1; i <= 50; i += 1) appState.set({ contextUsage: { used: 100 * i, window: 10000 } });
  await new Promise((done) => setTimeout(done, 1300));
  const texts = [...line.children].map((span) => span.textContent);
  const { drawStatus } = await import("/js/components/interface_mods_status.js");
  const start = performance.now();
  for (let i = 0; i < 1000; i += 1) { appState.data.contextUsage = { used: i, window: 10000 }; drawStatus(); }
  const perDraw = (performance.now() - start) / 1000;
  return { texts, writes, perDraw, images: line.querySelectorAll("img").length, xss: window.__xss || 0 };
}"""
CONTRAST = """() => {
  const channel = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
  const lum = (css) => { const [r, g, b] = css.match(/[\\d.]+/g).map(Number); return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b); };
  const line = document.getElementById("mod-status"), span = line.querySelector(".mod-status-segment");
  const [a, b] = [lum(getComputedStyle(span).color), lum(getComputedStyle(line).backgroundColor)];
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}"""
FADES = """async (motion) => {
  const { appState } = await import("/js/state/app_state.js");
  document.documentElement.dataset.motion = motion;
  const line = document.getElementById("mod-status");
  const drawn = new Promise((done) => new MutationObserver((_, watcher) => { watcher.disconnect(); done(); })
    .observe(line, { childList: true, subtree: true, characterData: true }));
  appState.set({ todoCount: Math.floor(Math.random() * 1000) + 10 });
  await drawn;                                          // the shared tick drew it: a fade runs now, or none
  const fades = document.getAnimations().filter((a) => a.effect?.target?.classList?.contains("mod-status-segment")).length;
  delete document.documentElement.dataset.motion;
  return fades;
}"""


def test_a_status_segment_shows_in_the_top_bar_and_the_chat_bar_stays_the_same(site):  # noqa: F811
    context, page = _open(site, {"theme": "dark"}, width=1600)
    try:
        page.wait_for_selector("#home-starters button", state="attached")    # drawn with the empty chat, later on a slow PC
        before, box = page.evaluate(COMPOSER), page.evaluate(BOX)
        shown = page.evaluate(APPLY, [{"on": True, "mods": SEGMENTS, "theme": None, "tokens": []}])
        assert shown["parent"].startswith("topbar") and shown["afterSpacer"] == "topbar-spacer"
        assert shown["inComposer"] is False and shown["label"]
        assert shown["texts"][1] == "Agents 0 · To do 3 · –"                       # two enabled, the third is not
        assert shown["texts"][0].endswith(" · 9.8k · 60%") and len(shown["texts"]) == 2
        after = page.evaluate(COMPOSER)
        assert after["html"] == before["html"] and after["styles"] == before["styles"]
        assert page.evaluate(BOX) == box                                             # not moved, not resized
        events = page.evaluate(EVENTS)
        assert events["texts"][0].startswith("<img src=x onerror=") and events["texts"][0].endswith(" · 5k · 50%")
        assert events["images"] == 0 and events["xss"] == 0                          # a value is text, never markup
        assert events["texts"][1].startswith("Agents 2 · ")                           # the ones with an id
        assert events["writes"] <= 6                                                  # 52 changes, a shared tick
        assert events["perDraw"] < 0.5                                                # ms (about 0.02 measured, its fade included)
        print(f"status segment draw: {events['perDraw'] * 1000:.1f} µs for 2 segments, {events['writes']} writes")
        assert page.evaluate(CONTRAST) >= 4.5
        assert page.evaluate(FADES, "reduce") == 0 and page.evaluate(FADES, "") > 0
        assert page.evaluate(BOX) == box
        page.set_viewport_size({"width": 1000, "height": 800})
        assert page.evaluate("getComputedStyle(document.getElementById('mod-status')).display") == "none"
        page.evaluate("""async () => { const { applyMods } = await import("/js/components/interface_mods_apply.js");
          await applyMods({ url: (p) => p, request: async () => ({}) }, { on: false }); }""")
        assert page.evaluate("document.getElementById('mod-status')") is None
    finally:
        context.close()


def test_the_line_is_readable_in_the_light_theme(site):  # noqa: F811
    context, page = _open(site, {"theme": "light"}, width=1400)
    try:
        page.evaluate(APPLY, [{"on": True, "mods": SEGMENTS[:1], "theme": None, "tokens": []}])
        assert page.evaluate("document.documentElement.getAttribute('data-theme')") == "light"
        assert page.evaluate(CONTRAST) >= 4.5
    finally:
        context.close()


SETTINGS = """async ([mods]) => {
  const { renderModsSettings } = await import("/js/components/interface_mods_settings.js");
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ todoCount: 4 });
  const client = { url: (p) => p, request: async () => ({ on: true, mods, theme: null, tokens: [] }) };
  const place = document.createElement("div"); document.body.append(place);
  await renderModsSettings(place, client);
  const preview = place.querySelector(".mods-item .mods-status-preview")?.textContent;
  const kind = place.querySelector(".mods-kind-choice"); kind.value = "status"; kind.dispatchEvent(new Event("change"));
  const content = place.querySelector(".mods-css");
  content.value = "To do: {todos} <b>"; content.dispatchEvent(new Event("input"));
  const live = place.querySelector(".mods-add .mods-status-preview");
  return { preview, live: live.textContent, liveShown: !live.hidden, hint: place.querySelector(".mods-status-hint").textContent,
           rows: content.rows, maxLength: content.maxLength, line: !!document.getElementById("mod-status") };
}"""


def test_settings_previews_a_segment_before_it_is_enabled(site):  # noqa: F811
    context, page = _open(site, {"theme": "dark"})
    try:
        state = page.evaluate(SETTINGS, [[{**SEGMENTS[1], "enabled": False}]])
        assert state["preview"] == "Agents 0 · To do 4 · –" and state["line"] is False    # a preview, not enabled
        assert state["live"] == "To do: 4 <b>" and state["liveShown"]                      # written as text
        assert "{model}" in state["hint"] and "{todos}" in state["hint"]
        assert state["rows"] == 1 and state["maxLength"] == 120
    finally:
        context.close()
