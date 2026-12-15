"""
The accessibility fixes of the interface audit of 27 November (step 2; the audit file is closed, its last item is
UI-26 in TODO_LIST.md), the chat bar left as it is:
  - the sidebar's hand-built menus move with the arrows, Home and End and close on Tab (js/utils/menu_keys.js);
  - the start language follows the browser's languages before the keyboard layout (browserLanguage);
  - the JavaScript motion asks js/utils/motion.js (smooth scroll, the memory map's animated layout);
  - the sidebar marks the open chat as current, names each chat's menu button and says its dots in words;
  - a skip link reaches the message box; the lightbox and the gallery viewer move and give back the focus, no
    autoplay; WEB has no inverted aria-pressed; blocked WEB / Agents-W off are struck through; the top bar's chips
    are 24 px high and it wraps on a narrow phone; a visible focus for bare fields and in forced colours; the
    unnamed fields of the pages have a name; the To do badge is black on amber;
  - a click outside a dialog closes it only while nothing was typed in it;
  - an error about one field is shown at the field (js/utils/field_error.js); no window.confirm outside the chat bar.
"""

from __future__ import annotations

import threading
from functools import partial
from http.server import ThreadingHTTPServer

from tests.interface.test_composer_plus import INTERFACE, _browser, _Quiet

import pytest

playwright = pytest.importorskip("playwright.sync_api")
JS = INTERFACE / "js"
CSS = INTERFACE / "css"

SCRIPT = r"""
async () => {
  const { menuKeys } = await import("/js/utils/menu_keys.js");
  const { browserLanguage } = await import("/js/i18n/index.js");
  const { motionReduced, scrollBehavior } = await import("/js/utils/motion.js");
  document.body.innerHTML = '<button id="anchor">menu</button><div id="menu" role="menu"></div>';
  const menu = document.getElementById("menu");
  for (const name of ["One", "Two", "Three"]) {
    const b = document.createElement("button"); b.setAttribute("role", "menuitem"); b.textContent = name; menu.append(b);
  }
  let closed = 0;
  const anchor = document.getElementById("anchor");
  menuKeys(menu, { anchor, close: () => { closed += 1; } });
  const press = (key) => document.activeElement.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
  const out = { moves: [] };
  menu.firstElementChild.focus();
  for (const key of ["ArrowDown", "ArrowDown", "ArrowDown", "ArrowUp", "End", "Home"]) { press(key); out.moves.push(document.activeElement.textContent); }
  press("Tab");
  out.tab = [closed, document.activeElement === anchor];
  out.lang = [browserLanguage(["it-IT", "en-US"]), browserLanguage(["xx-YY", "de-CH"]), browserLanguage(["xx"]), browserLanguage([])];
  out.motion = [motionReduced(), scrollBehavior()];
  document.documentElement.setAttribute("data-motion", "reduce");
  out.reduced = [motionReduced(), scrollBehavior()];
  return out;
}
"""


def test_menu_keys_language_and_motion():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(SCRIPT)
            browser.close()
    finally:
        server.shutdown()
    assert out["moves"] == ["Two", "Three", "One", "Three", "Three", "One"]    # wraps; End / Home
    assert out["tab"] == [1, True]                                              # Tab closes, the focus on the button
    assert out["lang"] == ["it", "de", None, None]
    assert out["motion"] == [False, "smooth"] and out["reduced"] == [True, "auto"]


def test_sidebar_skip_link_viewers_and_web():
    sidebar = (JS / "components" / "sidebar.js").read_text(encoding="utf-8")
    assert '"aria-current": active ? "page" : null' in sidebar
    assert 't("Options of the chat {title}", { title })' in sidebar
    assert 'el("span.visually-hidden", { text: `${text}: ` })' in sidebar
    assert sidebar.count("menuKeys(menu, { anchor, close:") == 2
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    assert '<a class="skip-link" id="skip-to-message" href="#composer" data-i18n>Skip to the message box</a>' in index
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert 'getElementById("skip-to-message")?.addEventListener("click"' in main
    lightbox = (JS / "components" / "lightbox.js").read_text(encoding="utf-8")
    assert 'import { openLightbox } from "./components/lightbox.js";' in main
    assert '"aria-modal": "true", "aria-label": t("Enlarged image")' in lightbox and "closeButton.focus();" in lightbox
    assert "if (opener?.isConnected) opener.focus();" in lightbox
    assert "browserLanguage() || (await detectKeyboardLanguage())" in (JS / "i18n" / "index.js").read_text(encoding="utf-8")
    gallery = (JS / "components" / "gallery_page.js").read_text(encoding="utf-8")
    assert "autoplay: true" not in gallery.split("function mediaViewer")[1].split("function step")[0]
    assert 'node.querySelector(".gallery-viewer-close")?.focus();' in gallery
    web = (JS / "components" / "web_activity.js").read_text(encoding="utf-8")
    assert 'this.element.setAttribute("aria-pressed"' not in web and 'this.element.removeAttribute("aria-pressed")' in web
    assert 'this.mcp.setAttribute("aria-pressed", String(mcp.enabled))' in web      # Agents-W: pressed = on, kept


