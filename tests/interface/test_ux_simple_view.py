"""
UX-1 P1-P4 (docs/documenti_di_piano/UX_COMPLEXITY.md): less for a new person to read, nothing removed, no setting
changed. Checked in headless Chromium on the real index.html markup and stylesheets (skipped without a browser), in
node for the pure parts, and on the engine:
  - P1: every More entry whose page belongs to a feature carries that feature's mark; with the profile minimal those
    entries are set aside, and a group with no entry left (a network user's Training and models) goes with its title;
  - P2: an entry whose own setting is off (GET /api/config switched_off) is set aside while it is off, and the command
    palette still finds it, saying so; the engine names the API monitor when integrations.openai_api.monitor_size is 0;
  - P3: the Simple / Expert toggle at the top of Settings sets the Expert sections aside, is remembered per browser,
    and a search or a link to a place Simple sets aside shows Expert for that opening only;
  - P4: in Simple the Native connectors and the News sources fold into one summary line that opens the list;
  - the first view: Simple only for a fresh browser on a new install (no message in the chat database), Expert for
    every browser that held CarlEgid's state, every install in use, and an older engine.
"""

from __future__ import annotations

import re
import threading
from functools import partial
from http.server import ThreadingHTTPServer

import pytest

from engine.app.features import ROUTERS
from tests.interface.test_app_shell import INDEX, INTERFACE, _body_and_links, _browser, _Quiet
from tests.interface.test_review_interface import needs_node, run_node

playwright = pytest.importorskip("playwright.sync_api")

# Each More entry -> the engine module of the page it opens (P1: a feature's page carries the feature's mark)
ENTRY_ROUTES = {
    "open-user-actions": "engine.api.routes.knowledge.user_actions", "open-documents": "engine.api.routes.knowledge.knowledge",
    "open-skills": "engine.api.routes.knowledge.skill_editor", "open-team-channels": "engine.api.routes.chat.team_channels",
    "open-gallery": "engine.api.routes.files.gallery", "open-media-studio": "engine.api.routes.files.media_studio",
    "open-media-audio": "engine.api.routes.files.media_studio", "open-media-translate": "engine.api.routes.files.media_studio",
    "open-media-video": "engine.api.routes.files.media_studio", "open-training": "engine.api.routes.system.training",
    "open-data-builder": "engine.api.routes.system.data_builder", "open-model-arena": "engine.api.routes.system.model_arena",
    "open-model-hub": "engine.api.routes.system.model_hub", "open-metrics": "engine.api.routes.system.metrics",
    "open-api-monitor": "engine.api.routes.system.api_monitor", "open-cache-cleanup": "engine.api.routes.system.cache_cleanup",
    "open-live-checks": "engine.api.routes.system.live_checks", "open-admin": "engine.api.routes.system.admin",
}
# Entries of the interface itself, or marked with a feature their page's routes do not show (the memory panel reads
# core routes, the long-term memory is the memory feature's)
NOT_PAGES = {"show-archived", "open-palette", "open-settings", "open-memory"}


def test_every_more_entry_of_a_feature_is_marked_with_it():
    feature_of = {module.split(":")[0]: feature for feature, module in ROUTERS}
    more = INDEX[INDEX.index('id="sidebar-more-list"'):INDEX.index('<div class="sidebar-footer">')]
    entries = re.findall(r'<button class="sidebar-link" id="([a-z-]+)"([^>]*)>', more)
    assert {name for name, _ in entries} == set(ENTRY_ROUTES) | NOT_PAGES       # a new entry is sorted here
    for name, attributes in entries:
        if name in NOT_PAGES:
            continue
        feature = feature_of[ENTRY_ROUTES[name]]
        marked = re.search(r'data-feature="([a-z]+)"', attributes)
        assert (marked.group(1) if marked else "core") == feature, name


@pytest.fixture(scope="module")
def page():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            tab = browser.new_page(viewport={"width": 1280, "height": 800})
            tab.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            tab.evaluate("() => { try { localStorage.clear(); } catch (_) {} }")
            tab.evaluate(SETUP, list(_body_and_links()))
            yield tab
            browser.close()
    finally:
        server.shutdown()


