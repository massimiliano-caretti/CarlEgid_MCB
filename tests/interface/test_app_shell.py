"""
The shell around the chat laid out like the big chat assistants (2026-11-15: app_shell.js, user_menu.js,
home_greeting.js, css/shell.css, tokens.css), in headless Chromium on the real index.html markup and stylesheets
served statically (skipped without a browser). Checked:
  - every function the sidebar and the top bar had keeps its element (nothing lost in the move), the extra sections
    are under "More" in titled groups (General, Media, Training and models, System), each entry in exactly one;
  - the groups fold, one open at a time: the first open on a computer, all folded on a phone (remembered apart), only their icons in the rail (a click
    opens the sidebar on that group), the To do badge on a folded General, a group with no entry of this user hidden;
  - the home: an empty chat (the welcome only) puts the greeting and the box in the middle of the page with the
    starter chips under the box; a chip fills the box; the first turn moves the box to the bottom and hides the chips;
  - the sidebar's toggle makes a rail of icons and back (aria-expanded follows); More opens its list;
  - the top bar: the open chat's title, a click renames it through Sidebar.update, "…" opens the chat's own menu with
    the top bar's rename, Share calls the share dialog;
  - the user menu: Settings / Language / Theme / Sign in for a guest, Profile / Sign out for a user, the theme applied;
  - the message action row: copy, read aloud, thumbs, regenerate under the last answer, copy and edit under a user
    message, hidden until hover on an earlier answer;
  - one warm token set: the artifacts' and the composer's tokens derive from it, no teal accent is left.
"""

from __future__ import annotations

import re
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface"
INDEX = (INTERFACE / "index.html").read_text(encoding="utf-8")
playwright = pytest.importorskip("playwright.sync_api")

# Every element a function of the old sidebar / top bar lives on (main.js and the components look them up by id)
SIDEBAR_IDS = ["sidebar-close", "new-chat", "new-chat-menu", "temporary-chat", "temporary-chat-delete", "open-archive", "nav-projects", "nav-new-project",
               "project-list", "open-artifacts", "artifact-pins", "project-banner", "chat-search", "conversation-list",
               "sidebar-more-toggle", "open-user-actions", "user-actions-badge", "open-documents", "open-memory",
               "show-archived", "open-settings", "account-area", "engine-status"]
TOPBAR_IDS = ["sidebar-open", "chat-title", "model-selector", "agents-badge", "code-project", "desktop-agent", "desktop-mode", "chat-artifacts",
              "web-activity", "mcp-web", "toolbar", "chat-share", "chat-menu"]
MORE_IDS = ["open-user-actions", "open-documents", "open-gallery", "open-memory", "open-skills", "open-training",
            "open-model-arena", "open-metrics", "open-api-monitor", "open-data-builder", "open-media-studio",
            "open-media-audio",
            "open-media-translate", "open-media-video", "open-model-hub", "open-cache-cleanup", "open-live-checks",
            "open-admin", "show-archived",
            "open-palette",
            "open-settings", "open-team-channels"]
MORE_GROUPS = {"general": ["open-user-actions", "open-documents", "open-memory", "open-skills", "open-team-channels",
                           "show-archived"],
               "media": ["open-gallery", "open-media-studio", "open-media-audio", "open-media-translate", "open-media-video"],
               "models": ["open-training", "open-data-builder", "open-model-arena", "open-model-hub"],
               "system": ["open-metrics", "open-api-monitor", "open-cache-cleanup", "open-live-checks", "open-admin", "open-palette",
                          "open-settings"]}


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def _section(start: str, end: str) -> str:
    return INDEX[INDEX.index(start):INDEX.index(end, INDEX.index(start))]


def test_every_sidebar_and_topbar_function_keeps_its_element():
    for element_id in SIDEBAR_IDS + TOPBAR_IDS + ["home-starters", "sidebar-backdrop"]:
        assert INDEX.count(f'id="{element_id}"') == 1, element_id
    sidebar = _section('<aside class="sidebar"', "</aside>")
    assert all(f'id="{element_id}"' in sidebar for element_id in SIDEBAR_IDS)
    topbar = _section('<header class="topbar">', "</header>")
    assert all(f'id="{element_id}"' in topbar for element_id in TOPBAR_IDS)
    more = _section('id="sidebar-more-list"', '<div class="sidebar-footer">')
    assert all(f'id="{element_id}"' in more for element_id in MORE_IDS)
    assert sorted(sum(MORE_GROUPS.values(), [])) == sorted(MORE_IDS)               # every entry in exactly one group
    for group, ids in MORE_GROUPS.items():
        block = _section(f'id="more-group-{group}"', "</div>\n          </div>")
        assert re.findall(r'class="sidebar-link" id="([a-z-]+)"', block) == ids, group
        assert f'aria-controls="more-group-{group}-list"' in block and 'data-i18n-title' in block
    # the composer area holds the box and, under it, the home's chips
    area = _section('<footer class="composer-area">', "</footer>")
    assert area.index('id="composer"') < area.index('id="home-starters"')