def test_css_and_field_names():
    shell = (CSS / "shell.css").read_text(encoding="utf-8")
    assert ".topbar { flex-wrap: wrap; row-gap: 4px; }" in shell
    assert ".topbar .web-activity, .topbar .toggle-chip, .topbar #code-project { min-height: 24px; }" in shell
    assert ".topbar .web-activity.blocked, .topbar .mcp-web:not(.enabled) { text-decoration: line-through; }" in shell
    layout = (CSS / "layout.css").read_text(encoding="utf-8")
    assert ":focus-visible { outline: 2px solid transparent;" in layout
    assert "@media (forced-colors: active)" in layout and ".skip-link:focus { top: 12px; }" in layout
    assert ".composer *" in layout                                    # the chat bar keeps its own focus look
    assert ".sidebar-badge.high { background: var(--warning); color: #000; }" in (CSS / "user_actions.css").read_text(encoding="utf-8")
    named = {
        "documents_panel.js": ['"aria-label": t("Folder path")', '"aria-label": t("Search in the documents")',
                               '"aria-label": t("Name of the new collection")'],
        "documents_inspector.js": ['"aria-label": t("Query to test")'],
        "user_actions_panel.js": ['"aria-label": t("Something you have to do")', '"aria-label": t("Command (optional)")'],
        "training_form.js": ['{ "aria-label": t("Saved configurations") }', '"aria-label": t("Name of the configuration")'],
        "data_builder_page.js": ['{ "aria-label": t("Open a recipe") }', '"aria-label": t("The recipe as YAML")'],
        "data_builder_editor.js": ['{ "aria-label": t("Kind of the new column") }'],
    }
    for name, needles in named.items():
        text = (JS / "components" / name).read_text(encoding="utf-8")
        for needle in needles:
            assert needle in text, (name, needle)


DIALOG = r"""
async () => {
  document.body.innerHTML = '<div id="dialog-layer"></div>';
  const { openDialog } = await import("/js/components/dialog.js");
  const down = (node) => node.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
  const out = {};
  let first = openDialog({ title: "Plain" });
  down(first.dialog.parentElement);
  out.plain = document.querySelectorAll(".dialog-backdrop").length;            // nothing typed: closed
  const typed = openDialog({ title: "Form" });
  const input = document.createElement("input"); typed.body.append(input);
  input.value = "half a sentence"; input.dispatchEvent(new Event("input", { bubbles: true }));
  down(typed.dialog.parentElement);
  out.typed = [document.querySelectorAll(".dialog-backdrop").length, typed.dialog.classList.contains("dialog-nudge")];
  typed.close();
  out.closed = document.querySelectorAll(".dialog-backdrop").length;
  return out;
}
"""


def test_a_click_outside_keeps_a_typed_dialog():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(DIALOG)
            browser.close()
    finally:
        server.shutdown()
    assert out == {"plain": 0, "typed": [1, True], "closed": 0}


FIELD = r"""
async () => {
  document.body.innerHTML = '<label>Client id <input id="cid"></label>';
  const { fieldError } = await import("/js/utils/field_error.js");
  const input = document.getElementById("cid");
  fieldError(input, "Type the client id first");
  const note = document.getElementById(input.getAttribute("aria-describedby"));
  const out = { shown: [input.getAttribute("aria-invalid"), note.textContent, note.getAttribute("role"), note.hidden,
                        document.activeElement === input] };
  fieldError(input, "Again");
  out.once = [document.querySelectorAll(".field-error").length, input.getAttribute("aria-describedby").split(" ").length];
  input.value = "x"; input.dispatchEvent(new Event("input"));
  out.cleared = [input.getAttribute("aria-invalid"), note.hidden];
  return out;
}
"""


def test_a_field_error_is_shown_at_the_field():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(FIELD)
            browser.close()
    finally:
        server.shutdown()
    assert out["shown"] == ["true", "Type the client id first", "alert", False, True]
    assert out["once"] == [1, 1]                                  # one note per field, tied once
    assert out["cleared"] == [None, True]
    for name in ("connectors_dialog.js", "mail_signin.js", "plan_card.js", "permission_rules.js", "project_memory.js",
                 "mcp_web_dialog.js", "skill_editor_test.js", "video_actions.js", "model_arena_page.js"):
        assert "fieldError(" in (JS / "components" / name).read_text(encoding="utf-8"), name


