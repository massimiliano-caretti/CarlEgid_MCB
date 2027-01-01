"""
UNS-17: the llama.cpp switches (interface/js/components/llamacpp_switches*.js) in node with the fake DOM and engine
client of test_artifacts_interface.py: a switch this llama-server lacks is shown disabled with its reason (never
hidden), a save sends only the changed values, the guarded restart is a POST the owner presses, and nothing of the
page loads at start-up (the index's static module graph, the start-up catalog).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
STATE = r"""
const STATE = { binary: "/opt/llama-server", version: "b12359", settings_file: "/cfg/settings.local.yaml",
  switches: [
    { key: "mmap", value: "auto", running: "auto", default: "auto", supported: true, flag: "--load-mode", values: ["auto", "on", "off"] },
    { key: "mlock", value: false, running: false, default: false, supported: true, flag: "--load-mode" },
    { key: "cache_ram_mb", value: "auto", running: "auto", default: "auto", supported: false, flag: "--cache-ram" },
    { key: "ctx_checkpoints", value: "auto", running: "auto", default: "auto", supported: true, flag: "--ctx-checkpoints" },
    { key: "save_slot_on_restart", value: true, running: true, default: true, supported: true, flag: "--slot-save-path" },
    { key: "vision", value: true, running: true, default: true, supported: true, flag: "--mmproj" },
    { key: "mmproj_offload", value: true, running: true, default: true, supported: true, flag: "--no-mmproj-offload" }],
  added: [], extra_args: ["--mlock"], overlap: [], pending: ["mlock"],
  draft_types: [{ value: "draft-mtp", supported: true }, { value: "draft-dflash", supported: true }, { value: "draft-eagle3", supported: false }],
  adapters_supported: true, vision_supported: true,
  local_models: [{ name: "big:27b", gguf: "/m/big.gguf", readable: true, running: false, gpu_layers: null,
    values: { n_gpu_layers: "auto", context: 65536, draft_type: "draft-mtp", default_adapter: "a", mmproj: "" },
    pending: [], adapters: ["a", "b"], draft_path: "/m/mtp.gguf", projectors: ["/m/mmproj-big.gguf"] }],
  restart: { state: "" } };
const saved = (path, options) => ({ ...STATE, written: Object.keys(options.body.switches), backup: "/d/settings_backups/x" });
"""


@needs_node
def test_a_missing_option_is_disabled_and_a_save_sends_only_the_changes():
    out = run_node(STATE + """
const client = fakeClient({ "/api/llamacpp/switches": (path, options) => (options.method === "PUT" ? saved(path, options) : STATE),
  "/api/system/restart-when-idle": { state: "waiting", waiting_for: ["a chat turn is running (c1)"] } });
const { renderLlamaCppSwitches } = await import("__JS__/components/llamacpp_switches.js");
const box = new FakeNode("details");
await renderLlamaCppSwitches(box, client);
const selects = walk(box).filter((n) => n.tagName === "select");
const cache = selects[1];                                     // mmap, cache, then the model's selects
const boxes = walk(box).filter((n) => n.tagName === "input" && n.attrs.type === "checkbox");
const mlock = boxes[0];
mlock.checked = true; await mlock.dispatch("change");
const mmap = selects[0]; mmap.value = "off"; await mmap.dispatch("change");
const draft = selects.find((s) => s.children.some((o) => o.value === "draft-mtp"));
draft.value = "none"; await draft.dispatch("change");
const eagle = draft.children.find((o) => o.value === "draft-eagle3");
await buttonsNamed(box, "Save")[0].click(); await tick();
await buttonsNamed(box, "Restart when nobody chats or sleeps")[0].click(); await tick();
console.log(JSON.stringify({ cacheDisabled: cache.disabled === true, text: box.textContent,
  eagleDisabled: eagle.disabled === true, calls: client.calls }));
""")
    assert out["cacheDisabled"] and out["eagleDisabled"]
    assert "This llama-server has no --cache-ram option" in out["text"] and "applies after a restart" in out["text"]
    assert "Hand-written llamacpp.extra_args, still passed last: --mlock" in out["text"]
    put = [c for c in out["calls"] if c["method"] == "PUT"]
    assert put == [{"path": "/api/llamacpp/switches", "method": "PUT",
                    "body": {"switches": {"mlock": True, "mmap": "off"}, "models": {"big:27b": {"draft_type": "none"}}}}]
    assert [c["path"] for c in out["calls"]] == ["/api/llamacpp/switches", "/api/llamacpp/switches",
                                                 "/api/system/restart-when-idle"]
    assert out["calls"][-1]["method"] == "POST"


def test_nothing_of_the_page_loads_at_start_up():
    import importlib.util

    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "llamacpp_switches" in name]
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "llamacpp" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)
    settings = (ROOT / "interface" / "js" / "components" / "llamacpp_settings.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./llamacpp_switches\.js"\)', settings)          # loaded on demand only