def test_one_warm_token_set():
    tokens = (INTERFACE / "css" / "tokens.css").read_text(encoding="utf-8")
    assert "--font-serif" in tokens and "--on-accent" in tokens
    assert "--accent: #10a37f" not in tokens                     # the accent is warm; green stays only as the ring
    assert "--carlegid-ring: #10a37f" in tokens                  # the owner, 2026-11-15: the composer's green ring
    for name in ("artifacts.css", "composer_plus.css"):
        css = (INTERFACE / "css" / name).read_text(encoding="utf-8")
        prefix = "--art-" if name == "artifacts.css" else "--cmp-"
        assert re.search(rf"{prefix}accent: var\(--accent\)", css), name
    assert 'href="css/shell.css"' in INDEX
    assert INDEX.index('href="css/shell.css"') > INDEX.index('href="css/chat.css"')     # its rules come last


SETUP = r"""
async ([body, links]) => {
  for (const src of ["/vendor/marked.min.js", "/vendor/purify.min.js"]) {        // the answers' Markdown
    const script = Object.assign(document.createElement("script"), { src });
    document.head.append(script);
    await new Promise((resolve) => { script.onload = resolve; script.onerror = resolve; });
  }
  for (const href of links) {
    const link = Object.assign(document.createElement("link"), { rel: "stylesheet", href: "/" + href });
    document.head.append(link);
    await new Promise((resolve) => { link.onload = resolve; link.onerror = resolve; });
  }
  document.body.innerHTML = body;
  const { appState } = await import("/js/state/app_state.js");
  const shell = await import("/js/components/app_shell.js");
  const calls = { update: [], share: [], menu: [] };
  const sidebar = {
    handlers: { onShare: (chat) => calls.share.push(chat.id) },
    update: async (id, fields) => { calls.update.push([id, fields]); },
    openItemMenu: (chat, anchor, item, options) => calls.menu.push([chat.id, anchor.id, typeof options.onRename]),
  };
  shell.startAppShell(sidebar);
  window.__s = { appState, shell, calls };
  return true;
}
"""

HOME = r"""
async () => {
  const { renderHomeChips, homeChips, partOfDay } = await import("/js/components/home_greeting.js");
  const out = {};
  const tick = () => new Promise((r) => setTimeout(r, 30));
  const column = document.getElementById("chat-column");
  const starters = document.getElementById("home-starters");
  const picked = [];
  column.innerHTML = '<div class="welcome"><div class="welcome-greeting"><h1>Good evening</h1></div></div>';
  renderHomeChips(starters, homeChips([]), (text) => picked.push(text));
  await tick();
  const box = () => document.getElementById("composer").getBoundingClientRect();
  out.home = document.body.classList.contains("home-view");
  out.chips = [...starters.querySelectorAll(".home-chip")].map((n) => n.textContent);
  out.startersShown = !starters.hidden;
  out.boxTopHome = box().top;
  starters.querySelector(".home-chip").click();
  out.picked = picked;
  out.own = homeChips(["Plan a three day trip to Rome with a budget"]).map((c) => c.label);
  out.parts = [4, 5, 11, 12, 17, 18, 23].map(partOfDay);
  const turn = document.createElement("div");
  turn.className = "turn turn-user";
  turn.style.minHeight = "40px";
  column.append(turn);
  await tick();
  out.homeAfter = document.body.classList.contains("home-view");
  out.startersAfter = !starters.hidden;
  out.boxTopChat = box().top;
  out.height = window.innerHeight;
  return out;
}
"""

