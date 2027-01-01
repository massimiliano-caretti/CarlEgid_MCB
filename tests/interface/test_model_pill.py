"""
The Model pill of the web chat bar (interface/js/components/model_pill.js), where the ON / OFF switch was, with a fake
engine client and the small fake DOM of the r11 review:

  - labelled "Model" with no led, no ON / OFF text; grey (off) with no model loaded, green (on) when loaded and
    while a turn runs; the tooltip names the model, its state and what a click does
  - a click on the green pill unloads (POST /api/ollama/power {on: false}), on the grey one loads the chat's model;
    busy while it works, a second click meanwhile is ignored; the memory clock is told (carlegid:model-power)
  - hidden for a network user (the engine refuses the route)
  - in step with the memory clock: a different loaded state seen by the clock reads the pill's state again
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


@needs_node
def test_javascript_syntax():
    for name in ("components/model_pill.js", "components/memory_clock.js", "components/composer_tools.js", "main.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr


SCRIPT = """
const docListeners = {};
document.addEventListener = (type, handler) => { (docListeners[type] ||= []).push(handler); };
document.dispatchEvent = (event) => { (docListeners[event.type] || []).slice().forEach((h) => h(event)); return true; };
const { appState } = await import("__JS__/state/app_state.js");
const { ModelPill } = await import("__JS__/components/model_pill.js");
appState.set({ busy: false });
let power = { running: true, loaded: ["main:7b"], on: true };
const asked = [];
const gate = { hold: null };
const client = { request: async (path, options = {}) => {
  asked.push([path, options.method || "GET", options.body || null]);
  if (client.refuse) throw new Error("owner only");
  if (options.method === "POST") {
    if (gate.hold) await gate.hold.p;
    power = options.body.on ? { running: true, loaded: [options.body.model || "main:7b"], on: true,
      loaded_model: options.body.model || "main:7b" } : { running: true, loaded: [], on: false, unloaded: ["main:7b"], note: "" };
  }
  return power;
} };
const powerEvents = [];
document.addEventListener("carlegid:model-power", (e) => powerEvents.push(e.detail));
const pill = new ModelPill({ client, currentModel: () => "chat:9b" });
const node = pill.element;
const snap = (label) => ({ label, hidden: node.hidden, text: node.textContent, cls: node.className, title: node.title,
  aria: node.getAttribute("aria-label"), pressed: node.getAttribute("aria-pressed"),
  led: Boolean(node.querySelector(".web-activity-led")) });
const out = [snap("before")];
await tick();
out.push(snap("loaded"));
appState.set({ busy: true });
out.push(snap("in use"));
appState.set({ busy: false });
gate.hold = deferred();
node.click();
await tick();
out.push(snap("unloading"));
node.click();                                   // ignored while busy
gate.hold.resolve(); gate.hold = null;
await tick(); await tick();
out.push(snap("unloaded"));
node.click();
await tick(); await tick();
out.push(snap("reloaded"));
// The memory clock sees the model unloaded (Ollama's expiry): the pill reads its state again
power = { running: true, loaded: [], on: false };
const before = asked.length;
document.dispatchEvent(new CustomEvent("carlegid:model-memory", { detail: { loaded: false } }));
await tick();
out.push(snap("clock unloaded"));
const reread = asked.length - before;
document.dispatchEvent(new CustomEvent("carlegid:model-memory", { detail: { loaded: false } }));
await tick();
const again = asked.length - before - reread;
// A network user: the engine refuses, the pill is hidden
client.refuse = true;
await pill.refresh();
out.push(snap("network user"));
console.log(JSON.stringify({ out, posts: asked.filter((a) => a[1] === "POST"), powerEvents, reread, again }));
"""


@needs_node
def test_model_pill_grey_green_click_unload_load_and_hidden():
    result = run_node(SCRIPT)
    snaps = {item["label"]: item for item in result["out"]}
    assert snaps["before"]["hidden"] is True
    loaded = snaps["loaded"]
    assert loaded["hidden"] is False and loaded["text"] == "" and not loaded["led"]   # only the power icon (2026-11-16 evening)
    assert "ON" not in loaded["text"] and "OFF" not in loaded["text"]
    assert "on" in loaded["cls"].split() and "model-pill" in loaded["cls"].split()
    assert loaded["title"] == "Model active: main:7b\nClick to unload it and free the memory"
    assert loaded["pressed"] == "true" and loaded["aria"].startswith("Model: Model active: main:7b")
    assert "in-use" in snaps["in use"]["cls"].split() and snaps["in use"]["title"].startswith("Model in use: main:7b")
    assert "busy" in snaps["unloading"]["cls"].split()
    assert "Loading or unloading the model…" in snaps["unloading"]["title"]
    unloaded = snaps["unloaded"]
    assert "off" in unloaded["cls"].split() and "on" not in unloaded["cls"].split() and "busy" not in unloaded["cls"]
    assert unloaded["title"] == "Model off: no model loaded\nClick to load chat:9b" and unloaded["pressed"] == "false"
    assert unloaded["text"] == ""                                              # the grey power icon, no text
    assert "on" in snaps["reloaded"]["cls"].split()
    assert result["posts"] == [["/api/ollama/power", "POST", {"on": False, "model": ""}],
                               ["/api/ollama/power", "POST", {"on": True, "model": "chat:9b"}]]
    assert result["powerEvents"] == [{"on": False}, {"on": True}]
    assert "off" in snaps["clock unloaded"]["cls"].split() and result["reread"] == 1 and result["again"] == 0
    assert snaps["network user"]["hidden"] is True


@needs_node
def test_memory_clock_tells_the_pill_and_follows_it():
    out = run_node("""
