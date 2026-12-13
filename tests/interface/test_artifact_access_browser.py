"""
The artifact panel's accessibility and phone audit (docs/ARTIFACTS.md §10), in headless Chromium on the real modules
and style sheets, with a fake engine client (skipped without a browser):
  - keyboard only: the version arrows keep the focus (a control that becomes disabled passes it on) and the version
    shown is announced; Preview | Code is one Tab stop the arrows move and choose; "More actions" says it opens a
    menu and whether it is open, Tab closes the menu; the version history opens with the focus inside, as a named
    region, and Escape closes the pane (not the panel) and gives the focus back to "More actions"; the share dialog
    keeps the focus on a choice it draws again; the focus is visible;
  - every visible control has a name; its "View" buttons say which version;
  - a phone (360 and 430 px wide, touch): the panel is a full-screen sheet and every control of the header is at
    least 44 x 44 px; with reduced motion nothing transitions;
  - contrast: the title, subtitle, version label, an unchosen segment and the primary tool at least 4.5:1 in the
    dark and the light theme;
  - the More menu (live check 2026-12-13): Delete last, after a separator, styled as danger, reached with End,
    asking before it deletes.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

playwright = pytest.importorskip("playwright.sync_api")

MOUNT = r"""
async () => {
  for (const name of ["tokens", "layout", "artifacts", "artifacts_live", "artifacts_comments", "artifacts_access"]) {
    const link = document.createElement("link");
    link.rel = "stylesheet"; link.href = `/css/${name}.css`;
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; document.head.append(link); });
  }
  document.body.style.margin = "0";
  document.body.innerHTML = '<div style="display:flex;height:100vh"><main style="flex:1">chat</main>'
    + '<aside id="artifact-panel" class="artifact-panel" hidden></aside></div><div id="dialog-layer"></div>';
  const { appState } = await import("/js/state/app_state.js");
  appState.set({ config: {} });
  const record = { artifact: { id: "a1", title: "Budget 2026", kind: "page", current_version: 3, is_owner: true,
    created_at: "2026-11-10T10:00:00Z", url: "/a/a1/" },
    versions: [{ version: 3, created_at: "2026-11-15T09:00:00Z", author: "user", label: "" },
               { version: 2, created_at: "2026-11-12T10:00:00Z", author: "page", label: "edit" },
               { version: 1, created_at: "2026-11-10T10:00:00Z", author: "assistant", label: "first" }] };
  const client = { url: (p) => `/none${p}`, authHeaders: () => ({}), withToken: (u) => u,
    async request(path) {
      if (path.includes("/source")) return { path: "index.html", content: "<h1>Budget</h1>\n<p>2026</p>" };
      if (path.startsWith("/api/artifacts/a1")) return JSON.parse(JSON.stringify(record));
      return {};
    } };
  const { openArtifactViewer } = await import("/js/components/artifact_viewer.js");
  await openArtifactViewer(client, "a1");
  await new Promise((resolve) => setTimeout(resolve, 50));
  return true;
}
"""

PROBE = r"""
() => {
  const panel = document.getElementById("artifact-panel");
  const visible = (node) => node.getClientRects().length > 0 && !node.closest("[hidden]");
  const name = (node) => (node.getAttribute("aria-label") || node.textContent || node.getAttribute("title") || "").trim();
  const controls = [...panel.querySelectorAll("button, select, input, textarea, [tabindex]")].filter(visible)
    .filter((node) => node.tagName !== "IFRAME");
  const active = document.activeElement;
  const style = active ? getComputedStyle(active) : null;
  const menu = document.querySelector(".artifact-menu");
  const more = panel.querySelector(".artifact-more");
  const status = panel.querySelector(".artifact-access-status");
  const side = panel.querySelector(".artifact-side");
  return {
    unnamed: controls.filter((node) => !name(node)).map((node) => node.outerHTML.slice(0, 80)),
    active: active ? name(active) : "", activeRole: active?.getAttribute("role") || "",
    inSide: Boolean(active?.closest(".artifact-side")), outline: style ? [style.outlineStyle, style.outlineWidth] : [],
    menu: Boolean(menu), expanded: more?.getAttribute("aria-expanded"), popup: more?.getAttribute("aria-haspopup"),
    status: status?.textContent || "", statusRole: status?.getAttribute("role") || "",
    sideHidden: side?.hidden, sideRole: [side?.getAttribute("role"), side?.getAttribute("aria-label")],
    panelHidden: panel.hidden, radios: [...panel.querySelectorAll('.artifact-header [role="radio"]')]
      .map((node) => [name(node), node.getAttribute("aria-checked"), node.getAttribute("tabindex")]),
    viewNames: side ? [...side.querySelectorAll(".artifact-version-actions button")].map(name) : [],
  };
}
"""

SHARE = r"""
async () => {
  const { openArtifactShareDialog } = await import("/js/components/artifact_share.js");
  const client = { url: (p) => `http://engine${p}`, authHeaders: () => ({}),
    async request(path, options = {}) {
      if (path.includes("/share") && options.method) return { visibility: "shared", share_url: "/a/a1/@k/" };
      return path.includes("members") ? { members: [], candidates: [] } : {};
    } };
  openArtifactShareDialog(client, { id: "a1", title: "Budget", visibility: "private", current_version: 3 });
  return true;
}
"""

GEOMETRY = r"""
() => {
  const panel = document.getElementById("artifact-panel");
  const rect = panel.getBoundingClientRect();
  const small = [...panel.querySelectorAll(".artifact-header button")].filter((node) => node.getClientRects().length)
    .map((node) => [node.getAttribute("aria-label") || node.textContent.trim(), node.getBoundingClientRect()])
    .filter(([, box]) => box.width < 44 || box.height < 44).map(([label, box]) => `${label} ${box.width}x${box.height}`);
  return { coarse: matchMedia("(pointer: coarse)").matches, panel: [rect.left, rect.top, rect.width, rect.height],
    small, transition: getComputedStyle(panel.querySelector(".artifact-tool")).transitionDuration };
}
"""

CONTRAST = r"""
() => {
  const parse = (text) => (text.match(/[\d.]+/g) || []).map(Number);
  const background = (node) => {
    const layers = [];
    for (let at = node; at; at = at.parentElement) {
      const [r, g, b, a = 1] = parse(getComputedStyle(at).backgroundColor);
      if (a > 0) layers.push([r, g, b, a]);
      if (a >= 1) break;
    }
    let colour = [255, 255, 255];
    for (const [r, g, b, a] of layers.reverse()) colour = [r * a + colour[0] * (1 - a), g * a + colour[1] * (1 - a), b * a + colour[2] * (1 - a)];
    return colour;
  };
  const luminance = ([r, g, b]) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  };
  const ratio = (node) => {
    const [r, g, b] = parse(getComputedStyle(node).color);
    const [l1, l2] = [luminance([r, g, b]), luminance(background(node))].sort((x, y) => y - x);
    return Math.round(((l1 + 0.05) / (l2 + 0.05)) * 100) / 100;
  };
  const panel = document.getElementById("artifact-panel");
  const pick = (selector) => panel.querySelector(selector);
  return Object.fromEntries([["subtitle", ".artifact-subtitle"], ["version", ".artifact-version-label"],
    ["title", ".artifact-title"], ["share", ".artifact-tool.primary"], ["segment", ".artifact-segment:not(.on)"]]
    .filter(([, selector]) => pick(selector)).map(([key, selector]) => [key, ratio(pick(selector))]));
}
"""


def _serve():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _open(browser, base, **context):
    page = browser.new_context(**context).new_page()
    page.goto(f"{base}/js/state/app_state.js", wait_until="domcontentloaded")
    page.set_content('<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">'
                     "</head><body></body></html>")                      # index.html's viewport line
    assert page.evaluate(MOUNT)
    return page


def _focus(page, selector):
    page.evaluate(f"() => document.querySelector({selector!r}).focus()")


def test_the_panel_works_with_the_keyboard_alone():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _open(browser, f"http://127.0.0.1:{server.server_address[1]}", viewport={"width": 1280, "height": 800},
                         color_scheme="light")
            probe = page.evaluate(PROBE)
            assert probe["unnamed"] == []
            assert probe["popup"] == "menu" and probe["expanded"] == "false"
            assert [radio[2] for radio in probe["radios"]] == ["0", "-1"]          # one Tab stop: the chosen one
            assert page.evaluate(CONTRAST) and min(page.evaluate(CONTRAST).values()) >= 4.5, page.evaluate(CONTRAST)

            # the version arrows keep the focus; the version shown is announced
            _focus(page, '[aria-label="Previous version"]')
            page.keyboard.press("Enter")
            page.wait_for_timeout(120)
            probe = page.evaluate(PROBE)
            assert probe["active"] == "Previous version" and probe["status"] == "Version 2"
            assert probe["statusRole"] == "status"
            assert probe["outline"][0] != "none" and probe["outline"][1] == "2px"      # a visible focus
            page.keyboard.press("Enter")                                            # v1: "Previous" is disabled now
            page.wait_for_timeout(120)
            probe = page.evaluate(PROBE)
            assert probe["active"] == "Next version" and probe["status"] == "Version 1"

            # Preview | Code: the arrows move and choose, the focus stays on the chosen radio
            _focus(page, '.artifact-header [role="radio"][aria-checked="true"]')
            page.keyboard.press("ArrowRight")
            page.wait_for_timeout(80)
            probe = page.evaluate(PROBE)
            assert probe["active"] == "Code" and probe["activeRole"] == "radio"
            assert probe["radios"] == [["Preview", "false", "-1"], ["Code", "true", "0"]]
            page.keyboard.press("ArrowLeft")
            page.wait_for_timeout(80)
            assert page.evaluate(PROBE)["active"] == "Preview"

            # "More actions": the menu opens with the focus in it, says so, Tab closes it
            _focus(page, ".artifact-more")
            page.keyboard.press("Enter")
            page.wait_for_timeout(50)
            probe = page.evaluate(PROBE)
            assert probe["menu"] and probe["expanded"] == "true"
            page.keyboard.press("Tab")
            probe = page.evaluate(PROBE)
            assert not probe["menu"] and probe["expanded"] == "false"

            # the version history: focus inside a named region; Escape closes the pane, not the panel
            _focus(page, ".artifact-more")
            page.keyboard.press("Enter")
            page.wait_for_timeout(50)
            for _ in range(3):                                   # Customize, Pin, Open in a new tab, Version history
                page.keyboard.press("ArrowDown")
            page.keyboard.press("Enter")
            page.wait_for_timeout(80)
            probe = page.evaluate(PROBE)
            assert probe["sideHidden"] is False and probe["inSide"], probe
            assert probe["sideRole"] == ["region", "Version history"]
            assert "View version 3" in probe["viewNames"] and "Restore version 2" in probe["viewNames"]
            page.keyboard.press("Escape")
            page.wait_for_timeout(80)
            probe = page.evaluate(PROBE)
            assert probe["sideHidden"] is True and probe["panelHidden"] is False
            assert probe["active"] == "More actions"

            # the share dialog draws itself again after a choice: the focus stays on that choice
            page.evaluate(SHARE)
            page.wait_for_timeout(80)
            _focus(page, 'input[name="artifact-visibility"][value="shared"]')
            page.keyboard.press("Space")
            page.wait_for_timeout(150)
            assert page.evaluate("() => [document.activeElement.name, document.activeElement.value, "
                                 "document.activeElement.checked]") == ["artifact-visibility", "shared", True]
            browser.close()
    finally:
        server.shutdown()


def test_a_phone_gets_a_full_screen_sheet_large_targets_and_no_motion():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            base = f"http://127.0.0.1:{server.server_address[1]}"
            for width in (360, 430):
                page = _open(browser, base, viewport={"width": width, "height": 800}, is_mobile=True, has_touch=True,
                             device_scale_factor=2, reduced_motion="reduce", color_scheme="dark")
                found = page.evaluate(GEOMETRY)
                assert found["coarse"] is True
                assert found["panel"][:3] == [0, 0, width]                        # covers the chat, full width
                assert found["small"] == [], found["small"]
                assert found["transition"] in ("0s", "0s, 0s, 0s")
                assert min(page.evaluate(CONTRAST).values()) >= 4.5, page.evaluate(CONTRAST)
                assert page.evaluate(PROBE)["unnamed"] == []
                page.context.close()
            browser.close()
    finally:
        server.shutdown()


HEADER = r"""
(width) => {
  const panel = document.getElementById("artifact-panel");
  panel.style.width = `${width}px`;
  panel.style.flex = "none";
  const header = panel.querySelector(".artifact-header");
  const title = header.querySelector(".artifact-title");
  const tools = header.querySelector(".artifact-header-tools");
  const right = header.getBoundingClientRect().right;
  return { height: header.getBoundingClientRect().height, title: title.getBoundingClientRect().width,
    whole: title.scrollWidth <= title.clientWidth + 1,
    overflow: [...tools.children].some((node) => node.getBoundingClientRect().right > right + 0.5),
    versions: Boolean(header.querySelector(".artifact-version-switch")),
    names: [...header.querySelectorAll(".artifact-segment, .artifact-tool.primary")]
      .map((node) => node.getAttribute("aria-label") || node.getAttribute("title") || "") };
}
"""


def test_the_title_stays_in_sight_beside_the_tools():
    """Live 2026-12-13: with the version arrows the tools of a panel beside the chat (~670 px) squeezed the title to
    nothing and pushed Close onto a row of its own; a narrow header shows the tools' icons only and keeps the title."""
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _open(browser, f"http://127.0.0.1:{server.server_address[1]}", viewport={"width": 1400, "height": 900})
            wide = page.evaluate(HEADER, 1000)
            beside = page.evaluate(HEADER, 671)
            narrow = page.evaluate(HEADER, 440)
            assert beside["versions"] is True
            assert wide["height"] <= 64 and wide["whole"], wide                     # words beside the whole title
            assert beside["height"] <= 64 and beside["whole"], beside              # one row, "Budget 2026" whole
            assert narrow["whole"] and not narrow["overflow"], narrow              # the tools under the title
            assert all(beside["names"]), beside["names"]                            # icons only, still named
            browser.close()
    finally:
        server.shutdown()