SIDEBAR = r"""
async () => {
  const out = {};
  const app = document.getElementById("app");
  const toggle = document.getElementById("sidebar-close");
  const width = () => Math.round(document.getElementById("sidebar").getBoundingClientRect().width);
  const wait = () => new Promise((r) => setTimeout(r, 300));          // the width transition
  out.open = [width(), toggle.getAttribute("aria-expanded")];
  toggle.click();
  await wait();
  out.rail = [app.classList.contains("sidebar-collapsed"), width(), toggle.getAttribute("aria-expanded")];
  out.railLabelShown = getComputedStyle(document.querySelector("#open-archive .row-label")).display !== "none";
  toggle.click();
  await wait();
  out.back = [app.classList.contains("sidebar-collapsed"), width()];
  const more = document.getElementById("sidebar-more-toggle");
  const list = document.getElementById("sidebar-more-list");
  out.moreOpen = [list.hidden, more.getAttribute("aria-expanded"), list.querySelectorAll(".sidebar-link").length];
  const groups = () => [...list.querySelectorAll(".more-group")].map((g) => [g.id.replace("more-group-", ""),
    g.querySelector(".more-group-list").hidden, g.querySelector(".more-group-title").getAttribute("aria-expanded")]);
  out.groupsOpen = groups();
  const todo = document.getElementById("user-actions-badge");
  todo.textContent = "3"; todo.hidden = false;
  const general = document.getElementById("more-group-general-title");
  general.click();
  await new Promise((r) => setTimeout(r, 20));
  const groupBadge = document.getElementById("more-group-badge");
  out.generalFolded = [groups()[0], groupBadge.hidden, groupBadge.textContent, JSON.parse(localStorage.getItem("carlegid.moreGroups"))["more-group-general"]];
  out.groupBadgeLabel = getComputedStyle(document.querySelector("#more-group-general-title .row-label")).display !== "none";
  general.click();
  await new Promise((r) => setTimeout(r, 20));
  out.generalOpen = [groups()[0], groupBadge.hidden];
  // a group with no entry of this user hides its title; it comes back with one
  const models = ["open-training", "open-data-builder", "open-model-arena", "open-model-hub"].map((id) => document.getElementById(id));
  const was = models.map((b) => b.hidden);
  models.forEach((b) => { b.hidden = true; });
  await new Promise((r) => setTimeout(r, 20));
  out.emptyHidden = document.getElementById("more-group-models").hidden;
  models[0].hidden = false;
  await new Promise((r) => setTimeout(r, 20));
  out.backShown = !document.getElementById("more-group-models").hidden;
  models.forEach((b, i) => { b.hidden = was[i]; });
  document.getElementById("more-group-models").hidden = false;
  // the rail: the titles' icons only; a click opens the sidebar on that group
  document.getElementById("more-group-system-title").click();                 // folded first
  toggle.click();
  await wait();
  const display = (sel) => getComputedStyle(document.querySelector(sel)).display;
  out.rail2 = [app.classList.contains("sidebar-collapsed"), display("#more-group-media-title"), display("#more-group-media-list"),
    display("#more-group-media-title .row-label"), groupBadge.hidden];
  document.getElementById("more-group-system-title").click();
  await wait();
  out.railClick = [app.classList.contains("sidebar-collapsed"), groups()[3], groups().filter((g) => !g[1]).length];
  todo.hidden = true;
  more.click();
  out.moreClosed = [list.hidden, more.getAttribute("aria-expanded")];
  const projects = document.getElementById("nav-projects");
  projects.click();
  out.projects = [document.getElementById("project-list").hidden, projects.getAttribute("aria-expanded")];
  return out;
}
"""

TOPBAR = r"""
async () => {
  const { appState, calls } = window.__s;
  const out = {};
  const title = document.getElementById("chat-title");
  out.before = [title.hidden, document.getElementById("chat-share").hidden, document.getElementById("chat-menu").hidden];
  appState.set({ conversations: [{ id: "c1", title: "Budget 2026" }], currentConversationId: "c1",
    currentConversation: { id: "c1", title: "Budget 2026" } });
  out.after = [title.hidden, title.textContent, document.getElementById("chat-share").hidden];
  title.click();
  const input = document.querySelector(".chat-title-input");
  out.input = Boolean(input) && input.value;
  input.value = "Budget 2027";
  input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await new Promise((r) => setTimeout(r, 30));
  out.update = calls.update;
  out.titleBack = Boolean(document.getElementById("chat-title")) && !document.querySelector(".chat-title-input");
  document.getElementById("chat-menu").click();
  document.getElementById("chat-share").click();
  out.menu = calls.menu;
  out.share = calls.share;
  return out;
}
"""