const docListeners = {};
document.addEventListener = (type, handler) => { (docListeners[type] ||= []).push(handler); };
document.dispatchEvent = (event) => { (docListeners[event.type] || []).slice().forEach((h) => h(event)); return true; };
const { appState } = await import("__JS__/state/app_state.js");
const { MemoryClock } = await import("__JS__/components/memory_clock.js");
const asked = [];
const client = { warmState: async (id) => { asked.push(id); return { enabled: true, model: "main:7b", loaded: true,
  seconds_left: 60, kept: false, warm: true }; } };
appState.set({ config: { memory_clock: true }, busy: false, currentConversationId: "c1" });
const seen = [];
document.addEventListener("carlegid:model-memory", (e) => seen.push(e.detail));
new MemoryClock(client, mount("memory-clock", "span"));
await tick();
const before = asked.length;
document.dispatchEvent(new CustomEvent("carlegid:model-power", { detail: { on: false } }));
await tick();
console.log(JSON.stringify({ seen, refreshed: asked.length - before }));
""")
    assert out["seen"] == [{"loaded": True}] * 2 and out["refreshed"] == 1      # opened, then read again


def test_switch_replaced_in_the_row_and_its_style():
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "new ModelPill(" in main and "OllamaSwitch" not in main
    assert not (JS / "components" / "ollama_switch.js").exists()
    css = (ROOT / "interface" / "css" / "composer.css").read_text(encoding="utf-8")
    assert ".model-pill.on" in css and "var(--carlegid-ring)" in css and ".ollama-switch" not in css
    assert len((JS / "components" / "model_pill.js").read_text(encoding="utf-8").splitlines()) <= 600


FACES = """
const { appState } = await import("__JS__/state/app_state.js");
const face = await import("__JS__/components/persona_face.js");
const { ModelPill } = await import("__JS__/components/model_pill.js");
appState.set({ busy: false, config: {} });
let power = { running: true, loaded: ["main:7b"], on: true };
const posts = [];
const client = {
  url: (path) => `http://engine${path}`, withToken: (url) => `${url}?t=x`,
  request: async (path, options = {}) => {
    if (options.method === "POST") posts.push([path, options.body]);
    if (path === "/api/ollama/power") { if (options.method === "POST") power = options.body.on
      ? { running: true, loaded: ["main:7b"], on: true, loaded_model: "main:7b" } : { running: true, loaded: [], on: false }; return power; }
    return {};
  },
};
const voiceFace = face.faceImage();
const pill = new ModelPill({ client, currentModel: () => "" });
document.body.append(pill.element);
await tick(); await tick();
const snap = (label) => ({ label, src: voiceFace.getAttribute("src"), who: voiceFace.dataset.who,
  unloaded: document.body.classList.contains("model-unloaded") });
