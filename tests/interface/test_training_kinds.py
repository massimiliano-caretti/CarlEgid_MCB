"""
UNS-28: the kind of run on the Training page (interface/js/components/training_kinds.js, training_form.js) in node
with the fake DOM and engine client of test_artifacts_interface.py: the page opens on LoRA (the page of before), vision
(FEAT-10: a LoRA) and image (FEAT-15) are listed; an embedding run offers the embedding folders, hides the LoRA-only fields and never
sends them; a voice run sends its consent, name and language; the plan of a kind is shown with its own facts; a voice
goes to the voices store only after the page's confirmation; an embedding export shows the retrieval before / after.
"""

from __future__ import annotations

from tests.interface.test_artifacts_interface import needs_node
from tests.interface.test_training_page import run_page

KINDS = r"""
CATALOG.kinds = [{ id: "lora" },
  { id: "embedding", models: [{ path: "/m/minilm", name: "minilm", model_type: "bert", size_gb: 0.1 }],
    carlegid_model: { name: "bge-m3", repo: "BAAI/bge-m3" } },
  { id: "voice", engines: [{ id: "piper", trainable: true, why: "" }, { id: "kokoro", trainable: false, why: "x" }],
    checkpoints: [{ path: "/v/paola.ckpt", name: "base/paola.ckpt", size_mb: 800 }],
    datasets: [{ path: "/r/mine", name: "mine", clips: 40 }], consents: ["own", "given"] },
  { id: "vision", as: "lora" }];
CATALOG.fields.push({ name: "lora_dropout", kind: "number", summary: "Dropout", default: "0.05" });
const STATE = { runs: [], active: "", queue: [] };
const options = (root, id) => walk(root).filter((n) => n.tagName === "datalist" && n.id === id).flatMap((n) => n.children.map((o) => o.attrs.value ?? o.value));
const choose = async (root, kind) => { const select = inputNamed(root, "kind"); select.value = kind; await select.dispatch("change"); };
const rowOf = (root, name) => { let node = inputNamed(root, name); while (node && !String(node.className).includes("training-field")) node = node.parentNode; return node; };
"""


@needs_node
def test_an_embedding_run_offers_its_models_and_never_sends_the_lora_fields():
    out = run_page(KINDS + """
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": STATE,
  "/api/training/start": { started: { handle: "minilm-1" } } });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
const kindOptions = inputNamed(root, "kind").children.map((o) => [o.attrs.value ?? o.value, "disabled" in o.attrs]);
const loraModels = options(root, "training-models");
inputNamed(root, "rank").value = "32"; inputNamed(root, "lora_dropout").value = "0.1";
await choose(root, "embedding");
const embeddingModels = options(root, "training-models");
const hidden = { rank: rowOf(root, "rank").hidden, dropout: rowOf(root, "lora_dropout").hidden, epochs: rowOf(root, "epochs").hidden,
  learning_rate: rowOf(root, "learning_rate").hidden };
const text = walk(root).map((n) => n._text).join(" ");
inputNamed(root, "base_model").value = "/m/minilm"; inputNamed(root, "data").value = "/d/set"; inputNamed(root, "epochs").value = "1";
buttonsNamed(root, "Start")[0].click(); await tick();
await buttonsNamed(layer.lastElementChild, "Start").at(-1).click(); await tick(); await tick();
const sent = client.calls.filter((c) => c.path === "/api/training/start").map((c) => c.body);
page.close();
console.log(JSON.stringify({ kindOptions, loraModels, embeddingModels, hidden, sent,
  notes: text.includes("never made CarlEgid's embedding model by itself") && text.includes("BAAI/bge-m3") && !text.includes("on hold") }));
""")
    assert out["kindOptions"] == [["lora", False], ["embedding", False], ["voice", False], ["image", True],
                                  ["vision", False]]     # FEAT-15: not in this fake catalogue; FEAT-10: a LoRA
    assert out["loraModels"] == ["/m/qwen"] and out["embeddingModels"] == ["/m/minilm"]
    assert out["hidden"] == {"rank": True, "dropout": True, "epochs": False, "learning_rate": False}
    assert out["sent"] == [{"args": {"base_model": "/m/minilm", "data": "/d/set", "epochs": 1, "kind": "embedding"},
                            "confirm": True}]
    assert out["notes"]


