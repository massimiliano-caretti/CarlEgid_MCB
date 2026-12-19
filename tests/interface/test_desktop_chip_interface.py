"""
The chat's Desktop chip in the top bar (components/desktop_chip.js, DESK-02; node with the small fake DOM of
test_review_interface.py):

  - index.html: one #desktop-agent toggle chip in the top bar right after #code-project, hidden, a real button with
    aria-pressed; main.js imports the module only when the engine's config says desktop_agent (no static import);
  - hidden while the switch is off; shown with "Desktop" and its tooltip when on; a click turns the chat's chip on
    (PUT with the chat's id, creating the chat first), the "on" colour class and aria-pressed follow the engine's
    answer, a second click turns it off; changing chat reads that chat's state; an error is shown, the state kept;
  - the composer (chat bar) is never touched; every new or changed script parses; the module's strings live in its
    own page catalog, never in the start-up one.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

INTERFACE = JS.parent
CHANGED_JS = ["components/desktop_chip.js", "main.js"]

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