USER_MENU = r"""
async () => {
  const { appState } = window.__s;
  const { userRow } = await import("/js/components/user_menu.js");
  const out = {};
  const area = document.getElementById("account-area");
  const done = [];
  const actions = { onProfile: () => done.push("profile"), onSignIn: () => done.push("signin"), onSignOut: () => done.push("signout") };
  area.replaceChildren(userRow(null, actions));
  const row = document.getElementById("user-menu-button");
  out.guest = [row.querySelector("strong").textContent, row.getAttribute("aria-haspopup")];
  row.click();
  let menu = document.querySelector(".composer-menu.user-menu");
  out.guestItems = [...menu.querySelectorAll("[role='menuitem']")].map((n) => n.textContent);
  out.selects = [...menu.querySelectorAll("select")].map((n) => n.getAttribute("aria-label"));
  out.expanded = row.getAttribute("aria-expanded");
  const theme = [...menu.querySelectorAll("select")].find((n) => n.getAttribute("aria-label") === "Theme");
  theme.value = "dark";
  theme.dispatchEvent(new Event("change"));
  for (let i = 0; i < 40 && document.documentElement.getAttribute("data-theme") !== "dark"; i++) {
    await new Promise((r) => setTimeout(r, 50));            // applied asynchronously: wait for it, up to 2 s
  }
  out.theme = [appState.get("preferences").theme, document.documentElement.getAttribute("data-theme")];
  [...menu.querySelectorAll("[role='menuitem']")].find((n) => n.textContent.startsWith("Sign in")).click();
  area.replaceChildren(userRow({ display_name: "Alex", username: "alex", gender: "masculine" }, actions));
  const user = document.getElementById("user-menu-button");
  out.user = [user.querySelector(".avatar").textContent, user.querySelector("small").textContent];
  user.click();
  menu = document.querySelector(".composer-menu.user-menu");
  out.userItems = [...menu.querySelectorAll("[role='menuitem']")].map((n) => n.textContent);
  [...menu.querySelectorAll("[role='menuitem']")].find((n) => n.textContent === "Sign out").click();
  user.click();
  [...document.querySelectorAll(".composer-menu [role='menuitem']")].find((n) => n.textContent === "Profile").click();
  out.done = done;
  appState.setPreference("theme", "system");
  return out;
}
"""

MESSAGES = r"""
async () => {
  const { ChatView } = await import("/js/components/chat_view.js");
  const noop = () => {};
  const view = new ChatView({ client: { withToken: (u) => u }, avatarUrl: "assets/carlegid.svg", onOpenCanvas: noop,
    onOpenPreview: noop, onImageClick: noop, onRegenerate: noop, onContinue: noop, onRate: noop, onSpeak: noop },
    { onSuggestion: noop, onEditMessage: noop });
  view.renderMessages([
    { id: "u1", seq: 1, role: "user", content: "Hello" },
    { id: "a1", seq: 2, role: "assistant", content: "Hi! How can I help?" },
    { id: "u2", seq: 3, role: "user", content: "A recipe, please" },
    { id: "a2", seq: 4, role: "assistant", content: "```python\nprint(1)\n```" },
  ]);
  const labels = (node) => [...node.querySelectorAll(".message-actions button")].map((b) => b.getAttribute("aria-label"));
  const turns = [...document.querySelectorAll("#chat-column > .turn")];
  const assistant = turns.filter((n) => n.classList.contains("turn-assistant"));
  const user = turns.filter((n) => n.classList.contains("turn-user"));
  return {
    last: labels(assistant[assistant.length - 1]),
    user: labels(user[0]),
    earlierHidden: getComputedStyle(assistant[0].querySelector(".message-actions")).opacity,
    lastShown: getComputedStyle(assistant[assistant.length - 1].querySelector(".message-actions")).opacity,
    codeHeader: Boolean(document.querySelector(".code-block .code-block-header")),
    homeView: document.body.classList.contains("home-view"),
  };
}
"""


def _browser(p):
    """Playwright's own Chromium, else the installed Google Chrome; skipped when neither starts."""
    for options in ({}, {"channel": "chrome"}):
        try:
            return p.chromium.launch(**options)
        except Exception as exc:                              # no browser build installed
            reason = exc
    pytest.skip(f"headless Chromium not available: {reason}")


def _body_and_links():
    body = INDEX[INDEX.index("<body>") + len("<body>"):INDEX.index("<!-- Deferred")]
    links = re.findall(r'<link rel="stylesheet" href="(css/[^"]+)"', INDEX)
    return body, links


@pytest.fixture(scope="module")
def shell():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            # a page of the same origin that does not start the app (main.js would start the whole interface)
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.evaluate("() => { try { localStorage.clear(); } catch (_) {} }")
            page.evaluate(SETUP, list(_body_and_links()))
            results = {name: page.evaluate(script) for name, script in
                       (("home", HOME), ("sidebar", SIDEBAR), ("topbar", TOPBAR), ("user", USER_MENU), ("messages", MESSAGES))}
            browser.close()
    finally:
        server.shutdown()
    return results


