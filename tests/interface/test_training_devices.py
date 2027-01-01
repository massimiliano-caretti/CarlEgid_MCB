"""
PC-5.2: the Devices section of the Training page (interface/js/components/training_devices.js, training_form.js) in
node with the fake DOM and engine client of test_artifacts_interface.py: with one GPU (the owner's computer) This GPU
is chosen, the other two choices stay visible but cannot be picked and say why, and a plan or a start sends exactly
the arguments of before; with two GPUs, All GPUs with FSDP is sent and the planned layout is shown beside the choice;
with the computers listed, Several computers shows them and the command for the other computers; another kind of run
hides the section and never sends it; a saved configuration brings its choice back.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_training_page import run_page

DEVICES = r"""
const ONE_GPU = { gpus: [{ index: 0, name: "NVIDIA GeForce RTX 4060 Laptop GPU", total_mb: 8188 }], count: 1,
  default: "this_gpu",
  modes: [{ id: "this_gpu", available: true, reason: "" }, { id: "all_gpus", available: false, reason: "one_gpu" },
          { id: "machines", available: false, reason: "no_machines" }], strategy: "auto", strategies: ["ddp", "fsdp"],
  machines: [], problems: [], backend: "nccl" };
const A4000 = { index: 1, name: "NVIDIA RTX A4000", total_mb: 16376 };
const TWO_GPUS = { ...ONE_GPU, count: 2, gpus: [ONE_GPU.gpus[0], A4000],
  modes: [{ id: "this_gpu", available: true, reason: "" }, { id: "all_gpus", available: true, reason: "" },
          { id: "machines", available: true, reason: "" }],
  machines: [{ address: "192.168.1.20", port: 29500, main: true, this: true },
             { address: "192.168.1.21", port: 29500, main: false, this: false }] };
const STATE = { runs: [], active: "", queue: [] };
const radio = (root, value) => walk(root).find((n) => n.attrs.name === "training-devices" && n.value === value);
const card = (root, mode) => walk(root).find((n) => n.attrs["data-mode"] === mode);
const pick = async (root, value) => {
  const input = radio(root, value); input.checked = true; await input.dispatch("change"); };
const pickStrategy = async (root, value) => {
  const input = walk(root).find((n) => n.attrs.name === "training-strategy" && n.value === value);
  input.checked = true; await input.dispatch("change"); };
const fillRun = (root) => {
  inputNamed(root, "base_model").value = "/m/qwen"; inputNamed(root, "data").value = "/d/set"; };
const pageRoot = () => document.getElementById("training-page")
  || walk(document.body).find((n) => n.className.includes("training-page"));
const planned = (args, plan = {}, extra = {}) => ({ operation: "plan",
  plan: { ok: true, method: "lora", device: "cuda", dtype: "bf16", seq_len: 768, batch_size: 8, grad_accum: 1,
          estimated_mb: 5000, budget_mb: 7000, notes: [], install: [], ...plan },
  hardware: {}, limits: {}, report: {}, ...extra });
const sentPlans = (client) => client.calls.filter((c) => c.path === "/api/training/plan").map((c) => c.body.args);
const pageText = (root) => walk(root).map((n) => n._text).join(" | ");
"""


@needs_node
def test_one_gpu_keeps_the_run_of_before_and_says_why_the_others_cannot_be_picked():
    out = run_page(DEVICES + """
CATALOG.devices = ONE_GPU;
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": STATE,
  "/api/training/plan": planned() });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = pageRoot();
fillRun(root);
await buttonsNamed(root, "Check the plan")[0].click(); await tick(); await tick();
const text = pageText(root);
console.log(JSON.stringify({ sent: sentPlans(client), checked: radio(root, "this_gpu").checked,
  disabled: ["this_gpu", "all_gpus", "machines"].map((m) => "disabled" in radio(root, m).attrs),
  unavailable: ["all_gpus", "machines"].map((m) => card(root, m).className.includes("unavailable")),
  found: text.includes("GPUs found: 1") && text.includes("NVIDIA GeForce RTX 4060 Laptop GPU · 8 GB"),
  reasons: text.includes("Only one GPU on this computer") && text.includes("mlresearch.training_machines"),
  plannedShown: !walk(root).find((n) => String(n.className).includes("training-device-planned")).hidden }));