const out = [snap("loaded")];
pill.element.click();
await tick(); await tick();
out.push(snap("model unloaded"));
pill.element.click();
await tick(); await tick();
out.push(snap("model loaded"));
console.log(JSON.stringify({ out, posts }));
"""


@needs_node
def test_the_voice_face_is_the_carlegid_mark_and_grey_without_a_model():
    result = run_node(FACES)
    snaps = {item["label"]: item for item in result["out"]}
    for snap in snaps.values():
        assert snap["src"] == "assets/carlegid.svg" and snap["who"] == "carlegid"    # no persons: always the Entity
    assert not snaps["loaded"]["unloaded"]
    assert snaps["model unloaded"]["unloaded"] and not snaps["model loaded"]["unloaded"]
    assert not any(path.startswith("/api/personality") for path, _ in result["posts"])


def test_voice_button_face_and_grey_styles():
    composer = (JS / "components" / "composer.js").read_text(encoding="utf-8")
    assert "[faceImage()]" in composer and "ICONS.waves)]" not in composer
    menus = (JS / "components" / "composer_menus.js").read_text(encoding="utf-8")
    assert "voiceModeButton.replaceChildren" not in menus
    css = (ROOT / "interface" / "css" / "composer.css").read_text(encoding="utf-8")
    # no model loaded greys only the Model pill: never the persona buttons nor the voice button's picture
    # no model loaded: every icon grey again (evening)
    assert "body.model-unloaded .voice-mode-button .voice-face" in css and "web-activity-led" not in css
    assert ".voice-face" in css and "border-radius: 50%" in css


def test_no_personality_off_pill_and_model_off_grey():
    # the owner, 2026-11-16: no "Personality off" pill; no "Model" button with a dot; "Model off" grey only while no
    # model is loaded
    tools = (JS / "components" / "composer_tools.js").read_text(encoding="utf-8")
    assert 'label: t("Model off")' not in tools and 'label: t("Personality off")' not in tools
    css = (ROOT / "interface" / "css" / "composer.css").read_text(encoding="utf-8")
    assert ".composer .model-pill.on { display: none; }" not in css and ".composer .model-pill.on {" in css
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "new ModelPill(" in main and "PersonalitySwitch" not in main


PREPARE = """
const docListeners = {};
document.addEventListener = (type, handler) => { (docListeners[type] ||= []).push(handler); };
document.dispatchEvent = (event) => { (docListeners[event.type] || []).slice().forEach((h) => h(event)); return true; };
const { ModelPill } = await import("__JS__/components/model_pill.js");
const { prepareModel } = await import("__JS__/components/model_prepare.js");
const gates = {}, asked = [], power = [];
let loaded = ["main:4b"];
const client = { request: async (path, options = {}) => {
  if (path === "/api/ollama/power") return { running: true, loaded, on: true };
  asked.push([path, options.method, options.body]);
  if (options.body.model === "refused") throw new Error("owner only");
  gates[options.body.model] = deferred();
  await gates[options.body.model].p;
  loaded = [options.body.model];
  return { state: "ready", model: options.body.model, reason: "" };
} };
document.addEventListener("carlegid:model-power", (e) => power.push(e.detail.on));
const pill = new ModelPill({ client, currentModel: () => "chat:9b" });
await tick();
const out = [];
const snap = (label) => out.push([label, pill.element.classList.contains("busy"), pill.element.title.split("\\n")[0]]);
snap("before");
const first = prepareModel(client, "chat:9b");
await tick(); snap("loading");
const second = prepareModel(client, "chat:7b");
gates["chat:9b"].resolve(); await first; await tick(); snap("the last choice still loads");
gates["chat:7b"].resolve(); await second; await tick(); snap("ready");
const refused = await prepareModel(client, "refused"); await tick(); snap("refused");
const auto = await prepareModel(client, "auto");
console.log(JSON.stringify({ out, asked, power, refused, auto }));
"""


@needs_node
def test_the_pill_shows_the_chosen_model_loading_and_names_it_when_ready():
    result = run_node(PREPARE)
    assert [row[:2] for row in result["out"]] == [["before", False], ["loading", True],
                                                  ["the last choice still loads", True], ["ready", False],
                                                  ["refused", False]]
    assert "main:4b" in result["out"][1][2] and "chat:7b" in result["out"][3][2]
    assert [body["model"] for _, _, body in result["asked"]] == ["chat:9b", "chat:7b", "refused"]   # Auto: not asked
    assert {path for path, _, _ in result["asked"]} == {"/api/ollama/power/prepare"}
    assert result["power"] == [True, False] and result["refused"] is None and result["auto"] is None
