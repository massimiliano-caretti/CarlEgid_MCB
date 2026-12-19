"""
The Entity's living form in the top bar (F063, interface.entity_avatar; js/components/entity_*.js):

  - nothing of it is in the start-up graph of main.js nor in index.html: its modules, three.js and its style load
    only when it is shown (companion_panel.js imports it on demand)
  - the state machine and the looks (entity_state.js, node): speaking > listening > thinking (no word yet) / writing >
    a calm error held a few seconds > idle; less motion is almost still; colours from the theme's variables; the
    frame pacing (30 / 60 / 4 a second)
  - the companion controller drives it (node, a small fake DOM): the switch (this browser's preference, else the
    engine's default) mounts it before the chat's title and removes it; the chat's events (first word, tool, error),
    the voice and the microphone move it; Settings > Interface holds the switch
  - in headless Chrome on the real modules and the vendored three.js (served as the interface server serves it): it
    draws (WebGL, else 2D), pulses with a real analyser, stops drawing while hidden, slows down with less motion and
    grows on a click, Esc makes it small again
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import threading
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.interface.test_composer_plus import _Quiet, _browser
from tests.interface.test_review_interface import JS, needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface"
NEW_JS = ["components/entity_state.js", "components/entity_avatar.js", "components/entity_form3d.js",
          "components/entity_form2d.js"]
TOUCHED_JS = [*NEW_JS, "components/companion_panel.js", "components/interface_settings.js", "main.js"]


def _server_module():
    spec = importlib.util.spec_from_file_location("serve_interface_entity_ui", INTERFACE / "serve_interface.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@needs_node
@pytest.mark.parametrize("name", TOUCHED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_nothing_of_it_loads_at_start():
    graph = _server_module().module_graph(INTERFACE, "js/main.js")
    assert not [path for path in graph if "entity_" in path]
    static = re.compile(r"^\s*import\b[^;]*entity_avatar", re.MULTILINE)
    panel = (JS / "components" / "companion_panel.js").read_text(encoding="utf-8")
    assert 'import("./entity_avatar.js")' in panel and not static.search(panel)
    index = (INTERFACE / "index.html").read_text(encoding="utf-8")
    assert "entity_avatar" not in index and "three" not in index
    assert (INTERFACE / "css" / "entity_avatar.css").is_file()


@needs_node
def test_states_looks_colours_and_pacing():
    out = run_node("""
const s = await import("__JS__/components/entity_state.js");
const at = 100000;
const states = [
  s.entityState({}),
  s.entityState({ busy: true }),
  s.entityState({ busy: true, streaming: true }),
  s.entityState({ busy: true, streaming: true, speaking: true }),
  s.entityState({ busy: true, listening: true }),
  s.entityState({ speaking: true, listening: true }),
  s.entityState({ errorAt: at, now: at + 1000 }),
  s.entityState({ errorAt: at, now: at + s.ERROR_HOLD_MS + 1 }),
  s.entityState({ errorAt: at, now: at + 1000, busy: true }),
];
const reduced = s.lookFor("thinking", true), full = s.lookFor("thinking");
let look = s.lookFor("idle");
for (let i = 0; i < 4; i++) look = s.blendLook(look, s.lookFor("thinking"), 0.05);
const halfway = look.swirl;
for (let i = 0; i < 200; i++) look = s.blendLook(look, s.lookFor("thinking"), 0.05);
const dark = s.palette({ accent: "#d9825b", accentStrong: "#e6997a", warning: "#d9a03f", background: "#262624" });
const light = s.palette({ accent: "rgb(174, 86, 48)", background: "#faf9f5" });
let env = 0; const rise = []; for (let i = 0; i < 5; i++) { env = s.envelope(env, 1, 1 / 30); rise.push(env); }
let fall = env; for (let i = 0; i < 5; i++) fall = s.envelope(fall, 0, 1 / 30);
console.log(JSON.stringify({ states, every: s.STATES.every((x) => s.LOOKS[x]),
  reduced: { spin: reduced.spin, swirl: reduced.swirl, energy: reduced.energy, glow: reduced.glow },
  full: { spin: full.spin, energy: full.energy, glow: full.glow }, halfway, settled: look.swirl,
  dark, light, errorColor: s.lookColor(dark, s.lookFor("error")), idleColor: s.lookColor(dark, s.lookFor("idle")),
  rise, fall, rmsSilent: s.rmsLevel(new Float32Array(64)), rmsLoud: s.rmsLevel(new Float32Array(64).fill(0.5)),
  rmsEmpty: s.rmsLevel([]),
  frames: [s.frameInterval({}), s.frameInterval({ expanded: true }), s.frameInterval({ reduced: true, expanded: true })],
  colors: [s.parseColor("#fff"), s.parseColor("rgba(0, 128, 255, .5)"), s.parseColor("nonsense", [1, 0, 0])] }));