SETUP = r"""
async ([body, links]) => {
  for (const href of links) {
    const link = Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/" + href });
    document.head.append(link);
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; });
  }
  document.body.innerHTML = body;
  const { appState } = await import("/js/state/app_state.js");
  const { applyFeatures } = await import("/js/state/features.js");
  const { Sidebar } = await import("/js/components/sidebar.js");
  const client = { request: async () => ({}), conversations: async () => [], url: (p) => p, authHeaders: () => ({}) };
  appState.set({ config: { access: { owner: true } }, showArchived: false, search: "", conversations: [] });
  new Sidebar(client, { onSelect() {}, onNewChat() {}, onDeleted() {}, onShare() {}, commands: () => [] });
  await new Promise((resolve) => setTimeout(resolve, 300));          // app_shell.js loads on demand
  window.__ux = { appState, applyFeatures,
    view: await import("/js/components/settings_view.js"), sources: await import("/js/components/command_palette_sources.js"),
    dom: await import("/js/utils/dom.js") };
  return true;
}
"""

MORE = r"""
async (config) => {
  const { appState, applyFeatures, sources } = window.__ux;
  appState.set({ config });
  applyFeatures(config);
  await new Promise((resolve) => setTimeout(resolve, 60));
  const shown = (id) => { const n = document.getElementById(id); return !n.hidden && getComputedStyle(n).display !== "none"; };
  return {
    entries: Object.fromEntries(["open-documents", "open-media-studio", "open-training", "open-api-monitor", "open-gallery",
      "open-model-arena"].map((id) => [id, shown(id)])),
    groups: Object.fromEntries([...document.querySelectorAll("#sidebar-more-list .more-group")].map((g) => [g.id, !g.hidden])),
    palette: Object.fromEntries(sources.pageEntries().map((entry) => [entry.key, entry.detail || ""])),
  };
}
"""

FULL = ["core", "memory", "knowledge", "coding", "documents", "desktop", "voice", "media", "cameras", "home", "browser", "api",
        "channels", "automations", "agents", "mcp", "backends", "finetuning"]


def test_p1_a_feature_out_of_the_profile_and_an_empty_group_are_set_aside(page):
    full = page.evaluate(MORE, {"access": {"owner": True}, "features": FULL})
    assert all(full["entries"].values()) and all(full["groups"].values())
    minimal = page.evaluate(MORE, {"access": {"owner": True}, "features": ["core"]})
    assert minimal["entries"] == {"open-documents": False, "open-media-studio": False, "open-training": False,
                                  "open-api-monitor": False, "open-gallery": True, "open-model-arena": True}
    assert all(minimal["groups"].values())                     # every group keeps an entry of the core
    guest = page.evaluate(MORE, {"access": {"owner": False}, "features": ["core"]})
    assert guest["groups"]["more-group-models"] is False       # Training and models: none for a network user
    assert guest["groups"]["more-group-general"] and guest["groups"]["more-group-system"]
    back = page.evaluate(MORE, {"access": {"owner": True}, "features": FULL})
    assert back["groups"]["more-group-models"] is True


def test_p2_an_entry_switched_off_leaves_more_and_the_palette_still_finds_it(page):
    off = page.evaluate(MORE, {"access": {"owner": True}, "features": FULL, "switched_off": ["api-monitor"]})
    assert off["entries"]["open-api-monitor"] is False and off["groups"]["more-group-system"]
    assert off["palette"]["page:open-api-monitor"] == "System · switched off in its setting"
    on = page.evaluate(MORE, {"access": {"owner": True}, "features": FULL, "switched_off": []})
    assert on["entries"]["open-api-monitor"] is True and on["palette"]["page:open-api-monitor"] == "System"


# A Settings body of the real shape: sections appended after the dialog opens, one loaded later in its own wrapper
OPEN = r"""
async (options) => {
  const scrollTo = options?.scrollTo || "";
  const { view, dom: { el } } = window.__ux;
  document.querySelectorAll(".dialog-backdrop").forEach((node) => node.remove());
  const body = view.openSettingsDialog();
  const add = (title, ...blocks) => body.append(el("h3", { text: title }), ...blocks);
  add("General", el("label.checkbox-row", {}, [el("input", { type: "checkbox" }), "Suggest follow-up questions"]),
    el("div", { style: "height:900px" }));
  const later = body.appendChild(el("div.updates-settings"));
  add("Connectors", el("p", { text: "MCP servers" }), el("button.button", { text: "Add a connector" }));
  const connector = (name, on) => el("div.memory-item", {}, [el("div.memory-item-header", {}, [
    el("span.memory-item-name", { text: name }), el("span.memory-type", { text: on ? "on" : "off" }), el("button", { text: "Edit" })])]);
  add("Native connectors", el("p.muted", { text: "CarlEgid's own clients" }),
    el("div", {}, [connector("GitHub", true), connector("Gmail", false), connector("Notion", false)]));
  const source = (name, on) => el("div.memory-item", {}, [el("label.checkbox-row", {}, [
    el("input", { type: "checkbox", checked: on }), el("strong", { text: name })])]);
  add("News sources", el("div", {}, [source("ANSA", true), source("BBC", false)]));
  add("Webhooks", el("p", { text: "Signed outbound webhooks" }), el("button.button", { text: "Add a webhook" }));
  add("Backups", el("button.button", { text: "Create a backup now" }), el("div", { style: "height:600px" }));
  if (scrollTo) [...body.querySelectorAll("h3")].find((h) => h.textContent === scrollTo).scrollIntoView({ block: "start" });
  await new Promise((resolve) => setTimeout(resolve, 30));
  later.append(el("h3", { text: "Updates" }), el("button.button", { text: "Check for updates" }));
  await new Promise((resolve) => setTimeout(resolve, 30));
  return true;
}
"""

