"""
UNS-27 interface (interface/js/components/model_sources_*.js, the model menu) in node with the fake DOM and engine
client of test_artifacts_interface.py (no network):

  - nothing of the new sections loads at start-up (the index's static module graph, the start-up catalog); Settings
    > Models and the model menu import them on demand only;
  - the model menu marks a remote model "leaves this computer", lists an MLX folder, and offers the owner the
    Hugging Face folders to convert;
  - Remote providers: the key is sent once and never kept in the page, connecting and testing are explicit calls,
    removing the key asks first;
  - the conversion plan: "Convert now" stays disabled until the consent is ticked, and with problems; the request
    carries the plan's token and consent.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js" / "components"


def test_nothing_loads_at_start_up():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "model_sources_" in name]
    settings = (JS / "llamacpp_settings.js").read_text(encoding="utf-8")
    selector = (JS / "model_selector.js").read_text(encoding="utf-8")
    assert 'import("./model_sources_folders.js")' in settings and 'import("./model_sources_providers.js")' in settings
    assert settings.count('import("./model_sources_local_servers.js")') == 3       # colibrì, vLLM, Strata: on demand
    assert re.search(r'import\("\./model_sources_convert\.js"\)', selector) and 'from "./model_sources' not in selector
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "model_sources" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)


@needs_node
def test_the_model_menu_marks_remote_models_and_offers_conversions():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
byId["model-selector"] = new FakeNode("div");
appState.set({ config: { access: { owner: true } }, models: [
  { name: "qwen3.5:9b", source: "ollama", tools: true },
  { name: "claude-x@anthropic", source: "remote", tools: true, context_length: 200000 },
  { name: "tiny:mlx", source: "mlx", tools: true },
  { name: "tiny-llama:hf", source: "convertible", size_bytes: 2000000, parameter_size: "1.1B", quantization: "BF16" }] });
const { ModelSelector } = await import("__JS__/components/model_selector.js");
const selector = new ModelSelector(fakeClient({}));
const menu = selector.buildDropdown();
const names = byClass(menu, "model-option-name").map((n) => n.textContent);
console.log(JSON.stringify({ names, leaves: byClass(menu, "leaves").map((n) => n.attrs.title),
  mlx: byClass(menu, "mlx").length, convert: buttonsNamed(menu, "Convert...").length, text: menu.textContent }));
""")
    assert any(name.startswith("claude-x@anthropic") and "leaves this computer" in name for name in out["names"])
    assert out["leaves"] == ["The chat is sent to anthropic"] and out["mlx"] == 1 and out["convert"] == 1
    assert "Hugging Face folders (converted once, with your consent)" in out["text"]
    assert "tiny-llama:hf" in out["text"] and "1.1B · BF16" in out["text"]


PROVIDERS = r"""
const ROWS = [{ name: "anthropic", label: "Anthropic", connected: false, key_source: null, models: [], error: "",
  keys_page: "https://console.anthropic.com/settings/keys", leaves_computer: true },
  { name: "openrouter", label: "OpenRouter", connected: true, key_source: "file", models: ["m1@openrouter"], error: "",
  keys_page: "https://openrouter.ai/settings/keys", leaves_computer: true }];
const client = fakeClient({ "/api/models/providers/openrouter/test": { ok: true, models: 1, ms: 42, error: "" },
  "/api/models/providers/openrouter/key": { ok: true },
  "/api/models/providers/": (path, options) => ({ ...ROWS[0], key_source: options.body.api_key ? "file" : null,
    connected: Boolean(options.body.connected) }),
  "/api/models/providers": ROWS });
const { renderRemoteProviders } = await import("__JS__/components/model_sources_providers.js");
const box = new FakeNode("details");
await renderRemoteProviders(box, client);
"""