PHONE = r"""
async () => {
  const lists = () => [...document.querySelectorAll("#sidebar-more-list .more-group-list")].map((n) => n.hidden);
  const out = { folded: lists() };
  document.getElementById("more-group-general-title").click();
  out.opened = lists();
  out.computer = localStorage.getItem("carlegid.moreGroups");
  out.phone = JSON.parse(localStorage.getItem("carlegid.moreGroupsPhone"));
  return out;
}
"""


@pytest.fixture(scope="module")
def phone_groups():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 420, "height": 800})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            page.evaluate("() => { try { localStorage.clear(); } catch (_) {} }")
            page.evaluate(SETUP, list(_body_and_links()))
            result = page.evaluate(PHONE)
            browser.close()
    finally:
        server.shutdown()
    return result


def test_home_centres_the_box_and_moves_it_down_with_the_first_turn(shell):
    home = shell["home"]
    assert home["home"] and home["startersShown"]
    assert home["chips"] == ["Write", "Learn", "Code", "Analyse", "Create", "Explore"]
    assert home["picked"] == ["Help me write "]
    assert home["own"] == ["Plan a three day…"]
    assert home["parts"] == ["evening", "morning", "morning", "afternoon", "afternoon", "evening", "evening"]
    assert home["boxTopHome"] < home["height"] * 0.65                   # in the middle of the page
    assert not home["homeAfter"] and not home["startersAfter"]
    assert home["boxTopChat"] > home["height"] - 200                    # at the bottom once the chat started


def test_sidebar_rail_and_groups(shell):
    sidebar = shell["sidebar"]
    assert sidebar["open"] == [272, "true"]
    assert sidebar["rail"] == [True, 56, "false"] and not sidebar["railLabelShown"]
    assert sidebar["back"] == [False, 272]
    assert sidebar["moreOpen"] == [False, "true", len(MORE_IDS)]          # open by default: every section in view
    # a computer: the first group open, the others folded (one at a time, the owner's C1 of 27/11)
    assert sidebar["groupsOpen"] == [[group, index > 0, str(index == 0).lower()] for index, group in enumerate(MORE_GROUPS)]
    assert sidebar["generalFolded"] == [["general", True, "false"], False, "3", False]    # the To do badge on its title
    assert sidebar["groupBadgeLabel"]
    assert sidebar["generalOpen"] == [["general", False, "true"], True]
    assert sidebar["emptyHidden"] and sidebar["backShown"]
    assert sidebar["rail2"] == [True, "flex", "none", "none", False]      # icons only; General's badge as a dot
    assert sidebar["railClick"] == [False, ["system", False, "true"], 1]   # the sidebar opened on that group, alone
    assert sidebar["moreClosed"] == [True, "false"]
    assert sidebar["projects"] == [False, "true"]


def test_more_groups_start_folded_on_a_phone(phone_groups):
    assert phone_groups["folded"] == [True, True, True, True]
    assert phone_groups["opened"] == [False, True, True, True]
    assert phone_groups["computer"] is None and phone_groups["phone"]["more-group-general"] is True


def test_topbar_title_rename_menu_and_share(shell):
    topbar = shell["topbar"]
    assert topbar["before"] == [True, True, True]                        # a new chat: no title, Share or menu
    assert topbar["after"] == [False, "Budget 2026", False]
    assert topbar["input"] == "Budget 2026"
    assert topbar["update"] == [["c1", {"title": "Budget 2027"}]] and topbar["titleBack"]
    assert topbar["menu"] == [["c1", "chat-menu", "function"]]
    assert topbar["share"] == ["c1"]


def test_user_menu(shell):
    user = shell["user"]
    assert user["guest"] == ["Guest", "menu"] and user["expanded"] == "true"
    assert user["guestItems"] == ["Settings", "Keyboard shortcuts", "Appearance", "Sign in or create an account"]
    assert user["selects"] == ["Language", "Theme"]
    assert user["theme"] == ["dark", "dark"]
    assert user["user"] == ["A", "@alex"]
    assert user["userItems"] == ["Settings", "Keyboard shortcuts", "Appearance", "Profile", "Sign out"]
    assert user["done"] == ["signin", "signout", "profile"]


def test_message_action_row(shell):
    messages = shell["messages"]
    assert messages["last"][:2] == ["Copy the answer", "Read aloud (click again to stop)"]
    assert "Regenerate the answer" in messages["last"]
    assert messages["user"] == ["Copy", "Edit and resend"]
    assert messages["earlierHidden"] == "0" and messages["lastShown"] == "1"
    assert messages["codeHeader"] and not messages["homeView"]
