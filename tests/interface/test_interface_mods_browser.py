"""
RG-9 (first slice) in headless Chromium on the real index.html (skipped without a browser; no engine):
  - a theme mod's tokens change the page (its <style> of :root custom properties);
  - the chat bar keeps its look exactly: every computed colour of the message box's area is the same before and after,
    also after a change of light / dark theme while the mod is on;
  - a value that is not a plain token value never reaches the page; removing the mod restores the page.
"""

from __future__ import annotations

import pytest

from tests.interface.test_appearance_browser import _open, site  # noqa: F401  (the module's browser fixture)

pytest.importorskip("playwright.sync_api")

COMPOSER = """() => { const area = document.querySelector(".composer-area"); const out = [];
  for (const node of [area, ...area.querySelectorAll("*")]) { const s = getComputedStyle(node);
    out.push([s.color, s.backgroundColor, s.borderTopColor, s.boxShadow, s.outlineColor].join("|")); }
  return { composer: out.join("\\n"), body: getComputedStyle(document.body).backgroundColor }; }"""
GREEN = {"--bg-app": "#000000", "--bg-sidebar": "#000000", "--bg-elevated": "#0a0a0a", "--bg-input": "#0a0a0a",
         "--text": "#39ff14", "--text-soft": "#39ff14", "--text-muted": "#2ecc40", "--accent": "#39ff14",
         "--on-accent": "#000000", "--border": "#39ff14"}
# a theme or scheme change fades the colours (CSS transitions): read them once nothing runs, never mid-fade
SETTLED = "() => document.getAnimations().every((a) => !(a instanceof CSSTransition) || a.playState !== 'running')"
APPLY = """async (tokens) => { const m = await import("/js/components/interface_mods_theme.js"); m.applyModTheme(tokens);
  return document.getElementById("interface-mod-theme")?.textContent || ""; }"""


def test_a_theme_changes_the_page_and_never_the_chat_bar(site):  # noqa: F811
    context, page = _open(site, {"theme": "dark"})
    try:
        page.wait_for_function(SETTLED)
        before = page.evaluate(COMPOSER)
        css = page.evaluate(APPLY, GREEN)
        page.wait_for_function(SETTLED)
        after = page.evaluate(COMPOSER)
        assert "--bg-app: #000000" in css and ".composer-area" in css
        assert after["body"] == "rgb(0, 0, 0)" != before["body"]
        assert after["composer"] == before["composer"]
        page.evaluate("""async () => { const { appState } = await import("/js/state/app_state.js");
          appState.setPreference("theme", "light"); }""")
        page.wait_for_timeout(50)
        page.wait_for_function(SETTLED)
        light = page.evaluate(COMPOSER)
        page.evaluate(APPLY, None)
        page.wait_for_function(SETTLED)
        assert page.evaluate(COMPOSER)["composer"] == light["composer"]      # the light chat bar, untouched by the mod
        assert page.evaluate(APPLY, {"--bg-app": "red; } body { display: none", "--text": "url(x)"}) == ""
        assert page.evaluate(COMPOSER)["body"] != "rgb(0, 0, 0)"
    finally:
        context.close()


SETTINGS = """async () => {
  const { renderModsSettings } = await import("/js/components/interface_mods_settings.js");
  const { t } = await import("/js/i18n/index.js");                  // the page's language, whichever it is
  const mod = { name: "green-contrast", kind: "theme", version: "1.0", title: "Green, high contrast", description: "",
    enabled: false, tokens: { "--bg-app": "#000000", "--text": "#39ff14" } };
  const calls = [];
  let view = { on: true, mods: [mod], theme: null, tokens: ["--bg-app", "--text"] };
  const client = { request: async (path, options = {}) => { calls.push(`${options.method || "GET"} ${path}`);
    if (path.endsWith("/enable")) view = { ...view, mods: [{ ...mod, enabled: true }], theme: mod.tokens };
    return view; } };
  const place = document.createElement("div"); document.body.append(place);
  await renderModsSettings(place, client);
  const preview = place.querySelector(".mods-preview").getAttribute("style");
  place.querySelector(".mods-item-actions button").click();
  await new Promise((done) => setTimeout(done, 50));
  const off = document.createElement("div"); document.body.append(off);
  await renderModsSettings(off, { request: async () => ({ on: false, mods: [], theme: null, tokens: [] }) });
  return { calls, preview, title: place.querySelector("h3").textContent === t("Mods"), enabled: !!place.querySelector(".mods-item.enabled"),
    button: place.querySelector(".mods-item-actions button").textContent === t("Disable"), offShown: off.isConnected,
    applied: getComputedStyle(document.body).backgroundColor };
}"""


def test_settings_lists_previews_and_enables_a_mod_and_hides_itself_when_off(site):  # noqa: F811
    context, page = _open(site, {"theme": "dark"})
    try:
        state = page.evaluate(SETTINGS)
        assert state["calls"] == ["GET /api/interface-mods", "POST /api/interface-mods/green-contrast/enable"]
        assert "--bg-app: #000000" in state["preview"] and state["title"]
        assert state["enabled"] and state["button"] and state["applied"] == "rgb(0, 0, 0)"
        assert state["offShown"] is False                                   # interface.mods off: no section
    finally:
        context.close()