@needs_node
def test_providers_send_the_key_once_connect_test_and_remove_with_a_question():
    out = run_node(PROVIDERS + """
const cards = byClass(box, "memory-item");
const key = walk(cards[0]).find((n) => n.tagName === "input" && n.attrs.type === "password");
key.value = " sk-ant-secret ";
await buttonsNamed(cards[0], "Save the key")[0].click(); await tick();
const cleared = key.value;
const again = byClass(box, "memory-item");
const toggle = walk(again[0]).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
toggle.checked = true; await toggle.dispatch("change"); await tick();
const router = byClass(box, "memory-item")[1];
await buttonsNamed(router, "Test the connection")[0].click(); await tick();
const tested = router.textContent;
buttonsNamed(router, "Remove the key")[0].click(); await tick();
const asked = layer.textContent;
await buttonsNamed(layer, "Remove")[0].click(); await tick(); await tick();
console.log(JSON.stringify({ cleared, calls: client.calls.filter((c) => c.method !== "GET"), tested, asked,
  marks: byClass(box, "leaves").length, text: box.textContent }));
""")
    assert out["cleared"] == ""
    assert out["calls"] == [
        {"path": "/api/models/providers/anthropic", "method": "PUT", "body": {"api_key": "sk-ant-secret"}},
        {"path": "/api/models/providers/anthropic", "method": "PUT", "body": {"connected": True}},
        {"path": "/api/models/providers/openrouter/test", "method": "POST", "body": None},
        {"path": "/api/models/providers/openrouter/key", "method": "DELETE", "body": None}]
    assert "Connected: 1 models in 42 ms" in out["tested"]
    assert "The OpenRouter key stored on this computer is removed. Continue?" in out["asked"]
    assert out["marks"] == 2 and "sk-ant-secret" not in out["text"] and "Off by default." in out["text"]


@needs_node
def test_the_vllm_section_switches_its_own_server():
    out = run_node(r"""
const ROW = { name: "vllm", label: "vLLM", enabled: false, url: "http://127.0.0.1:8787/v1", refused: "", reachable: null,
  key_env: "", key_set: false, models: [], error: "" };
const client = fakeClient({ "/api/models/providers/vllm": (path, options) => options.method === "PUT"
  ? { ...ROW, enabled: true, reachable: true, models: ["qwen3-4b@vllm"] } : ROW });
const { renderVllm } = await import("__JS__/components/model_sources_local_servers.js");
const box = new FakeNode("details");
await renderVllm(box, client);
const before = box.textContent;
const toggle = walk(box).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
toggle.checked = true; await toggle.dispatch("change"); await tick();
console.log(JSON.stringify({ before, after: box.textContent, calls: client.calls }));
""")
    assert "<model>@vllm" in out["before"] and "8 GB" in out["before"] and "colibrì" not in out["before"]
    assert out["calls"] == [{"path": "/api/models/providers/vllm", "method": "GET", "body": None},
                            {"path": "/api/models/providers/vllm", "method": "PUT", "body": {"enabled": True}}]
    assert "Running: 1 models" in out["after"] and "qwen3-4b@vllm" in out["after"]


@needs_node
def test_the_strata_section_switches_its_own_server():
    out = run_node(r"""
const ROW = { name: "strata", label: "Strata", enabled: false, url: "http://127.0.0.1:8797/v1", refused: "",
  reachable: null, key_env: "", key_set: false, models: [], error: "" };
const client = fakeClient({ "/api/models/providers/strata": (path, options) => options.method === "PUT"
  ? { ...ROW, enabled: true, reachable: true, models: ["inkling-2-mini-sq-10@strata"] } : ROW });
const { renderStrata } = await import("__JS__/components/model_sources_local_servers.js");
const box = new FakeNode("details");
await renderStrata(box, client);
const before = box.textContent;
const toggle = walk(box).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
toggle.checked = true; await toggle.dispatch("change"); await tick();
console.log(JSON.stringify({ before, after: box.textContent, calls: client.calls }));
""")
    assert "<model>@strata" in out["before"] and "unloading its model" in out["before"]
    assert "127.0.0.1:8797" in out["before"] and "vLLM" not in out["before"]
    assert out["calls"] == [{"path": "/api/models/providers/strata", "method": "GET", "body": None},
                            {"path": "/api/models/providers/strata", "method": "PUT", "body": {"enabled": True}}]
    assert "Running: 1 models" in out["after"] and "inkling-2-mini-sq-10@strata" in out["after"]


PLAN = r"""
const PLAN = { folder: "Tiny", route: "gguf", type: "q8_0", token: "tok123", commands: [["py", "convert_hf_to_gguf.py", "/m/Tiny"]],
  outputs: ["/m/Tiny-GGUF/Tiny-q8_0.gguf"], output_bytes: 1200000000, disk_needed: 1200000000, disk_free: 90000000000,
  seconds: 240, measured_speed: false, parameters: 1100000000, source_bytes: 2200000000, source_dtype: "BF16",
  problems: __PROBLEMS__, notes: [], ollama_name: null };
const client = fakeClient({ "/api/models/folders/plan": PLAN, "/api/models/folders/convert": { id: "j1", state: "waiting" } });
const { renderPlan } = await import("__JS__/components/model_sources_plan.js");
const box = new FakeNode("div");
const started = [];
await renderPlan(box, client, "Tiny", { types: { gguf: ["f16", "q8_0"], ollama: ["q8_0"] }, type: "q8_0",
  onStarted: (job) => started.push(job.id) });
const go = buttonsNamed(box, "Convert now")[0];
const before = go.disabled === true || "disabled" in go.attrs;
const consent = walk(box).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
consent.checked = true; await consent.dispatch("change");
const after = go.disabled;
if (!after) { await go.click(); await tick(); }
"""


