"""
The engine of the chosen model in the chat bar's model menu (engine selector E3b,
interface/js/components/model_engine_choice.js), in node with the fake DOM of test_artifacts_interface.py:

  - nothing of it loads at start-up: model_selector.js imports it on demand, only when /api/config says
    engine_selector, and asks GET /api/models/{model}/engine when the menu opens;
  - the "Engine" section lists Automatic (with today's engine) and only the engines that serve the same weights; a
    change is PUT and the menu shows the new choice; an error puts the previous choice back;
  - hidden with the selector off, for "Auto", for a provider's model, and when one engine only can serve the model;
  - a colibrì / vLLM model of this computer (stays_local) is never marked "leaves this computer".
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js" / "components"

STATE = r"""
const OPTIONS = [
  { engine: "ollama", label: "Ollama", available: true, reason: "", target: "qwen3.5:9b", running: null, startable: false },
  { engine: "llamacpp", label: "llama.cpp", available: true, reason: "", target: "qwen3.5:9b", running: null, startable: false },
  { engine: "colibri", label: "colibrì", available: true, reason: "", target: "qwen@colibri", running: false, startable: true },
  { engine: "vllm", label: "vLLM", available: false, reason: "vLLM serves Hugging Face folders", target: "", running: null, startable: false }];
const STATE = { model: "qwen3.5:9b", selector: true, preference: "auto", today: "llamacpp", options: OPTIONS };
const { appState } = await import("__JS__/state/app_state.js");
byId["model-selector"] = new FakeNode("div");
"""


def test_nothing_loads_at_start_up():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "model_engine_choice" in name]
    selector = (JS / "model_selector.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./model_engine_choice\.js"\)', selector) and 'from "./model_engine_choice' not in selector
    assert 'appState.get("config")?.engine_selector' in selector
    assert len((JS / "model_engine_choice.js").read_text(encoding="utf-8").splitlines()) <= 600


@needs_node
def test_the_menu_offers_the_engines_of_the_same_weights_and_saves_the_choice():
    out = run_node(STATE + r"""
appState.set({ config: { access: { owner: true }, engine_selector: true }, models: [{ name: "qwen3.5:9b", source: "ollama", tools: true }],
  preferences: { ...appState.get("preferences"), model: "qwen3.5:9b" } });
let saved = null;
const client = fakeClient({ "/api/models/qwen3.5%3A9b/engine": (path, options) => {
  if (options.method === "PUT") { saved = options.body; return { ...STATE, preference: options.body.engine }; }
  return STATE; } });
const { ModelSelector } = await import("__JS__/components/model_selector.js");
const selector = new ModelSelector(client);
selector.toggleDropdown();
for (let i = 0; i < 10; i += 1) await tick();
let menu = selector.buildDropdown();
const select = walk(menu).find((n) => n.tagName === "select" && n.attrs.title?.startsWith("Engine"));
const labels = select.children.map((n) => n.textContent);
const values = select.children.map((n) => n.value);
const titles = byClass(menu, "dropdown-section-title").map((n) => n.textContent);
select.value = "ollama";
await select.dispatch("change");
for (let i = 0; i < 3; i += 1) await tick();
menu = selector.buildDropdown();
const after = walk(menu).find((n) => n.tagName === "select" && n.attrs.title?.startsWith("Engine"));
console.log(JSON.stringify({ labels, values, titles, saved, calls: client.calls.map((c) => `${c.method} ${c.path}`),
  chosen: after.children.filter((n) => "selected" in n.attrs).map((n) => n.value),
  toast: toasts.textContent }));
""")
    assert out["labels"] == ["Automatic (llama.cpp)", "Ollama", "llama.cpp", "colibrì (started when needed)"]
    assert out["values"] == ["auto", "ollama", "llamacpp", "colibri"]               # vLLM: never the same weights
    assert out["titles"].index("Engine") < out["titles"].index("Context window")
    assert out["saved"] == {"engine": "ollama"} and out["chosen"] == ["ollama"]
    assert "GET /api/models/qwen3.5%3A9b/engine" in out["calls"] and "PUT /api/models/qwen3.5%3A9b/engine" in out["calls"]
    assert "Engine of qwen3.5:9b: Ollama" in out["toast"]


@needs_node
def test_hidden_when_off_for_auto_for_providers_and_with_one_engine():
    out = run_node(STATE + r"""
const { ModelSelector } = await import("__JS__/components/model_selector.js");
const { engineChoices, selectable } = await import("__JS__/components/model_engine_choice.js");
const models = [{ name: "qwen3.5:9b", source: "ollama" }, { name: "claude-x@anthropic", source: "remote" },
  { name: "qwen@colibri", source: "remote", stays_local: true }];
