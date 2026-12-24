"""
"Talk with" of the optional container add-on in the web interface (interface/js/components/talk_with.js, the two
slots of index.html, the lazy start in app_shell.js, css/talk_with.css, the interface server's forwarding of the
kit's files), with the small fake DOM of the r11 review:

  - nothing configured: index.html's two slots are empty and hidden, the chat bar's markup is byte for byte as before,
    app_shell.js imports the module only when the configuration says container: true, and the module is never
    fetched otherwise;
  - the handshake through CarlEgid's connector with CarlEgid's own headers; compatible -> the kit imported from the
    page's own origin and mounted exactly as the protocol says (the two slots, CarlEgid's chat as hostChat, the
    connector's base, CarlEgid's name and icon as SYSTEM, the language);
  - compatible false, an older protocol, a strange kit path, the container down -> SYSTEM alone (CarlEgid's icon, a
    one-entry disabled list), no import, the handshake again every retry while the page is visible;
  - a configuration without container: true (signed out, another account) removes everything and gives CarlEgid's
    chat back;
  - the interface server forwards the kit's static files to the engine without forged client headers (so the import
    is same-origin), never api/... nor a "..".
"""

from __future__ import annotations

import hashlib
import importlib.util
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INDEX = (ROOT / "interface" / "index.html").read_text(encoding="utf-8")
# The chat bar's markup (footer.composer-area), byte for byte: the add-on never changes it (CLAUDE.md, the owner)
COMPOSER_SHA256 = "ef933e8089545e86cc422210d559f2f0876a83b9a2fa19e144a9e8b98847715b"


@needs_node
@pytest.mark.parametrize("name", ["components/talk_with.js", "components/app_shell.js"])
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def _composer_block() -> str:
    start = INDEX.index('<footer class="composer-area">')
    return INDEX[start:INDEX.index("</footer>", start) + len("</footer>")]


def test_the_slots_are_empty_hidden_and_outside_the_chat_bar():
    assert INDEX.count('<div id="talk-with" hidden></div>') == 1
    assert INDEX.count('<section id="ext-chat" hidden></section>') == 1
    topbar = INDEX[INDEX.index('<header class="topbar">'):INDEX.index("</header>")]
    title_end = topbar.index('<div class="topbar-title">')
    assert topbar.index('<div id="talk-with" hidden>') > title_end                  # right after .topbar-title
    assert topbar.index('<div id="talk-with" hidden>') < topbar.index('id="model-selector"')
    assert INDEX.index('id="chat-scroll"') < INDEX.index('id="ext-chat"') < INDEX.index('<footer class="composer-area">')
    assert "talk-with" not in _composer_block() and "ext-chat" not in _composer_block()
    assert hashlib.sha256(_composer_block().encode()).hexdigest() == COMPOSER_SHA256
    assert re.search(r"<(script|link)[^>]*talk_with", INDEX) is None                 # nothing loaded at start


