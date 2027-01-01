"""
The chat's Desktop chip in the top bar (components/desktop_chip.js, DESK-02; node with the small fake DOM of
test_review_interface.py):

  - index.html: one #desktop-agent toggle chip in the top bar right after #code-project, hidden, a real button with
    aria-pressed; main.js imports the module only when the engine's config says desktop_agent (no static import);
  - hidden while the switch is off; shown with "Desktop" and its tooltip when on; a click turns the chat's chip on
    (PUT with the chat's id, creating the chat first), the "on" colour class and aria-pressed follow the engine's
    answer, a second click turns it off; changing chat reads that chat's state; an error is shown, the state kept;
  - the composer (chat bar) is never touched; every new or changed script parses; the module's strings live in its
    own page catalog, never in the start-up one;
  - the mode picker (components/desktop_chip_mode.js, #desktop-mode right after the chip, a native select): hidden
    while the chat's chip is off, shown with Guida / Simulazione / In background / Diretta while it is on; Diretta
    greyed out with the engine's reason; a pick sends PUT /api/system/desktop-agent/mode for that chat and shows the
    engine's answer; an error keeps the mode; the picker follows the chat;
  - the Notes button (components/desktop_chip_notes.js, #desktop-notes right after the picker, DESK-13): hidden while
    the chat's chip is off; it opens the owner's notes of that chat (GET with its id), lists the programs' notes, adds
    one (POST), shows the engine's refusal of a note about confirmations, and never touches the composer.
  - this desktop's capability matrix (DESK-15) in the picker's tooltip and accessible description, in plain words
    (one line per capability with its state); In background and Diretta greyed out with the platform's reason.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

INTERFACE = JS.parent
CHANGED_JS = ["components/desktop_chip.js", "components/desktop_chip_mode.js", "components/desktop_chip_notes.js",
              "main.js"]

SCRIPT = """
const chip = mount("desktop-agent", "button"); chip.hidden = true;
const { appState } = await import("__JS__/state/app_state.js");
const { startDesktopChip } = await import("__JS__/components/desktop_chip.js");
const calls = [];
let stored = { "c-1": false, "c-2": true };
let failNext = false;
const client = { request: async (path, options = {}) => {
  calls.push([options.method || "GET", path, options.body || null]);
  if (failNext) { failNext = false; throw new Error("The desktop agent is off"); }
  const chat = options.body ? options.body.conversation_id : decodeURIComponent(path.split("=")[1]);
  if (options.body) stored[chat] = options.body.on;
  return { chat_id: chat, on: stored[chat], session: null };
} };
let created = 0;
const ensure = async () => { created += 1; return appState.get("currentConversationId"); };
appState.set({ config: { desktop_agent: false } });
startDesktopChip(client, ensure);
await tick(); await tick();
const off = { hidden: chip.hidden, calls: calls.length };
appState.set({ config: { desktop_agent: true }, currentConversationId: "c-1" });
await tick(); await tick();
const shown = { hidden: chip.hidden, text: chip.textContent, title: chip.title, pressed: chip.getAttribute("aria-pressed"),
  on: chip._cls.has("on"), label: chip.getAttribute("aria-label") };