async function opened(config, model, answer = STATE) {
  appState.set({ config: { access: { owner: true }, ...config }, models, preferences: { ...appState.get("preferences"), model } });
  const client = fakeClient({ "/api/models/": answer });
  const selector = new ModelSelector(client);
  selector.toggleDropdown();
  for (let i = 0; i < 10; i += 1) await tick();
  const menu = selector.buildDropdown();
  return { engineCalls: client.calls.filter((c) => c.path.endsWith("/engine")).length,
    section: byClass(menu, "dropdown-section-title").some((n) => n.textContent === "Engine") };
}
const one = { ...STATE, options: STATE.options.map((o) => ({ ...o, available: o.engine === "ollama" })) };
const kept = engineChoices({ ...one, preference: "colibri" });
console.log(JSON.stringify({
  off: await opened({}, "qwen3.5:9b"),
  provider: await opened({ engine_selector: true }, "claude-x@anthropic"),
  oneEngine: await opened({ engine_selector: true }, "qwen3.5:9b", one),
  selectorOffInEngine: await opened({ engine_selector: true }, "qwen3.5:9b", { ...STATE, selector: false }),
  local: await opened({ engine_selector: true }, "qwen@colibri"),
  kept: kept.map((c) => [c.value, c.label, c.disabled]),
  selectable: models.map(selectable),
}));
""")
    assert out["off"] == {"engineCalls": 0, "section": False}                  # engines.selector off: not even asked
    assert out["provider"] == {"engineCalls": 0, "section": False}             # a provider's model: never asked
    assert out["oneEngine"] == {"engineCalls": 1, "section": False}
    assert out["selectorOffInEngine"] == {"engineCalls": 1, "section": False}
    assert out["local"] == {"engineCalls": 1, "section": True}                 # a colibrì model of this computer
    # a manual engine that cannot serve the model any more stays listed (disabled), so Automatic can be chosen back
    assert out["kept"] == [["auto", "Automatic (llama.cpp)", False], ["ollama", "Ollama", False],
                           ["colibri", "colibrì (not available)", True]]
    assert out["selectable"] == [True, False, True]


@needs_node
def test_an_engine_reading_another_file_is_marked_and_the_menu_says_answers_differ():
    out = run_node(STATE + r"""
const { engineChoices } = await import("__JS__/components/model_engine_choice.js");
const strata = { engine: "strata", label: "Strata", available: true, reason: "", target: "inkling-2-mini-sq-10@strata",
  running: false, startable: true, other_file: "Strata reads another file of qwen3.5:9b: Inkling-2-Mini-SQ-10.strata" };
const packed = { ...STATE, options: [...STATE.options, strata] };
appState.set({ config: { access: { owner: true }, engine_selector: true },
  models: [{ name: "qwen3.5:9b", source: "ollama" }], preferences: { ...appState.get("preferences"), model: "qwen3.5:9b" } });
async function title(answer) {
  const { ModelSelector } = await import("__JS__/components/model_selector.js");
  const selector = new ModelSelector(fakeClient({ "/api/models/": answer }));
  selector.toggleDropdown();
  for (let i = 0; i < 10; i += 1) await tick();
  const select = walk(selector.buildDropdown()).find((n) => n.tagName === "select" && n.attrs.title?.startsWith("Engine"));
  return select.attrs.title;
}
console.log(JSON.stringify({ choice: engineChoices(packed).find((c) => c.value === "strata"),
  packed: await title(packed), plain: await title(STATE) }));
""")
    assert out["choice"] == {"value": "strata", "label": "Strata (another file of the model)", "disabled": False,
                             "title": "Strata reads another file of qwen3.5:9b: Inkling-2-Mini-SQ-10.strata"}
    assert "another file of the model gives different answers" in out["packed"]
    assert "The same weights, so the same answers" in out["plain"]


@needs_node
def test_a_model_of_this_computer_never_leaves_it():
    out = run_node(r"""
const { appState } = await import("__JS__/state/app_state.js");
byId["model-selector"] = new FakeNode("div");
appState.set({ config: { access: { owner: true } }, models: [
  { name: "claude-x@anthropic", source: "remote", tools: true },
  { name: "qwen@colibri", source: "remote", stays_local: true, tools: true },
  { name: "mistral@vllm", source: "remote", stays_local: true, tools: true }] });
const { ModelSelector } = await import("__JS__/components/model_selector.js");
const menu = new ModelSelector(fakeClient({})).buildDropdown();
console.log(JSON.stringify({ leaves: byClass(menu, "leaves").map((n) => n.attrs.title) }));
""")
    assert out["leaves"] == ["The chat is sent to anthropic"]
