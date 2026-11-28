"""
UNS-26: the browser pane (interface/js/components/browser_pane.js, browser_pane_view.js) in node with the fake DOM and
engine client of test_artifacts_interface.py: nothing of it at start-up (only a dynamic import on the first browser
step and from /browser), its stylesheet and catalog on first use, the engine's stream while it is shown and never
while hidden, the live picture and the steps, take over with clicks / keys / wheel as the user's input, the chat
switch, the phone (a lit chip, no pane popping up) and a pane the user closed staying closed.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
SETUP = r"""
const head = new FakeNode("head");
head.append = function (...nodes) { FakeNode.prototype.append.call(this, ...nodes); nodes.forEach((n) => n.dispatch("load")); };
document.head = head;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const follows = [];
const follow = (client, chat, onEvent, signal) => new Promise((resolve) => {
  const entry = { chat, onEvent, signal, ended: false };
  follows.push(entry);
  signal.addEventListener("abort", () => { entry.ended = true; resolve(); });
});
const { appState } = await import("__JS__/state/app_state.js");
const paneOf = () => walk(document.body).find((n) => n.tagName === "aside" && n.className.includes("browser-pane"));
const text = (root) => walk(root).map((n) => n._text).join(" ");
const STATE = { open: true, held: false, visible: false, url: "https://news.example.org/", title: "News", enabled: true,
  available: true, reason: "", note: "Playwright's own browser build 1243 is not installed", web_blocked: false,
  temporary: true, steps: [{ n: 1, at: 1764000000, text: "open https://news.example.org/", by: "agent", url: "https://news.example.org/",
  title: "News", frame: 3 }], current: { id: 3 } };
"""


def run(script: str) -> dict:
    return run_node(SETUP + script)


def test_nothing_of_the_pane_loads_at_start_up():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [path for path in graph if "browser_pane" in path]
    static = re.compile(r'^\s*import\b[^;]*browser_pane', re.MULTILINE)
    for name in ("chat_events.js", "components/slash_commands.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "browser_pane.js" in source and not static.search(source), name
    assert "browser-pane" not in (ROOT / "interface" / "index.html").read_text(encoding="utf-8")


@needs_node
def test_the_pane_follows_the_stream_only_while_shown():
    out = run("""
appState.set({ currentConversationId: "c1" });
const client = fakeClient();
const before = head.children.length;
const pane = await import("__JS__/components/browser_pane.js");
const afterImport = head.children.length;
const shown = await pane.openBrowserPane(client, { follow });
const styles = head.children.map((n) => n.attrs.href);
const opened = follows.map((f) => f.chat);
follows[0].onEvent("state", STATE);
follows[0].onEvent("frame", { id: 4, step: 1, url: "https://news.example.org/", title: "News", image: "AAAA" });
follows[0].onEvent("step", { n: 2, at: 1764000001, text: "click e5", by: "agent", url: "https://news.example.org/", title: "News", frame: null });
const root = paneOf();
const picture = walk(root).find((n) => n.tagName === "img").src;
const steps = byClass(root, "browser-pane-step").length;
const notes = text(byClass(root, "browser-pane-notes")[0]);
const chip = walk(document.body).find((n) => n.attrs["aria-controls"] === "browser-pane");
const chipOn = chip.className.includes("on");
document.hidden = true; document.dispatchEvent({ type: "visibilitychange" });
const hiddenEnded = follows[0].ended;
document.hidden = false; document.dispatchEvent({ type: "visibilitychange" });
const reopened = follows.length;
appState.set({ currentConversationId: "c2" });
const switched = { oldEnded: follows[1].ended, chat: follows.at(-1).chat, steps: byClass(root, "browser-pane-step").length };
await buttonsNamed(root, "Close the pane")[0].click();
const closedEnded = follows.at(-1).ended;
console.log(JSON.stringify({ before, afterImport, styles, opened, picture, steps, notes, chipOn, hiddenEnded, reopened,
  switched, closedEnded, hidden: root.hidden, chipStays: Boolean(chip.parentNode), calls: client.calls.map((c) => c.path) }));
""")
    assert out["before"] == 0 and out["afterImport"] == 0 and out["styles"] == ["css/browser_pane.css"]
    assert out["opened"] == ["c1"] and out["picture"] == "data:image/jpeg;base64,AAAA" and out["steps"] == 2
    assert "live" in out["notes"] and "Temporary chat" in out["notes"] and "1243" in out["notes"] and out["chipOn"]
    assert out["hiddenEnded"] and out["reopened"] == 2
    assert out["switched"] == {"oldEnded": True, "chat": "c2", "steps": 0}
    assert out["closedEnded"] and out["hidden"] and out["chipStays"] and out["calls"] == []   # no polling, no GET


@needs_node
def test_take_over_sends_the_users_own_clicks_keys_and_wheel():
    out = run("""