STATE = r"""
() => {
  const body = [...document.querySelectorAll(".dialog-body")].pop();
  const shown = (node) => Boolean(node) && getComputedStyle(node).display !== "none" && node.getBoundingClientRect().height > 0;
  const heading = (title) => [...body.querySelectorAll("h3")].find((h) => h.textContent === title);
  return {
    view: document.querySelector(".settings-view-toggle").dataset.view,
    checked: [...document.querySelectorAll(".settings-view-option")].map((b) => `${b.dataset.view}:${b.getAttribute("aria-checked")}`),
    stored: localStorage.getItem("carlegid.settingsView"),
    sections: Object.fromEntries(["General", "Updates", "Connectors", "Native connectors", "News sources", "Webhooks", "Backups"]
      .map((title) => [title, shown(heading(title))])),
    summaries: [...body.querySelectorAll(".settings-fold-summary")].filter(shown).map((s) => s.textContent),
    rows: [...body.querySelectorAll(".memory-item")].filter(shown).length,
    more: [...body.querySelectorAll(".settings-more-card")].filter(shown).map((card) => card.textContent),
  };
}
"""


def _choose(page, view: str):
    page.click(f".settings-view-option[data-view={view}]")
    page.wait_for_timeout(50)


def test_p3_the_toggle_is_remembered_and_simple_sets_the_expert_sections_aside(page):
    page.evaluate("() => localStorage.removeItem('carlegid.settingsView')")
    page.evaluate(OPEN)
    first = page.evaluate(STATE)
    assert first["view"] == "expert" and first["stored"] is None              # nothing stored: Expert, as before
    assert all(first["sections"].values()) and first["more"] == [] and first["summaries"] == []
    _choose(page, "simple")
    simple = page.evaluate(STATE)
    assert simple["stored"] == "simple" and simple["checked"] == ["simple:true", "expert:false"]
    assert simple["sections"] == {"General": True, "Updates": True, "Connectors": False, "Native connectors": True,
                                  "News sources": True, "Webhooks": False, "Backups": True}
    assert simple["more"] == ["2 more sections in ExpertShow every setting"]
    page.evaluate(OPEN)                                                       # opened again: Simple, remembered
    assert page.evaluate(STATE)["view"] == "simple"
    page.focus(".settings-view-option[data-view=simple]")
    page.keyboard.press("ArrowRight")                                         # the radio group by keyboard
    assert page.evaluate(STATE)["stored"] == "expert"
    _choose(page, "simple")
    page.click(".settings-more-card button")                                  # the closing card: Expert, kept
    assert page.evaluate(STATE)["view"] == "expert" and page.evaluate(STATE)["stored"] == "expert"


def test_p4_the_long_lists_fold_into_one_summary_line_in_simple(page):
    page.evaluate("() => localStorage.setItem('carlegid.settingsView', 'simple')")
    page.evaluate(OPEN)
    folded = page.evaluate(STATE)
    assert folded["summaries"] == ["3 connectors, 1 onManage", "2 sources, 1 onManage"] and folded["rows"] == 0
    page.locator(".settings-fold-summary button").first.click()               # Manage: the list, in place
    page.wait_for_timeout(50)
    opened = page.evaluate(STATE)
    assert opened["view"] == "simple" and opened["rows"] == 3 and opened["summaries"] == ["2 sources, 1 onManage"]
    _choose(page, "expert")
    assert page.evaluate(STATE)["summaries"] == [] and page.evaluate(STATE)["rows"] == 5