page.close();
""")
    assert out["sent"] == [{"base_model": "/m/qwen", "data": "/d/set"}]          # exactly the arguments of before
    assert out["checked"] and out["disabled"] == [False, True, True] and out["unavailable"] == [True, True]
    assert out["found"] and out["reasons"] and not out["plannedShown"]


@needs_node
def test_all_gpus_with_fsdp_is_sent_and_its_layout_shown_beside_the_choice():
    out = run_page(DEVICES + """
CATALOG.devices = TWO_GPUS;
const PLAN = planned({}, { world_size: 2, devices: [0, 1],
  distributed: { strategy: "fsdp", nodes: 1, nproc_per_node: 2 } });
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": STATE,
  "/api/training/plan": PLAN });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = pageRoot();
fillRun(root);
const strategyHiddenBefore = walk(root).find((n) => n.attrs.role === "radiogroup"
  && n.attrs["aria-label"] === "How the GPUs share the work").hidden;
await pick(root, "all_gpus"); await pickStrategy(root, "fsdp");
await buttonsNamed(root, "Check the plan")[0].click(); await tick(); await tick();
console.log(JSON.stringify({ sent: sentPlans(client), strategyHiddenBefore,
  selected: card(root, "all_gpus").className.includes("selected"),
  summary: pageText(root).includes("Planned: 2 processes on this computer (FSDP)") }));
page.close();
""")
    assert out["sent"] == [{"base_model": "/m/qwen", "data": "/d/set", "devices": "all_gpus", "strategy": "fsdp"}]
    assert out["strategyHiddenBefore"] and out["selected"] and out["summary"]


@needs_node
def test_several_computers_lists_them_and_shows_the_command_for_the_others():
    out = run_page(DEVICES + """
CATALOG.devices = TWO_GPUS;
const PLAN = planned({}, { world_size: 2, devices: [0], distributed: { strategy: "ddp", nodes: 2, node_rank: 0,
  master_addr: "192.168.1.20", master_port: 29500, nproc_per_node: 1, backend: "gloo" } },
  { join: "python scripts/training/train_lora.py --join <the run folder>/plan.json --base-model <b> --data <d>" });
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": STATE,
  "/api/training/plan": PLAN });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = pageRoot();
fillRun(root);
await pick(root, "machines");
await buttonsNamed(root, "Check the plan")[0].click(); await tick(); await tick();
const text = pageText(root);
console.log(JSON.stringify({ sent: sentPlans(client),
  machines: text.includes("192.168.1.20:29500") && text.includes("192.168.1.21:29500"),
  badges: text.includes("Starts the run") && text.includes("This computer"),
  tested: text.includes("Tested here only with processes"),
  summary: text.includes("Planned: 2 processes on 2 computers (DDP), 1 here"),
  command: text.includes("--join <the run folder>/plan.json"), copy: buttonsNamed(root, "Copy").length }));
page.close();
""")
    assert out["sent"] == [{"base_model": "/m/qwen", "data": "/d/set", "devices": "machines"}]
    assert out["machines"] and out["badges"] and out["tested"] and out["summary"] and out["command"]
    assert out["copy"] == 1


@needs_node
def test_another_kind_hides_the_devices_and_a_configuration_brings_its_choice_back():
    out = run_page(DEVICES + """
CATALOG.devices = TWO_GPUS;
CATALOG.kinds = [{ id: "lora" }, { id: "embedding", models: [{ path: "/m/minilm", name: "minilm" }] }];
const SAVED = { args: { base_model: "/m/qwen", data: "/d/set", devices: "all_gpus", strategy: "ddp" } };
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": STATE,
  "/api/training/plan": planned(), "/api/training/config/demo": SAVED });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = pageRoot();
fillRun(root);
await pick(root, "all_gpus");
const select = inputNamed(root, "kind"); select.value = "embedding"; await select.dispatch("change");
const section = walk(root).find((n) => n.tagName === "section" && n.children[0]?._text === "Devices");
const hiddenForEmbedding = section.hidden;
await buttonsNamed(root, "Check the plan")[0].click(); await tick(); await tick();
const loaded = walk(root).find((n) => n.attrs["aria-label"] === "Saved configurations");
loaded.append(new FakeNode("option")); loaded.value = "demo"; await loaded.dispatch("change");
await tick(); await tick();
console.log(JSON.stringify({ hiddenForEmbedding, sent: sentPlans(client), shownAgain: !section.hidden,
  restored: radio(root, "all_gpus").checked }));
page.close();
""")
    assert out["hiddenForEmbedding"] and "devices" not in out["sent"][0]
    assert out["shownAgain"] and out["restored"]