""")
    assert out["states"] == ["idle", "thinking", "writing", "speaking", "listening", "speaking", "error", "idle",
                             "thinking"]
    assert out["every"]
    # less motion: no spin or swirl, a tenth of the energy; the brightness still tells the state
    assert out["reduced"]["spin"] == 0 and out["reduced"]["swirl"] == 0
    assert out["reduced"]["energy"] == pytest.approx(out["full"]["energy"] * 0.1)
    assert out["reduced"]["glow"] == out["full"]["glow"]
    # eased, never abrupt: part of the way after 0.2 s, there after 10 s
    assert 0.15 < out["halfway"] < 0.95 and out["settled"] == pytest.approx(0.95, abs=1e-3)
    assert out["dark"]["light"] is False and out["light"]["light"] is True
    assert out["dark"]["core"] == pytest.approx([217 / 255, 130 / 255, 91 / 255])
    assert out["errorColor"] != out["idleColor"] and out["idleColor"] == out["dark"]["core"]
    assert out["rise"][0] > 0.5 and out["rise"] == sorted(out["rise"])         # fast attack
    assert 0.1 < out["fall"] < out["rise"][-1]                                  # slow release
    assert out["rmsSilent"] == 0 and out["rmsLoud"] == 1 and out["rmsEmpty"] == 0
    assert out["frames"] == pytest.approx([1000 / 30, 1000 / 60, 250])
    assert out["colors"] == [[1, 1, 1], pytest.approx([0, 128 / 255, 1]), [1, 0, 0]]


@needs_node
def test_the_companion_controller_drives_it_and_the_switch():
    out = run_node("""
const anchor = new FakeNode("div"); anchor.className = "topbar-title";
const topbar = mount("topbar", "header"); topbar.className = "topbar"; topbar.append(anchor);
document.querySelector = (selector) => (selector === ".topbar .topbar-title" ? anchor : null);
const { appState } = await import("__JS__/state/app_state.js");
const { CompanionController, entityAvatarOn } = await import("__JS__/components/companion_panel.js");
const bus = () => { const on = {}; return { addEventListener: (type, h) => (on[type] ||= []).push(h),
  removeEventListener: (type, h) => { on[type] = (on[type] || []).filter((x) => x !== h); },
  dispatchEvent: (event) => (on[event.type] || []).slice().forEach((h) => h(event)), count: (type) => (on[type] || []).length }; };
const voiceOutput = { events: bus() }, voiceInput = { events: bus() };
const companion = new CompanionController({ client: { personas: async () => [] }, voiceOutput, voiceInput });
const until = async (test) => { for (let i = 0; i < 100 && !test(); i++) await new Promise((r) => setTimeout(r, 10)); };
const form = () => topbar.children.find((n) => n.className.includes("entity-avatar"));
const shot = (label) => ({ label, state: form()?.dataset.state || null, aria: form()?.getAttribute("aria-label") || null });
const chat = async (event) => { companion.observeChat(event); await tick(); };   // forwarded once the form is loaded
const out = [];
appState.set({ config: { features: [] } });
out.push({ label: "off by default", mounted: Boolean(form()), on: entityAvatarOn() });
appState.set({ config: { features: [], entity_avatar: true } });
await until(() => companion.entity);
const entity = await companion.entity;
await entity.ready;
out.push({ ...shot("on by the engine's default"), before: topbar.children.indexOf(form()) < topbar.children.indexOf(anchor),
           form: form().dataset.form, style: document.head.children.some((n) => String(n.href).endsWith("/interface/css/entity_avatar.css")) });