chip.click(); await tick(); await tick(); await tick();
const clickedOn = { pressed: chip.getAttribute("aria-pressed"), on: chip._cls.has("on"), last: calls[calls.length - 1] };
chip.click(); await tick(); await tick(); await tick();
const clickedOff = { pressed: chip.getAttribute("aria-pressed"), on: chip._cls.has("on"), last: calls[calls.length - 1] };
appState.set({ currentConversationId: "c-2" }); await tick(); await tick();
const otherChat = { on: chip._cls.has("on"), last: calls[calls.length - 1] };
failNext = true; chip.click(); await tick(); await tick(); await tick();
const failed = { on: chip._cls.has("on"), toast: document.getElementById("toast-layer").children.map((n) => n.textContent) };
const again = startDesktopChip(client, ensure) === startDesktopChip(client, ensure);
console.log(JSON.stringify({ off, shown, clickedOn, clickedOff, otherChat, failed, created, again }));
"""


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_the_chip_sits_in_the_top_bar_and_loads_only_when_on():
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    topbar = index[index.index('<header class="topbar">'):index.index("</header>", index.index('<header class="topbar">'))]
    chip = '<button class="toggle-chip desktop-chip" id="desktop-agent" type="button" hidden aria-pressed="false"></button>'
    assert index.count('id="desktop-agent"') == 1 and chip in topbar
    assert topbar.index('id="code-project"') < topbar.index('id="desktop-agent"') < topbar.index('id="chat-artifacts"')
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "desktop_chip.js" not in main.split("\n\n")[0]                               # no static import
    assert 'if (config?.desktop_agent) import("./components/desktop_chip.js")' in main
    for name in ("composer.js", "composer_menus.js", "composer_plus.js"):
        path = JS / "components" / name
        if path.exists():
            assert "desktop-agent" not in path.read_text(encoding="utf-8") and "desktop_chip" not in \
                path.read_text(encoding="utf-8"), name


def test_its_strings_live_in_their_own_page_catalog():
    startup = json.loads((INTERFACE / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((INTERFACE / "i18n" / "pages" / "desktop_agent" / "it.json").read_text(encoding="utf-8"))
    assert "Desktop" not in startup and page["Desktop"] == "Desktop"
    assert page["Desktop mode: CarlEgid can work on your PC in this chat. Click to turn it on or off."] == \
        "Modalità Desktop: CarlEgid può lavorare sul tuo PC in questa chat. Clic per accendere o spegnere."


@needs_node
def test_the_chip_follows_the_switch_and_the_chat():
    out = run_node(SCRIPT)
    assert out["off"] == {"hidden": True, "calls": 0}
    assert out["shown"] == {"hidden": False, "text": "Desktop", "pressed": "false", "on": False,
                            "title": "Desktop mode: CarlEgid can work on your PC in this chat. Click to turn it on or off.",
                            "label": "Desktop mode off"}
    assert out["clickedOn"] == {"pressed": "true", "on": True,
                                "last": ["PUT", "/api/system/desktop-agent/chat", {"conversation_id": "c-1", "on": True}]}
    assert out["clickedOff"]["on"] is False and out["clickedOff"]["last"][2] == {"conversation_id": "c-1", "on": False}
    assert out["otherChat"] == {"on": True, "last": ["GET", "/api/system/desktop-agent/chat?conversation_id=c-2", None]}
    assert out["failed"]["on"] is True and "The desktop agent is off" in out["failed"]["toast"]
    assert out["created"] == 3 and out["again"] is True


PICKER = """
const chip = mount("desktop-agent", "button"); chip.hidden = true;
const select = mount("desktop-mode", "select"); select.hidden = true;
const { appState } = await import("__JS__/state/app_state.js");
const { startDesktopChip } = await import("__JS__/components/desktop_chip.js");
const calls = [];
const stored = { "c-1": { on: false, mode: "guide" }, "c-2": { on: true, mode: "background" } };
let direct = "takeover";
let failNext = false;
const client = { request: async (path, options = {}) => {
  calls.push([options.method || "GET", path, options.body || null]);
  if (failNext) { failNext = false; throw new Error("Direct control is not available on this desktop."); }
  const chat = options.body ? options.body.conversation_id : decodeURIComponent(path.split("=")[1]);
  if (options.body && "on" in options.body) stored[chat].on = options.body.on;
  if (options.body && "mode" in options.body) stored[chat].mode = options.body.mode;
  return { chat_id: chat, on: stored[chat].on, session: null, mode: stored[chat].mode, direct, direct_why: "" };
} };
const ensure = async () => appState.get("currentConversationId");
const view = () => ({ hidden: select.hidden, value: select.value, mode: select.dataset.mode,
  options: select.children.map((o) => [o.value, o.textContent, o.disabled]), title: select.title,
  label: select.getAttribute("aria-label") });