def test_no_browser_dialog_outside_the_chat_bar():
    """window.confirm / prompt / alert only in the chat bar, which stays as it is (owner, 27/11); elsewhere the app's own
    dialogs (askConfirm, askText: a secret asked with askText is a password field, never shown in clear)."""
    chat_bar = {"model_selector.js", "remote_control.js"}
    for path in JS.rglob("*.js"):
        if path.name not in chat_bar and "vendor" not in path.parts:
            text = path.read_text(encoding="utf-8")
            for call in ("window.confirm(", "window.prompt(", "window.alert("):
                assert call not in text, f"{path.name}: {call}"
    dialog = (JS / "components" / "dialog.js").read_text(encoding="utf-8")
    assert "export function askConfirm(message" in dialog and "export function askText(title" in dialog
    assert "{ secret: true }" in (JS / "components" / "mcp_web_dialog.js").read_text(encoding="utf-8")


def test_the_owners_step3_choices():
    """B1 the Modes panel's switches say what they do and Computer joins "How it works"; D1 the Documents' technical
    details folded; E2 the shortcuts in the user menu and on "?" (A0: the top bar's names stay; C1 in test_app_shell)."""
    toolbar = (JS / "components" / "toolbar.js").read_text(encoding="utf-8")
    assert 'panelLabel: mark("Use the computer (files, terminal, desktop)")' in toolbar
    assert 'panelLabel: mark("Read the answers aloud")' in toolbar and 'label: t("Animated avatar")' in toolbar
    assert 'group(["hintsMode", "documentsOnly", "computerAccess"])' in toolbar and '{ title: t("Computer")' not in toolbar
    documents = (JS / "components" / "documents_panel.js").read_text(encoding="utf-8")
    assert 'el("details.documents-technical"' in documents and "body.append(technical, list," in documents
    menu = (JS / "components" / "user_menu.js").read_text(encoding="utf-8")
    assert 'label: t("Keyboard shortcuts"), svg: LUCIDE.keyboard' in menu
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "if (!inDialog && isHelpKey(event)) { event.preventDefault(); openShortcutsHelp(); return; }" in main


HELP_KEY = r"""
async () => {
  const { isHelpKey } = await import("/js/components/shortcuts_help.js");
  document.body.innerHTML = '<input id="f"><div role="dialog"><button id="d">x</button></div><button id="b">y</button>';
  const at = (id, init = {}) => { const e = new KeyboardEvent("keydown", { key: "?", bubbles: true, ...init });
    let seen = null; document.addEventListener("keydown", (ev) => { seen = isHelpKey(ev); }, { once: true });
    (id ? document.getElementById(id) : document.body).dispatchEvent(e); return seen; };
  return [at(null), at("b"), at("f"), at("d"), at("b", { ctrlKey: true })];
}
"""


def test_the_help_key_never_steals_typing():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            out = page.evaluate(HELP_KEY)
            browser.close()
    finally:
        server.shutdown()
    assert out == [True, True, False, False, False]          # the page and a button yes; a field, a dialog, Ctrl+? no


def test_the_persons_code_is_gone():
    """Step 4 (UI audit 27/11), switched off on 27/11 by state/entity_only.js and deleted on 2026-12-15 (UI-26, the
    owner: "yes, delete it"): no persona to choose, edit or send, no question of how CarlEgid speaks of itself (nor its
    /api/assistant/gender routes), no "First.Last:" line, no she/her/his in the interface outside the chat bar. The
    account's own gender (the real user's) is not a persona and stays; CarlEgid's voice keeps "Try the voice" and the
    pronunciation dictionary (components/voice_settings.js)."""
    import re
    for gone in ("state/entity_only.js", "components/gender_choice.js", "components/persona_settings.js",
                 "utils/speaker_label.js"):
        assert not (JS / gone).exists(), gone
    sources = {path: path.read_text(encoding="utf-8") for path in JS.rglob("*.js")}
    for path, text in sources.items():
        for word in ("ENTITY_ONLY", 'setPreference("persona"', "preferences.persona", "/api/assistant/gender",
                     "savePersona", "deletePersona", "personaVoices", "CarlEgidSpeakerLabel"):
            assert word not in text, (path.name, word)
    controller = (JS / "chat_controller.js").read_text(encoding="utf-8")
    assert "persona:" not in controller
    settings = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert 'import("./voice_settings.js")' in settings and "renderPersonaSettings" not in settings
    companion = (JS / "components" / "companion_panel.js").read_text(encoding="utf-8")
    assert "export function companionChip()" in companion and "persona-select" not in companion
    chat_bar = ("model_selector", "remote_control", "composer")
    gendered = re.compile(r'(?:\bt|\bmark)\("[^"]*\b(?:[Hh]ers?|[Ss]he|[Hh]erself|[Hh]is|[Hh]im|[Hh]imself)\b[^"]*"')
    for path, text in sources.items():
        if not any(word in path.name for word in chat_bar):
            assert not gendered.search(text), path.name