appState.set({ busy: true });                                 out.push(shot("turn starts"));
await chat({ type: "token", text: "Hi" });         out.push(shot("first word"));
await chat({ type: "tool_call", name: "x" });      out.push(shot("a tool"));
await chat({ type: "error", text: "boom" });
appState.set({ busy: false });                                out.push(shot("turn failed"));
voiceInput.events.dispatchEvent(new CustomEvent("listen-start"));   out.push(shot("microphone"));
voiceInput.events.dispatchEvent(new CustomEvent("level", { detail: { level: 0.05 } }));
const mic = entity.micLevel;
voiceInput.events.dispatchEvent(new CustomEvent("listen-end"));
voiceOutput.events.dispatchEvent(new CustomEvent("play", { detail: { audio: null, text: "Ciao a tutti", silent: true } }));
out.push({ ...shot("voice"), levels: entity.voice?.levels?.length || 0, mic });
voiceOutput.events.dispatchEvent(new CustomEvent("end", { detail: { audio: null } }));
await new Promise((r) => setTimeout(r, 200));
out.push({ ...shot("voice ended"), voice: entity.voice });
appState.set({ busy: true });                                 out.push(shot("next turn clears the error"));
appState.set({ busy: false });
appState.setPreference("entityAvatar", false);
await tick();
out.push({ label: "this browser's switch off", mounted: Boolean(form()), entity: companion.entity,
           listeners: voiceOutput.events.count("play") + voiceInput.events.count("level") });