def test_the_page_without_the_add_on_is_the_page_of_before():
    """index.html minus the two slots (and their comment lines) is byte for byte the page of before the add-on."""
    done = subprocess.run(["git", "show", "aad21365a:interface/index.html"], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        pytest.skip("not a git checkout with the commit before the add-on")
    added = [line for line in INDEX.splitlines(keepends=True) if "talk-with" in line or "ext-chat" in line
             or ("container add-on" in line and line.strip().startswith("<!--"))]
    assert len(added) == 4
    # the same release turned the porthole frame off by default (appearance.js): the only other line that changed
    before = done.stdout.replace('"data-frame": p.frame === "none" ? "none" : null',
                                 '"data-frame": p.frame === "porthole" ? "porthole" : null')
    assert "".join(line for line in INDEX.splitlines(keepends=True) if line not in added) == before


def test_app_shell_imports_the_module_only_when_the_configuration_says_container():
    source = (JS / "components" / "app_shell.js").read_text(encoding="utf-8")
    assert source.count('import("./talk_with.js")') == 1 and "from \"./talk_with.js\"" not in source
    block = source[source.index("function startTalkWithSlot"):source.index("/** Everything above, once")]
    assert "config?.container !== true" in block and block.index("config?.container !== true") < block.index("import(")
    assert re.search(r"startTalkWithSlot\(sidebar\);", source)
    for path in (JS / "main.js", JS / "components" / "sidebar.js"):
        assert "talk_with" not in path.read_text(encoding="utf-8"), path


def test_the_theme_maps_every_kit_property_and_never_styles_the_chat_bar():
    css = (ROOT / "interface" / "css" / "talk_with.css").read_text(encoding="utf-8")
    for name, token in (("bg", "--bg-app"), ("fg", "--text"), ("muted", "--text-muted"), ("border", "--border"),
                        ("accent", "--accent"), ("radius", "--radius-md"), ("font", "--font-sans")):
        assert f"--hk-{name}: var({token});" in css
    rules = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    assert "composer" not in rules


NODE_SETUP = """
const { appState } = await import("__JS__/state/app_state.js");
const header = mount("talk-with"); header.hidden = true;
const chat = mount("ext-chat", "section"); chat.hidden = true;
const scroll = mount("chat-scroll", "section");
const footer = mount("composer", "footer"); footer.className = "composer-area";
document.querySelector = (selector) => selector === "footer.composer-area" ? footer : null;
document.baseURI = "http://127.0.0.1:8781/";
document.visibilityState = "visible";
globalThis.location = { origin: "http://127.0.0.1:8781", href: "http://127.0.0.1:8781/" };
const fetched = [];
let hello = { protocol: 1, accepts: [1], compatible: true, kit: "js/host_kit/kit.js", version: "x" };
let reachable = true;
globalThis.fetch = async (url, options) => {
  fetched.push({ url, headers: options?.headers });
  if (!reachable) throw new Error("connection refused");
  return { ok: true, status: 200, json: async () => hello };
};
const imported = [];
const mounts = [];
let destroyed = 0;
const importKit = async (url) => { imported.push(url); return { mount: (options) => { mounts.push(options);
  return { refresh() {}, destroy() { destroyed += 1; } }; } }; };
const client = { baseUrl: "http://127.0.0.1:8780", authHeaders: () => ({ Authorization: "Bearer session-token" }) };
const { startTalkWith } = await import("__JS__/components/talk_with.js");
const settle = async () => { for (let i = 0; i < 8; i += 1) await tick(); };
"""


@needs_node
def test_compatible_mounts_the_kit_exactly_as_the_protocol_says():
    out = run_node(NODE_SETUP + """
appState.set({ config: { container: true, access: { owner: true } } });
startTalkWith(client, { importKit, retryMs: 50 });
await settle();
const options = mounts[0];
console.log(JSON.stringify({ fetched, imported, count: mounts.length, headerHidden: header.hidden,
  sameSlots: options.header === header && options.chat === chat,
  hostChat: options.hostChat.length === 2 && options.hostChat[0] === scroll && options.hostChat[1] === footer,
  base: options.base, headers: options.headers(), system: options.system, lang: options.lang,
  style: document.head.children.map((c) => c.attrs.href) }));
""")
    assert out["fetched"] == [{"url": "http://127.0.0.1:8780/api/ext/container/api/host_kit/hello?protocol=1",
                               "headers": {"Authorization": "Bearer session-token"}}]
    assert out["imported"] == ["http://127.0.0.1:8781/api/ext/container/js/host_kit/kit.js"]   # the page's origin
    assert out["count"] == 1 and out["headerHidden"] is False and out["sameSlots"] and out["hostChat"]
    assert out["base"] == "http://127.0.0.1:8780/api/ext/container"
    assert out["headers"] == {"Authorization": "Bearer session-token"}
    assert out["system"] == {"label": "CarlEgid", "icon": "http://127.0.0.1:8781/assets/carlegid.svg", "initials": "CE"}
    assert out["lang"] == "en" and out["style"] == ["css/talk_with.css"]


@needs_node
@pytest.mark.parametrize("answer", ["incompatible", "older", "strange_kit", "down"])
def test_otherwise_system_alone_no_import_and_the_handshake_again(answer):
    out = run_node(NODE_SETUP + f"""
const answer = "{answer}";
if (answer === "incompatible") hello = {{ ...hello, compatible: false }};
if (answer === "older") hello = {{ ...hello, protocol: 2, accepts: [2] }};
if (answer === "strange_kit") hello = {{ ...hello, kit: "../../evil.js" }};
if (answer === "down") reachable = false;
console.warn = console.info = () => {{}};
appState.set({{ config: {{ container: true }} }});
startTalkWith(client, {{ importKit, retryMs: 30 }});
await settle();
const first = {{ hidden: header.hidden, select: header.querySelector("select.talk-with-select"),
  icon: header.querySelector("img.talk-with-icon") }};
const shown = {{ hidden: first.hidden, disabled: first.select?.disabled === true, options: first.select?.children.length,
  label: first.select?.textContent, aria: first.select?.attrs["aria-label"], icon: first.icon?.attrs.src }};
document.visibilityState = "hidden";
const whileHidden = fetched.length;
await new Promise((r) => setTimeout(r, 120));
const hiddenCalls = fetched.length - whileHidden;
document.visibilityState = "visible";
hello = {{ protocol: 1, accepts: [1], compatible: true, kit: "js/host_kit/kit.js" }}; reachable = true;
await new Promise((r) => setTimeout(r, 120));
console.log(JSON.stringify({{ shown, importedBefore: imported.length === 0 || imported.length, hiddenCalls,
  mountedLater: mounts.length, chatHidden: chat.hidden }}));
""")
    assert out["shown"] == {"hidden": False, "disabled": True, "options": 1, "label": "CarlEgid", "aria": "Talk with",
                            "icon": "http://127.0.0.1:8781/assets/carlegid.svg"}
    assert out["hiddenCalls"] == 0                       # no handshake while the page is not visible
    assert out["mountedLater"] == 1 and out["chatHidden"] is True   # mounted as soon as the container answers


@needs_node
def test_without_container_true_nothing_stays_and_carlegid_chat_comes_back():
    out = run_node(NODE_SETUP + """
appState.set({ config: { container: true } });
startTalkWith(client, { importKit, retryMs: 50 });
await settle();
scroll.hidden = true; footer.hidden = true; chat.hidden = false;        // the kit showed another entry
appState.set({ config: { access: { owner: false } } });                // another account signed in
await settle();
const after = { destroyed, header: header.hidden, headerEmpty: header.children.length === 0, chat: chat.hidden,
  scroll: scroll.hidden, footer: footer.hidden, entry: document.body.classList.contains("talk-with-entry") };
const calls = fetched.length;
await new Promise((r) => setTimeout(r, 150));
console.log(JSON.stringify({ ...after, laterCalls: fetched.length - calls }));
""")
    assert out == {"destroyed": 1, "header": True, "headerEmpty": True, "chat": True, "scroll": False,
                   "footer": False, "entry": False, "laterCalls": 0}


@needs_node
def test_nothing_configured_nothing_is_fetched():
    out = run_node(NODE_SETUP + """
appState.set({ config: { access: { owner: true } } });
startTalkWith(client, { importKit, retryMs: 20 });
await new Promise((r) => setTimeout(r, 80));
console.log(JSON.stringify({ fetched: fetched.length, imported: imported.length, header: header.hidden,
  children: header.children.length }));
""")
    assert out == {"fetched": 0, "imported": 0, "header": True, "children": 0}


# --------------------------------------------------------------------------- #
# The interface server: the kit's files from the page's own origin
# --------------------------------------------------------------------------- #

def _interface_module():
    spec = importlib.util.spec_from_file_location("serve_interface_talk_with", ROOT / "interface/serve_interface.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Engine(BaseHTTPRequestHandler):
    seen: list = []

    def log_message(self, *args):
        return

    def do_GET(self):
        Engine.seen.append({"path": self.path, "xff": self.headers.get("X-Forwarded-For"),
                            "proto": self.headers.get("X-Forwarded-Proto")})
        body = b"export function mount() {}"
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_the_interface_server_forwards_only_the_kit_files():
    module = _interface_module()
    engine = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
    threading.Thread(target=engine.serve_forever, daemon=True).start()
    handler = partial(module.InterfaceRequestHandler, engine_port=engine.server_address[1], scheme="http",
                      host_check=True, single_address=False)
    page = module.InterfaceServer(("127.0.0.1", 0), handler)
    threading.Thread(target=page.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{page.server_address[1]}"
    try:
        request = urllib.request.Request(f"{base}/api/ext/container/js/host_kit/kit.js",
                                         headers={"X-Forwarded-For": "10.9.9.9"})
        with urllib.request.urlopen(request, timeout=10) as answer:
            assert answer.read() == b"export function mount() {}"
        assert Engine.seen[-1] == {"path": "/api/ext/container/js/host_kit/kit.js", "xff": None, "proto": None}
        seen = len(Engine.seen)
        for path in ("/api/ext/container/api/host_kit/hello", "/api/ext/container/js/%2e%2e/api/interlocutors",
                     "/api/ext/container/js/../api/x", "/api/chat"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(f"{base}{path}", timeout=10).read()
        assert len(Engine.seen) == seen                                  # none of those reached the engine
    finally:
        page.shutdown()
        engine.shutdown()


@needs_node
def test_the_temporary_mode_reaches_the_kit_and_its_end_ends_the_kit_chats():
    out = run_node(NODE_SETUP.replace("return { refresh() {}, destroy() { destroyed += 1; } };",
                                      "return { refresh() {}, destroy() { destroyed += 1; }, endTemporary: async () => { ended += 1; return []; } };")
                   .replace("let destroyed = 0;", "let destroyed = 0; let ended = 0;") + """
const { announceTemporaryEnded } = await import("__JS__/components/temporary_delete.js");
appState.set({ config: { container: true, access: { owner: true } } });
startTalkWith(client, { importKit, retryMs: 50 });
await settle();
const temporary = mounts[0].temporary;
const before = temporary();
appState.set({ temporaryChat: true });
const modeOn = temporary();
appState.set({ temporaryChat: false, currentConversation: { temporary: true } });
const chatOpen = temporary();
announceTemporaryEnded();
await settle();
console.log(JSON.stringify({ before, modeOn, chatOpen, ended }));
""")
    assert out == {"before": False, "modeOn": True, "chatOpen": True, "ended": 1}


def test_carlegid_announces_every_end_of_its_temporary_chat():
    delete = (JS / "components" / "temporary_delete.js").read_text(encoding="utf-8")
    assert "    announceTemporaryEnded();\n    if (!id)" in delete           # CANC
    assert "if (wasOn && !on) announceTemporaryEnded();" in delete         # the temporary mode switched off


@needs_node
def test_switching_the_temporary_mode_off_announces_its_end_once():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const button = mount("temporary-chat-delete", "button");
const { enableTemporaryDelete, TEMPORARY_ENDED } = await import("__JS__/components/temporary_delete.js");
let ended = 0;
window.addEventListener(TEMPORARY_ENDED, () => { ended += 1; });
enableTemporaryDelete({ client: {}, newChat: async () => {} });
appState.set({ temporaryChat: true });
const afterOn = ended;
appState.set({ temporaryChat: false });
appState.set({ temporaryChat: false });
console.log(JSON.stringify({ afterOn, afterOff: ended }));
""")
    assert out == {"afterOn": 0, "afterOff": 1}