def test_p3_a_search_or_a_link_outside_simple_shows_expert_for_this_opening(page):
    page.evaluate("() => localStorage.setItem('carlegid.settingsView', 'simple')")
    page.evaluate(OPEN)
    page.fill(".dialog .settings-filter", "follow-up")                         # found in Simple: it stays
    page.wait_for_timeout(300)
    assert page.evaluate(STATE)["view"] == "simple"
    page.fill(".dialog .settings-filter", "webhook")                           # only in an Expert section
    page.wait_for_function("() => document.querySelector('.settings-view-toggle').dataset.view === 'expert'")
    assert page.evaluate(STATE)["stored"] == "simple"                         # the person's choice stays
    page.evaluate(OPEN)
    assert page.evaluate(STATE)["view"] == "simple"
    page.fill(".dialog .settings-filter", "gmail")                             # a row of a folded list
    page.wait_for_function("() => document.querySelector('.settings-view-toggle').dataset.view === 'expert'")
    page.evaluate(OPEN)                                                       # the palette's link (revealInSettings)
    changed = page.evaluate("""() => { const h = [...document.querySelectorAll('.dialog-body h3')].find((n) => n.textContent === 'Webhooks');
      return window.__ux.view.revealInSettings(h); }""")
    assert changed is True and page.evaluate(STATE)["view"] == "expert"
    page.evaluate(OPEN, {"scrollTo": "Connectors"})                           # a caller that scrolled at the opening
    after = page.evaluate(STATE)
    assert after["view"] == "expert" and after["stored"] == "simple"
    page.evaluate(OPEN, {"scrollTo": "Backups"})                              # scrolled to a Simple section: Simple
    assert page.evaluate(STATE)["view"] == "simple"
    assert "revealInSettings(target)" in (INTERFACE / "js" / "components" / "command_palette.js").read_text(encoding="utf-8")


@needs_node
def test_the_first_view_is_simple_only_for_a_fresh_browser_on_a_new_install():
    out = run_node("""
const store = (entries = {}) => { const data = new Map(Object.entries(entries)); return {
  get length() { return data.size; }, key: (i) => [...data.keys()][i] ?? null, getItem: (k) => data.get(k) ?? null,
  setItem: (k, v) => data.set(k, String(v)), removeItem: (k) => data.delete(k) }; };
globalThis.localStorage = store({ "carlegid.preferences": "{}" });
const view = await import("__JS__/state/settings_view.js");
const settle = (config, held, entries) => { const s = store(entries); return [view.settleSettingsView(config, held, s), s.getItem(view.VIEW_KEY)]; };
console.log(JSON.stringify({
  loaded: view.BROWSER_HAD_STATE,
  session: view.heldState(store({ "carlegid.localProof": "x", "carlegid.sessionToken": "y", other: "z" })),
  ui: view.heldState(store({ "carlegid.sidebarRail": "1" })),
  fresh: settle({ settings_view: "simple" }, false),
  held: settle({ settings_view: "simple" }, true),
  used: settle({ settings_view: "expert" }, false),
  older: settle({}, false),
  kept: settle({ settings_view: "expert" }, true, { "carlegid.settingsView": "simple" }),
  noConfig: settle(null, false),
}));
""")
    assert out["loaded"] is True and out["session"] is False and out["ui"] is True
    assert out["fresh"] == ["simple", "simple"] and out["held"] == ["expert", "expert"]
    assert out["used"] == ["expert", "expert"] and out["older"] == ["expert", "expert"]
    assert out["kept"] == ["simple", "simple"] and out["noConfig"] == ["expert", None]


def test_the_engine_says_whether_the_install_is_new_and_which_entries_are_off(isolated_settings):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from engine.api import settings_view
    from engine.main import create_app

    rows = SimpleNamespace(query=lambda sql: [(1,)])
    empty = SimpleNamespace(query=lambda sql: [])
    assert settings_view.settings_view(SimpleNamespace(database=empty)) == "simple"
    assert settings_view.settings_view(SimpleNamespace(database=rows)) == "expert"
    assert settings_view.settings_view(SimpleNamespace()) == "expert"
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        config = client.get("/api/config").json()
        assert config["settings_view"] == "simple" and config["switched_off"] == []
        conversation = client.post("/api/conversations", json={}).json()
        client.app.state.services.conversations.add_message(conversation["id"], "user", "hello")
        assert client.get("/api/config").json()["settings_view"] == "expert"
    isolated_settings.integrations["openai_api"] = {**(isolated_settings.integrations.get("openai_api") or {}), "monitor_size": 0}
    assert settings_view.switched_off(isolated_settings) == ["api-monitor"]