@needs_node
def test_a_voice_run_sends_its_consent_and_its_plan_is_shown():
    out = run_page(KINDS + """
const PLAN = { operation: "plan", kind: "voice", plan: { kind: "voice", ok: false, reason: "a voice is trained only with a declaration of consent",
  method: "vits_finetune", device: "cuda", dtype: "fp32", batch_size: 16, epochs: 300, estimated_mb: 6300, budget_mb: 7000, notes: ["n1"],
  install: [], consent: "" }, dataset: { clips: 40, total_s: 1800 } };
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": STATE, "/api/training/plan": PLAN });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
await choose(root, "voice");
const voiceModels = options(root, "training-models"), voiceData = options(root, "training-datasets");
inputNamed(root, "base_model").value = "/v/paola.ckpt"; inputNamed(root, "data").value = "/r/mine";
inputNamed(root, "consent").value = "own"; inputNamed(root, "voice_name").value = "mine"; inputNamed(root, "voice_language").value = "it";
await buttonsNamed(root, "Check the plan")[0].click(); await tick(); await tick();
const sent = client.calls.filter((c) => c.path === "/api/training/plan").map((c) => c.body.args);
const text = walk(root).map((n) => n._text).join(" ");
page.close();
console.log(JSON.stringify({ voiceModels, voiceData, sent, refused: text.includes("It cannot run: a voice is trained only"),
  clips: text.includes("40 clips, 30 min of speech"), engines: text.includes("Piper: can be trained here") && text.includes("Kokoro: its training code is not published") }));
""")
    assert out["voiceModels"] == ["/v/paola.ckpt"] and out["voiceData"] == ["/r/mine"]
    assert out["sent"] == [{"base_model": "/v/paola.ckpt", "data": "/r/mine", "kind": "voice", "consent": "own",
                            "voice_name": "mine", "voice_language": "it"}]
    assert out["refused"] and out["clips"] and out["engines"]


@needs_node
def test_a_voice_is_stored_only_after_the_confirmation_and_an_embedding_shows_its_measure():
    out = run_page(KINDS + """
const exports = { "voice-1": { operation: "export", route: "voice_store", name: "mine", target: "/data/voices/trained/mine.onnx",
  choose: "speech.tts_voices: {mine: /data/voices/trained/mine.onnx}", ran: false, commands: [] },
  "emb-1": { operation: "export", route: "embedding", name: "emb", model_dir: "/runs/emb-1/model", commands: [], ran: false,
  retrieval: { before: { queries: 80, "ndcg@10": 0.5 }, after: { queries: 80, "ndcg@10": 0.6 }, delta: { "ndcg@10": 0.1 } },
  adoption: { allowed: false } } };
const runs = [{ handle: "voice-1", kind: "voice", status: "finished", checkpoints: [] }, { handle: "emb-1", kind: "embedding", status: "finished", checkpoints: [] }];
const client = fakeClient({ "/api/training/catalog": CATALOG, "/api/training/state": { runs, active: "", queue: [] },
  "/api/training/runs/": (path) => exports[path.split("/")[4]] });
const { openTrainingPage } = await import("__JS__/components/training_page.js");
const page = await openTrainingPage(client, { pollMs: 10 });
await tick(); await tick();
const root = document.getElementById("training-page") || walk(document.body).find((n) => n.className.includes("training-page"));
const badges = walk(root).filter((n) => n.className === "training-run-kind").map((n) => n._text);
await buttonsNamed(root, "Export")[0].click(); await tick(); await tick();
const dialog = layer.lastElementChild;
const planned = client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body);
buttonsNamed(dialog, "Put it into the voices store")[0].click(); await tick();
const beforeConfirm = client.calls.filter((c) => c.path.endsWith("/export")).length;
await buttonsNamed(layer.lastElementChild, "Store").at(-1).click(); await tick(); await tick();
const stored = client.calls.filter((c) => c.path.endsWith("/export")).map((c) => c.body);
await buttonsNamed(root, "Export")[1].click(); await tick(); await tick();
const table = walk(layer.lastElementChild).filter((n) => n.tagName === "td").map((n) => n._text);
page.close();
console.log(JSON.stringify({ badges, planned, beforeConfirm, stored, table }));
""")
    assert out["badges"] == ["Voice (text to speech)", "Embedding model (retrieval)"]
    assert out["planned"] == [{}] and out["beforeConfirm"] == 1
    assert out["stored"] == [{}, {"run": True, "confirm": True}]
    assert "0.5000" in out["table"] and "0.6000" in out["table"] and "0.1000" in out["table"]