const { renderInterfaceSettings } = await import("__JS__/components/interface_settings.js");
const body = new FakeNode("div");
renderInterfaceSettings(body);
const row = walk(body).find((n) => n.tagName === "LABEL" && n.textContent.startsWith("Living form of CarlEgid"));
const box = row.children[0];
const before = Boolean(box.checked);              // unchecked: no "checked" attribute (the fake DOM)
box.checked = true; box.dispatchEvent({ type: "change" });
await until(() => form());
out.push({ label: "settings", before, pref: appState.get("preferences").entityAvatar, mounted: Boolean(form()) });
console.log(JSON.stringify(out));
""")
    by = {entry["label"]: entry for entry in out}
    assert by["off by default"] == {"label": "off by default", "mounted": False, "on": False}
    on = by["on by the engine's default"]
    assert on["state"] == "idle" and on["aria"] == "CarlEgid · Ready" and on["before"] and on["style"]
    assert on["form"] == "css"                                   # node: no canvas at all, the CSS form stays
    assert by["turn starts"]["state"] == "thinking" and by["first word"]["state"] == "writing"
    assert by["a tool"]["state"] == "thinking"
    assert by["turn failed"]["state"] == "error" and by["turn failed"]["aria"] == "CarlEgid · Something went wrong"
    assert by["microphone"]["state"] == "listening"
    assert by["voice"]["state"] == "speaking" and by["voice"]["levels"] > 0 and by["voice"]["mic"] == pytest.approx(0.6)
    assert by["voice ended"]["state"] == "error" and by["voice ended"]["voice"] is None   # the error still held
    assert by["next turn clears the error"]["state"] == "thinking"
    off = by["this browser's switch off"]
    assert off["mounted"] is False and off["entity"] is None
    assert off["listeners"] == 2                                 # only the companion's own are left
    assert by["settings"] == {"label": "settings", "before": False, "pref": True, "mounted": True}


class _Shared(_Quiet):
    """The interface folder, plus the vendored files the interface server shares (SHARED_VENDOR)."""

    shared: dict = {}

    def translate_path(self, path):
        target = self.shared.get(path.split("?", 1)[0])
        return str(target) if target else super().translate_path(path)


BROWSER = r"""
async () => {
  for (const href of ["/css/tokens.css", "/css/layout.css", "/css/shell.css"]) {
    document.head.append(Object.assign(document.createElement("link"), { rel: "stylesheet", href }));
  }
  document.body.innerHTML = '<main class="main"><header class="topbar"><div class="topbar-title"><button class="chat-title">Chat</button></div></header></main>';
  const { mountEntity } = await import("/js/components/entity_avatar.js");
  const anchor = document.querySelector(".topbar-title");
  const entity = mountEntity(anchor);
  await entity.ready;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let draws = 0;
  const draw = entity.form.draw.bind(entity.form);
  entity.form.draw = (...args) => { draws += 1; return draw(...args); };
  const lit = () => {                         // the pixels of a frame drawn now (the WebGL buffer is read at once)
    entity.render(performance.now());
    const copy = Object.assign(document.createElement("canvas"), { width: entity.canvas.width, height: entity.canvas.height });
    const ctx = copy.getContext("2d");
    ctx.drawImage(entity.canvas, 0, 0);
    const data = ctx.getImageData(0, 0, copy.width, copy.height).data;
    let count = 0;
    for (let i = 3; i < data.length; i += 4) if (data[i] > 8) count += 1;
    return count / (copy.width * copy.height);
  };
  const result = { form: entity.form.kind, three: Boolean(window.THREE), before: anchor.previousElementSibling === entity.root,
                   size: [entity.canvas.width, entity.canvas.height], litIdle: lit() };
  await sleep(500);
  result.drawsHalfSecond = draws;
  // the voice: a real analyser on a tone
  const context = new AudioContext();
  await context.resume();
  const tone = context.createOscillator();
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  tone.connect(analyser);
  tone.start();
  entity.update({ speaking: true });
  entity.listenTo({ analyser });
  await sleep(400);
  result.speaking = { state: entity.root.dataset.state, level: entity.level };
  tone.stop();
  entity.listenTo({});
  entity.update({});
  // off screen (display: none): no frames
  entity.root.style.display = "none";
  await sleep(300);
  let before = draws;
  await sleep(400);
  result.drawsHidden = draws - before;
  entity.root.style.display = "";
  await sleep(300);
  before = draws;
  await sleep(300);
  result.drawsShownAgain = draws - before;
  // a click: large; Esc: small again
  entity.root.click();
  await sleep(150);
  result.expanded = { aria: entity.root.getAttribute("aria-expanded"), width: entity.canvas.clientWidth,
                      caption: getComputedStyle(entity.caption).display, lit: lit() };
  const escape = new KeyboardEvent("keydown", { key: "Escape", cancelable: true });
  document.dispatchEvent(escape);
  await sleep(100);
  result.collapsed = { aria: entity.root.getAttribute("aria-expanded"), width: entity.canvas.clientWidth,
                      taken: escape.defaultPrevented, form: entity.root.dataset.form };
  // less motion (Settings > Appearance): a few frames a second
  document.documentElement.setAttribute("data-motion", "reduce");
  await sleep(200);
  before = draws;
  await sleep(1000);
  result.drawsReducedSecond = draws - before;
  entity.destroy();
  result.removed = !document.querySelector(".entity-avatar");
  return result;
}
"""


def test_it_draws_pulses_pauses_and_grows_in_chrome():
    playwright = pytest.importorskip("playwright.sync_api")
    _Shared.shared = _server_module().SHARED_VENDOR
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Shared, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with playwright.sync_playwright() as p:
            browser = _browser(p)
            page = browser.new_page(viewport={"width": 1000, "height": 700})
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/js/state/app_state.js", wait_until="domcontentloaded")
            result = page.evaluate(BROWSER)
            browser.close()
    finally:
        server.shutdown()
    assert result["form"] in {"3d", "2d"} and result["before"]
    if result["form"] == "3d":
        assert result["three"]
    assert result["litIdle"] > 0.02                               # light on the canvas, not an empty frame
    assert 6 <= result["drawsHalfSecond"] <= 20                   # about 30 frames a second, never 60 when small
    assert result["speaking"]["state"] == "speaking" and result["speaking"]["level"] > 0.1
    assert result["drawsHidden"] == 0 and result["drawsShownAgain"] > 0
    assert result["expanded"]["aria"] == "true" and result["expanded"]["width"] >= 160
    assert result["expanded"]["caption"] == "block" and result["expanded"]["lit"] > 0.02
    # its Escape is marked as taken (utils/escape_owner.js): the page's own Escape does not also stop the answer
    assert result["collapsed"] == {"aria": "false", "width": 30, "taken": True, "form": result["form"]}
    assert result["drawsReducedSecond"] <= 6
    assert result["removed"]