appState.set({ currentConversationId: "c1" });
const posted = [];
const client = fakeClient({ "/api/browser-pane/c1/": (path, options) => { posted.push([path.split("/").pop(), options.body]);
  return { ...STATE, held: path.endsWith("/hold") ? options.body.on : true }; } });
const pane = await import("__JS__/components/browser_pane.js");
await pane.openBrowserPane(client, { follow });
follows[0].onEvent("state", STATE);
const root = paneOf();
const stage = byClass(root, "browser-pane-stage")[0];
await stage.dispatch("click", { clientX: 50, clientY: 50 });          // not held: nothing is sent
await buttonsNamed(root, "Take over")[0].click();
const held = root.className.includes("held") && buttonsNamed(root, "Hand back").length === 1;
const image = walk(root).find((n) => n.tagName === "img");
image.getBoundingClientRect = () => ({ left: 10, top: 20, width: 200, height: 100 });
await stage.dispatch("click", { clientX: 110, clientY: 45 });
await stage.dispatch("keydown", { key: "h" }); await stage.dispatch("keydown", { key: "i" });
await stage.dispatch("keydown", { key: "c", ctrlKey: true });         // a shortcut stays the browser's
await stage.dispatch("keydown", { key: "Enter" });
await wait(5);
await stage.dispatch("wheel", { deltaY: 120 }); await stage.dispatch("wheel", { deltaY: 80 });
await wait(200);
await buttonsNamed(root, "Hand back")[0].click();
console.log(JSON.stringify({ posted, held }));
""")
    assert out["held"]
    assert out["posted"] == [["hold", {"on": True}], ["input", {"kind": "click", "x": 0.5, "y": 0.25}],
                             ["input", {"kind": "text", "text": "hi"}], ["input", {"kind": "key", "key": "Enter"}],
                             ["input", {"kind": "scroll", "dy": 200}], ["hold", {"on": False}]]


@needs_node
def test_a_browser_step_opens_the_pane_on_a_desktop_only_and_never_after_the_user_closed_it():
    out = run("""
appState.set({ currentConversationId: "c1" });
const pane = await import("__JS__/components/browser_pane.js");
window.innerWidth = 500;                                               // a phone: only the chip lights
const phone = await pane.onBrowserStep(fakeClient(), { follow });
const phoneState = { shown: phone.shown, chipOn: phone.chip.className.includes("on"), follows: follows.length };
pane.resetBrowserPane();
window.innerWidth = 1400;
const desktop = await pane.onBrowserStep(fakeClient(), { follow });
const desktopShown = desktop.shown;
await buttonsNamed(paneOf(), "Close the pane")[0].click();
const again = await pane.onBrowserStep(fakeClient(), { follow });
console.log(JSON.stringify({ phoneState, desktopShown, reopened: again.shown }));
""")
    assert out["phoneState"] == {"shown": False, "chipOn": True, "follows": 0}
    assert out["desktopShown"] is True and out["reopened"] is False


@needs_node
def test_the_pure_parts():
    out = run("""
const v = await import("__JS__/components/browser_pane_view.js");
let view = v.mergeState(v.emptyView(), "state", { open: true, steps: [{ n: 1, by: "agent", text: "open" }] });
view = v.mergeState(view, "frame", { id: 9, step: 1, url: "https://a.example/", title: "A", image: "x" });
const framed = { frame: view.steps[0].frame, image: "image" in view.current, url: view.url };
view = v.mergeState(view, "closed", {});
console.log(JSON.stringify({ framed, closed: [view.open, view.steps.length],
  keys: [v.keyInput({ key: "a" }), v.keyInput({ key: "Tab", shiftKey: true }), v.keyInput({ key: "v", metaKey: true }),
         v.keyInput({ key: "F5" }), v.keyInput({ key: " " })],
  points: [v.pointerFraction(60, 70, { left: 10, top: 20, width: 100, height: 100 }), v.pointerFraction(5, 5, { left: 10, top: 20, width: 100, height: 100 })],
  notes: v.notesOf({ ...v.emptyView(), enabled: false, web_blocked: true }).map((n) => n.tone),
  who: [v.whoDid({ by: "user" }, "G"), v.whoDid({ by: "user_browser" }, "G"), v.whoDid({ by: "agent" }, "Ada")],
  openable: [v.openable("https://x.org"), v.openable("about:blank"), v.openable("javascript:alert(1)")] }));
""")
    assert out["framed"] == {"frame": 9, "image": False, "url": "https://a.example/"} and out["closed"] == [False, 0]
    assert out["keys"] == [{"kind": "text", "text": "a"}, {"kind": "key", "key": "Shift+Tab"}, None, None,
                           {"kind": "text", "text": " "}]
    assert out["points"] == [{"x": 0.5, "y": 0.5}, None]
    assert out["notes"] == ["warn", "warn"] and out["who"] == ["You", "Your browser", "Ada"]
    assert out["openable"] == [True, False, False]