MENU = r"""
() => {
  const menu = document.querySelector(".artifact-menu");
  const children = [...menu.children];
  const name = (node) => node.querySelector(".artifact-menu-text > span")?.textContent.trim() || node.textContent.trim();
  return { items: children.map((node) => node.getAttribute("role") === "separator" ? "---" : name(node)),
    danger: [...menu.querySelectorAll(".danger")].map((node) => node.textContent.trim()),
    active: document.activeElement?.textContent.trim(),
    colour: getComputedStyle(menu.querySelector(".danger")).color, plain: getComputedStyle(menu.querySelector("button")).color };
}
"""


def test_delete_comes_last_apart_and_asks_first():
    server = _serve()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = _open(browser, f"http://127.0.0.1:{server.server_address[1]}", viewport={"width": 1280, "height": 800})
            page.evaluate("() => document.querySelector('.artifact-more').focus()")
            page.keyboard.press("Enter")
            page.wait_for_timeout(60)
            out = page.evaluate(MENU)
            assert out["items"][-2:] == ["---", "Delete"], out["items"]
            assert "Save a copy" in out["items"] and out["items"].index("Save a copy") < out["items"].index("---")
            assert out["danger"] == ["Delete"] and out["colour"] != out["plain"]
            page.keyboard.press("End")
            assert page.evaluate(MENU)["active"] == "Delete"
            page.keyboard.press("Enter")
            page.wait_for_timeout(80)
            assert page.evaluate("() => document.querySelector('.confirm-dialog')?.textContent.includes('Delete the artifact?')")
            page.keyboard.press("Escape")
            page.wait_for_timeout(80)
            assert page.evaluate("() => !document.querySelector('.confirm-dialog') && !document.getElementById('artifact-panel').hidden")
            browser.close()
    finally:
        server.shutdown()