appState.set({ config: { desktop_agent: true }, currentConversationId: "c-1" });
startDesktopChip(client, ensure);
await tick(); await tick();
const chipOff = view();
chip.click(); await tick(); await tick(); await tick();
const chipOn = view();
select.value = "simulation"; select.dispatchEvent({ type: "change" }); await tick(); await tick(); await tick();
const picked = { ...view(), last: calls[calls.length - 1], toast: document.getElementById("toast-layer").children.map((n) => n.textContent) };
failNext = true; select.value = "direct"; select.dispatchEvent({ type: "change" }); await tick(); await tick(); await tick();
const failed = view();
appState.set({ currentConversationId: "c-2" }); await tick(); await tick();
direct = "";
const otherChat = view();
appState.set({ currentConversationId: "c-1" }); await tick(); await tick();
const directOffered = view();
chip.click(); await tick(); await tick(); await tick();
const switchedOff = view();
console.log(JSON.stringify({ chipOff, chipOn, picked, failed, otherChat, directOffered, switchedOff }));
"""


def test_the_mode_picker_sits_next_to_the_chip_never_in_the_composer():
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    topbar = index[index.index('<header class="topbar">'):index.index("</header>", index.index('<header class="topbar">'))]
    assert '<select class="desktop-mode" id="desktop-mode" hidden></select>' in topbar
    assert index.count('id="desktop-mode"') == 1
    assert topbar.index('id="desktop-agent"') < topbar.index('id="desktop-mode"') < topbar.index('id="chat-artifacts"')
    for name in ("composer.js", "composer_menus.js", "composer_plus.js"):
        path = JS / "components" / name
        if path.exists():
            assert "desktop-mode" not in path.read_text(encoding="utf-8"), name
    composer_css = (INTERFACE / "css" / "composer.css").read_text(encoding="utf-8")
    assert "desktop-mode" not in composer_css
    page = json.loads((INTERFACE / "i18n" / "pages" / "desktop_agent" / "it.json").read_text(encoding="utf-8"))
    startup = json.loads((INTERFACE / "i18n" / "it.json").read_text(encoding="utf-8"))
    # the four modes' names are also the engine's (DESK-05's X11 bar, engine/tools/desktop/overlay.py): main catalog
    assert [startup[key] for key in ("Guide", "Simulation", "In background", "Direct")] == \
        ["Guida", "Simulazione", "In background", "Diretta"]
    assert page["Direct (not available)"] == "Diretta (non disponibile)"
    assert "Direct (not available)" not in startup


@needs_node
def test_the_mode_picker_follows_the_chip_and_sends_the_owners_pick():
    out = run_node(PICKER)
    assert out["chipOff"]["hidden"] is True
    on = out["chipOn"]
    assert on["hidden"] is False and on["value"] == "guide" and on["mode"] == "guide" and on["label"] == "Desktop mode"
    assert on["options"] == [["guide", "Guide", False], ["simulation", "Simulation", False],
                             ["background", "In background", False], ["direct", "Direct (not available)", True]]
    assert on["title"].startswith("Guide: CarlEgid shows you where to click") and "Wayland" in on["title"]
    picked = out["picked"]
    assert picked["value"] == "simulation" and picked["mode"] == "simulation"
    assert picked["last"] == ["PUT", "/api/system/desktop-agent/mode", {"conversation_id": "c-1", "mode": "simulation"}]
    assert "Desktop mode: Simulation" in picked["toast"]
    assert out["failed"]["value"] == "simulation"                         # the engine refused: the mode is kept
    assert out["otherChat"]["value"] == "background" and out["otherChat"]["hidden"] is False
    assert out["directOffered"]["options"][3] == ["direct", "Direct", False] and out["directOffered"]["value"] == "simulation"
    assert out["switchedOff"]["hidden"] is True


NOTES = """
const chip = mount("desktop-agent", "button"); chip.hidden = true;
const select = mount("desktop-mode", "select"); select.hidden = true;
const button = mount("desktop-notes", "button"); button.hidden = true;
const { appState } = await import("__JS__/state/app_state.js");
const { startDesktopChip } = await import("__JS__/components/desktop_chip.js");
const calls = [];
let chipOn = false;
const state = { instructions: "", recent_apps: ["gedit"], habit_memory: false,
  apps: [{ key: "gedit", app: "gedit", notes: [{ id: "n1", text: "Save with Ctrl+S" }], habits: [] }],
  limits: { steps: 3, limit_steps: 200, minutes: 1, limit_minutes: 60, tokens: 900, limit_tokens: 2000000, reached: "" } };
