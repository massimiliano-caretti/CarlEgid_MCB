"""
UNS-7: the Training page's export dialog (interface/js/components/training_export.js) in node with the fake DOM and
engine client of test_artifacts_interface.py: the source picker lists the final adapter, latest, best and every
checkpoint with its step and losses; the quantisation offers what the engine lists; "Run the export" plans first and
shows that plan in its confirmation, and runs only after it, sending only the choices made; without the engine's
list the four types of before stay. Every control of before is still there.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node, run_node

SETUP = r"""
const CHECKPOINTS = { operation: "checkpoints", handle: "qwen-1", best: "checkpoint-100", best_reason: "",
  checkpoints: [{ name: "checkpoint-50", step: 50, train_loss: 1.5, eval_loss: null, size_mb: 30.2 },
                { name: "checkpoint-100", step: 100, train_loss: 1.1, eval_loss: 0.9, size_mb: 30.2 },
                { name: "final", step: 120, train_loss: 1.0, eval_loss: 0.95, size_mb: 10.1 }],
  export: { quantize: ["Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "IQ4_XS"], imatrix: true, imatrix_types: ["Q4_K_M", "IQ4_XS"], imatrix_missing: [] } };
const PLAN = { operation: "export", route: "merged", name: "toy", modelfile: "FROM ./model-IQ4_XS-imatrix.gguf\n",
  commands: ["merge", "convert", "imatrix", "quantize", "ollama create"], disk_mb: 4096, ram_mb: 2048, ran: false,
  checkpoint: { name: "checkpoint-100", step: 100 }, imatrix: { reused: false, seconds_estimate: 600, ngl: 20, threads: 6 } };
const named = (root, name) => walk(root).find((n) => n.attrs.name === name);
"""


@needs_node
def test_the_picker_the_plan_preview_and_a_run_after_the_confirmation():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/training/runs/qwen-1/checkpoints": CHECKPOINTS,
  "/api/training/runs/qwen-1/export": (path, options) => ({ ...PLAN, ran: Boolean(options.body.run) }) });
const { openExport } = await import("__JS__/components/training_export.js");
openExport(client, { handle: "qwen-1" });
await tick(); await tick();
const dialog = layer.lastElementChild;
const source = named(dialog, "checkpoint"), quantize = named(dialog, "quantize"), route = named(dialog, "route");
const sources = source.children.map((n) => [n.value, n.textContent]);
const types = quantize.children.map((n) => n.value);
route.value = "merged"; await route.dispatch("change");
source.value = "best"; quantize.value = "IQ4_XS";
const matrix = named(dialog, "imatrix"); matrix.checked = true; await matrix.dispatch("change");
const labels = walk(dialog).filter((n) => n.className.includes("training-field-label")).map((n) => n.textContent);
const buttons = walk(dialog).filter((n) => n.tagName === "button").map((n) => n.textContent);
buttonsNamed(dialog, "Run the export")[0].click(); await tick(); await tick();
const confirm = layer.lastElementChild;
const asked = confirm.textContent;
const beforeConfirm = client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body);
buttonsNamed(confirm, "Run").at(-1).click(); await tick(); await tick(); await tick();
const sent = client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body);
console.log(JSON.stringify({ sources, types, labels, buttons, asked, beforeConfirm, sent,
  shown: walk(dialog).find((n) => n.className.includes("training-export-out")).textContent }));
""")
    assert [value for value, _ in out["sources"]] == ["", "latest", "best", "checkpoint-100", "checkpoint-50"]
    assert "step 120" in out["sources"][0][1] and "eval loss 0.9000" in out["sources"][3][1]
    assert out["types"] == ["", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0", "IQ4_XS"]
    assert {"Source", "Route", "Ollama base", "Name", "Quantisation", "Importance matrix (imatrix)",
            "Calibration text", "Calibration file"} <= set(out["labels"])
    assert {"Close", "Plan the export", "Run the export"} <= set(out["buttons"])
    assert "From checkpoint-100 (step 100)" in out["asked"] and "about 10 min, 20 layers on the GPU" in out["asked"]
    planned = {"route": "merged", "ollama_base": None, "name": None, "quantize": "IQ4_XS", "checkpoint": "best",
               "imatrix": True, "calibration": None}
    assert out["beforeConfirm"] == [{**planned, "run": False, "confirm": False}]       # planned, not run, before the OK
    assert out["sent"][-1] == {**planned, "run": True, "confirm": True}
    assert "Importance matrix: about 10 min" in out["shown"]


@needs_node
def test_without_the_engines_list_the_choices_of_before_stay():
    out = run_node(SETUP + """
const client = fakeClient({ "/api/training/runs/old/checkpoints": () => { throw new Error("404 Not Found"); },
  "/api/training/runs/old/export": PLAN });
const { openExport } = await import("__JS__/components/training_export.js");
openExport(client, { handle: "old" });
await tick(); await tick();
const dialog = layer.lastElementChild;
named(dialog, "route").value = "adapter";
await buttonsNamed(dialog, "Plan the export")[0].click(); await tick();
console.log(JSON.stringify({ types: named(dialog, "quantize").children.map((n) => n.value),
  sources: named(dialog, "checkpoint").children.map((n) => n.value), matrixOff: named(dialog, "imatrix").disabled,
  sent: client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body) }));
""")
    assert out["types"] == ["", "Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"] and out["sources"] == [""]
    assert out["matrixOff"] is True
    assert out["sent"] == [{"route": "adapter", "ollama_base": None, "name": None, "quantize": None, "checkpoint": None,
                            "imatrix": False, "calibration": None, "run": False, "confirm": False}]


@needs_node
def test_the_nvfp4_route_turns_the_ollama_choices_off_and_says_so():
    """FEAT-16: route nvfp4 sends no Ollama base, name or GGUF choice; the plan and the confirmation name the folder."""
    out = run_node(SETUP + """
const NVFP4 = { operation: "export", route: "nvfp4", name: "x", modelfile: "", commands: ["merge", "nvfp4"],
  outputs: { nvfp4: "/runs/qwen-1/export/nvfp4" }, disk_mb: 2048, ram_mb: 3072, ran: false };
const client = fakeClient({ "/api/training/runs/qwen-1/checkpoints": CHECKPOINTS,
  "/api/training/runs/qwen-1/export": (path, options) => ({ ...NVFP4, ran: Boolean(options.body.run) }) });
const { openExport } = await import("__JS__/components/training_export.js");
openExport(client, { handle: "qwen-1" });
await tick(); await tick();
const dialog = layer.lastElementChild;
const route = named(dialog, "route");
const routes = route.children.map((n) => n.value);
const inputs = walk(dialog).filter((n) => n.tagName === "input" && n.attrs.type !== "checkbox");
inputs.forEach((n) => { n.value = "typed"; });
named(dialog, "quantize").value = "Q4_K_M";
route.value = "nvfp4"; await route.dispatch("change");
const off = { base: inputs[0].disabled, name: inputs[1].disabled, quantize: named(dialog, "quantize").disabled,
  matrix: named(dialog, "imatrix").disabled };
buttonsNamed(dialog, "Run the export")[0].click(); await tick(); await tick();
const asked = layer.lastElementChild.textContent;
buttonsNamed(layer.lastElementChild, "Run").at(-1).click(); await tick(); await tick(); await tick();
console.log(JSON.stringify({ routes, off, asked, sent: client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body),
  shown: walk(dialog).find((n) => n.className.includes("training-export-out")).textContent }));
""")
    assert out["routes"] == ["adapter", "merged", "nvfp4"]
    assert out["off"] == {"base": True, "name": True, "quantize": True, "matrix": True}
    assert "NVFP4 folder for vLLM" in out["asked"] and "folder /runs/qwen-1/export/nvfp4" in out["asked"]
    assert out["sent"][-1] == {"route": "nvfp4", "ollama_base": None, "name": None, "quantize": None, "checkpoint": None,
                               "imatrix": False, "calibration": None, "run": True, "confirm": True}
    assert "Route: nvfp4, folder /runs/qwen-1/export/nvfp4" in out["shown"]