@needs_node
def test_the_plan_needs_the_consent_and_sends_its_token():
    out = run_node(PLAN.replace("__PROBLEMS__", "[]") + """
console.log(JSON.stringify({ before, after, started, text: box.textContent,
  posts: client.calls.filter((c) => c.method === "POST"), plan: client.calls[0].path }));
""")
    assert out["before"] is True and out["after"] is False and out["started"] == ["j1"]
    assert out["plan"] == "/api/models/folders/plan?folder=Tiny&route=gguf&type=q8_0"
    assert out["posts"] == [{"path": "/api/models/folders/convert", "method": "POST", "body": {
        "folder": "Tiny", "route": "gguf", "type": "q8_0", "token": "tok123", "consent": True}}]
    assert "Output: /m/Tiny-GGUF/Tiny-q8_0.gguf" in out["text"] and "about 4 min" in out["text"]
    assert "The source folder is never written." in out["text"] and "not measured on this computer yet" in out["text"]


@needs_node
def test_a_plan_with_problems_never_runs():
    out = run_node(PLAN.replace("__PROBLEMS__", '[{ text: "The ollama command was not found", key: "The ollama command was not found", params: {} }]') + """
console.log(JSON.stringify({ before, after, posts: client.calls.filter((c) => c.method === "POST").length, text: box.textContent }));
""")
    assert out["before"] is True and out["after"] is True and out["posts"] == 0
    assert "The ollama command was not found" in out["text"]


@needs_node
def test_model_folders_section_shows_mlx_tools_and_serves_a_converted_gguf():
    out = run_node("""
globalThis.fetch = async () => ({ ok: false, status: 503, statusText: "no stream here" });
const VIEW = { models_dir: "/m", listed_in_menu: false, default_type: "q8_0", types: { gguf: ["q8_0"], ollama: ["q8_0"] },
  tools: { converter: null, python: null, quantize: "/q", quantize_types: ["Q4_K_M"], ollama: "/bin/ollama" },
  mlx: { available: false, python: null, reason: { text: "Not available here: MLX runs only on macOS with Apple silicon",
    key: "Not available here: MLX runs only on macOS with Apple silicon", params: {} } },
  folders: [{ name: "Tiny", architecture: "LlamaForCausalLM", parameters: 1100000000, dtype: "BF16", weights_bytes: 2200000000,
    chat: true, mlx_quantized: false, converted: ["/m/Tiny-GGUF/Tiny-q8_0.gguf"], problem: null },
    { name: "Voice", architecture: "TtsModel", parameters: 1, dtype: "F32", weights_bytes: 10, chat: false, converted: [],
      problem: { text: "Not a chat model (TtsModel)", key: "Not a chat model ({architecture})", params: { architecture: "TtsModel" } } }],
  jobs: [{ id: "j1", folder: "Tiny", type: "q8_0", state: "failed", percent: 40, status: "", error: "x ended",
    left_partial: "/m/Tiny-GGUF/Tiny-q8_0.gguf.partial" }] };
const client = fakeClient({ "/api/models/folders/serve": { name: "tiny-q8_0", written: true }, "/api/models/folders": VIEW });
const { renderModelFolders } = await import("__JS__/components/model_sources_folders.js");
const box = new FakeNode("details");
await renderModelFolders(box, client);
await buttonsNamed(box, "Serve with llama-server")[0].click(); await tick();
console.log(JSON.stringify({ text: box.textContent, toast: toasts.textContent, convert: buttonsNamed(box, "Convert once...").length,
  posts: client.calls.filter((c) => c.method === "POST") }));
""")
    assert "MLX: Not available here: MLX runs only on macOS with Apple silicon" in out["text"]
    assert "converter: not found" in out["text"] and "Not a chat model (TtsModel)" in out["text"]
    assert "The partial file stays at /m/Tiny-GGUF/Tiny-q8_0.gguf.partial" in out["text"]
    assert out["convert"] == 0                                            # already converted; the other is no chat model
    assert out["posts"] == [{"path": "/api/models/folders/serve", "method": "POST",
                             "body": {"gguf": "/m/Tiny-GGUF/Tiny-q8_0.gguf"}}]
    assert "it is served after a restart" in out["toast"]