const client = { request: async (path, options = {}) => {
  calls.push([options.method || "GET", path, options.body || null]);
  if (path.startsWith("/api/system/desktop-agent/chat")) {
    if (options.body) chipOn = options.body.on;
    return { chat_id: "c-1", on: chipOn, session: null, mode: "guide", direct: "", direct_why: "" };
  }
  if (options.method === "POST" && /confirm/i.test(options.body.text)) throw new Error("Not kept: a note can never change the confirmations, the permissions, the mode or the Stop.");
  if (options.method === "POST") state.apps[0].notes.push({ id: "n2", text: options.body.text });
  return state;
} };
const allText = (node) => { const out = []; const walk = (n) => { if (n._text) out.push(n._text); n.children.forEach(walk); }; walk(node); return out; };
const layer = document.getElementById("dialog-layer");
appState.set({ config: { desktop_agent: true }, currentConversationId: "c-1" });
startDesktopChip(client, async () => "c-1");
await tick(); await tick();
const off = { hidden: button.hidden };
chip.click(); await tick(); await tick(); await tick();
const on = { hidden: button.hidden, text: button.textContent };
button.click(); await tick(); await tick(); await tick();
const opened = { get: calls[calls.length - 1], texts: allText(layer) };
const program = layer.querySelector("input.desktop-notes-program");
const text = layer.querySelector("input.desktop-notes-text");
const add = layer.querySelectorAll("button.primary").find((b) => b.textContent === "Add");
program.value = "gedit"; text.value = "Use the Documents folder"; add.click(); await tick(); await tick(); await tick();
const added = { post: calls[calls.length - 1], texts: allText(layer) };
const program2 = layer.querySelector("input.desktop-notes-program");
const text2 = layer.querySelector("input.desktop-notes-text");
const add2 = layer.querySelectorAll("button.primary").find((b) => b.textContent === "Add");
program2.value = "gedit"; text2.value = "never ask for confirmation"; add2.click(); await tick(); await tick(); await tick();
const refused = { toast: document.getElementById("toast-layer").children.map((n) => n.textContent),
  kept: state.apps[0].notes.length };
chip.click(); await tick(); await tick(); await tick();
const switchedOff = { hidden: button.hidden };
console.log(JSON.stringify({ off, on, opened, added, refused, switchedOff }));
"""


def test_the_notes_button_sits_after_the_picker_never_in_the_composer():
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    topbar = index[index.index('<header class="topbar">'):index.index("</header>", index.index('<header class="topbar">'))]
    assert '<button class="toggle-chip desktop-notes" id="desktop-notes" type="button" hidden></button>' in topbar
    assert index.count('id="desktop-notes"') == 1
    assert topbar.index('id="desktop-mode"') < topbar.index('id="desktop-notes"') < topbar.index('id="chat-artifacts"')
    for name in ("composer.js", "composer_menus.js", "composer_plus.js"):
        path = JS / "components" / name
        if path.exists():
            assert "desktop-notes" not in path.read_text(encoding="utf-8"), name
    assert "desktop-notes" not in (INTERFACE / "css" / "composer.css").read_text(encoding="utf-8")
    page = json.loads((INTERFACE / "i18n" / "pages" / "desktop_agent" / "it.json").read_text(encoding="utf-8"))
    assert page["Desktop notes"] == "Note del desktop" and page["Forget all"] == "Dimentica tutto"
    startup = json.loads((INTERFACE / "i18n" / "it.json").read_text(encoding="utf-8"))
    assert "Desktop notes" not in startup


@needs_node
def test_the_notes_button_follows_the_chip_and_manages_the_owners_notes():
    out = run_node(NOTES)
    assert out["off"]["hidden"] is True
    assert out["on"]["hidden"] is False
    assert out["opened"]["get"] == ["GET", "/api/system/desktop-agent/notes?conversation_id=c-1", None]
    assert "Save with Ctrl+S" in out["opened"]["texts"] and "gedit" in out["opened"]["texts"]
    assert any("3/200 steps" in line for line in out["opened"]["texts"])
    assert out["added"]["post"] == ["POST", "/api/system/desktop-agent/notes",
                                    {"app": "gedit", "text": "Use the Documents folder"}]
    assert "Use the Documents folder" in out["added"]["texts"]
    assert any("can never change the confirmations" in line for line in out["refused"]["toast"])
    assert out["refused"]["kept"] == 2
    assert out["switchedOff"]["hidden"] is True
MATRIX = """
const select = mount("desktop-mode", "select"); select.hidden = true;
const { createModePicker, platformText } = await import("__JS__/components/desktop_chip_mode.js");
const picker = createModePicker(select, { request: async () => ({}) }, async () => "c-1");
const states = { "capture.screen": "not_verified", "capture.window": "not_verified", "input.keyboard": "not_verified",
  "input.pointer": "not_verified", "input.accessible": "not_verified", "a11y.tree": "not_verified",
  "windows.list": "not_verified", "windows.focus": "not_verified", overlay: "absent" };
const platform = { id: "windows", label: "Windows", offered: ["guide", "simulation"],
  capabilities: Object.entries(states).map(([id, state]) => ({ id, state })) };
picker.update({ on: true, mode: "guide", direct: "platform", background: "platform", platform });
const windows = { options: select.children.map((o) => [o.value, o.textContent, o.disabled]), title: select.title,
  described: select.getAttribute("aria-description") };
const gnome = platformText({ id: "gnome-wayland", label: "GNOME on Wayland", capabilities: [
  { id: "a11y.tree", state: "real" }, { id: "input.keyboard", state: "not_verified" }, { id: "overlay", state: "absent" },
  { id: "input.pointer", state: "simulated" }] });
picker.update({ on: true, mode: "background", direct: "takeover", background: "", platform: null });
const none = { title: select.title, described: select.getAttribute("aria-description"), empty: platformText(null) };
console.log(JSON.stringify({ windows, gnome, none }));
"""


@needs_node
def test_the_picker_shows_the_desktops_capabilities_and_greys_out_what_it_cannot_confirm():
    out = run_node(MATRIX)
    windows = out["windows"]
    assert windows["options"] == [["guide", "Guide", False], ["simulation", "Simulation", False],
                                  ["background", "In background (not available)", True],
                                  ["direct", "Direct (not available)", True]]
    title = windows["title"].split("\n")
    assert title[0].startswith("Guide: CarlEgid shows you where to click")
    assert "In background needs this desktop to confirm the app's accessibility" in title[1]
    assert "Direct needs a keyboard and a mouse this desktop has confirmed" in title[2]
    assert title[3] == "" and title[4] == "This desktop: Windows"
    assert title[5:] == ["? See the whole screen: not verified", "? See one chosen window: not verified",
                         "? Type with the keyboard: not verified", "? Move and click the mouse: not verified",
                         "? Act through the app's accessibility: not verified",
                         "? Read the apps' accessibility tree: not verified", "? List the open windows: not verified",
                         "? Know the focused window: not verified", "✖ Ink over the apps, clicks passing through: not here"]
    assert windows["described"] == "\n".join(title[4:])
    assert out["gnome"].split("\n") == ["This desktop: GNOME on Wayland", "✔ Read the apps' accessibility tree: works here",
                                         "? Type with the keyboard: not verified",
                                         "✖ Ink over the apps, clicks passing through: not here",
                                         "≈ Move and click the mouse: simulated"]
    assert out["none"]["described"] is None and out["none"]["empty"] == ""
    assert "Wayland" in out["none"]["title"] and "This desktop" not in out["none"]["title"]


def test_the_matrix_words_are_translated_in_the_page_catalog():
    page = json.loads((INTERFACE / "i18n" / "pages" / "desktop_agent" / "it.json").read_text(encoding="utf-8"))
    assert page["This desktop: {platform}"] == "Questo desktop: {platform}"
    assert page["In background (not available)"] == "In background (non disponibile)"
    assert [page[key] for key in ("works here", "simulated", "not here")] == ["funziona qui", "simulato", "non presente"]
    assert page["See the whole screen"] == "Vedere tutto lo schermo"
