"""
Settings > Models and engines (interface/js/components/models_engines_settings.js) in node with the fake DOM
and engine client of test_artifacts_interface.py: nothing of it loads at start-up (imported when its section first
opens, its strings in its own page catalog); one GET draws a row per task in the engine's order with the licence
warning on the audio separation only; a choice is one PUT of {key, value}; the chat models' engine is the selector's
per-model preference (PUT /api/models/{model}/engine, the chat bar's), disabled with the reason while the selector is
off, its unavailable engines disabled once their options are read; a measured proposal is shown with Accept /
Dismiss (a proposal back also says the engine accepted earlier is slower now, a twin's that it is another file of
the model and whether it reads pictures), and an engine without the proposal routes (404) shows none and no error;
a coding model the coding bench measured better (the page's coding_proposal) is shown on the coding row only, with
both models' numbers, and its Accept / Dismiss are one POST each.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js" / "components"

PAGE_SETUP = r"""
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const CHOICE = (key, value, options, extra = {}) => ({ key, value, options, auto: value === "auto", editable: true, reason: "", model: "", ...extra });
const ROW = (task, fields = {}) => ({ task, model: "", also: [], engine: "", choices: [], installed: null, in_use: null,
  measured: null, detail: "", licence: false, available: true, ...fields });
const PAGE = (selector) => ({ selector, calibrated: false, tasks: [
  ROW("chat", { model: "qwen3.5:4b", engine: "Ollama", installed: true, measured: false,
    choices: [CHOICE("engine", "auto", ["auto", "ollama", "llamacpp", "colibri", "vllm", "strata"],
      { model: "qwen3.5:4b", editable: selector, reason: selector ? "" : "selector_off" })] }),
  ROW("coding", { model: "qwen3.5:9b", engine: "Ollama", in_use: true,
    choices: [CHOICE("engine", "auto", ["auto", "ollama", "llamacpp", "colibri", "vllm", "strata"],
      { model: "qwen3.5:9b", editable: selector, reason: selector ? "" : "selector_off" })] }),
  ROW("vision", { model: "qwen3.5:4b", also: ["qwen3-vl:8b"], engine: "Ollama" }),
  ROW("embedding", { model: "bge-m3", engine: "Ollama" }),
  ROW("reranker", { detail: "checking", choices: [CHOICE("knowledge.reranker", "auto", ["auto", "llamacpp", "local", "ollama", "off"])] }),
  ROW("pdf", { engine: "pypdf", choices: [CHOICE("knowledge.pdf_extractor", "auto", ["auto", "pypdf", "pdftotext", "docling", "granite_docling"]),
    CHOICE("knowledge.ocr", "auto", ["auto", "tesseract", "vision", "granite_docling", "off"]), CHOICE("knowledge.granite_docling", false, [true, false])] }),
  ROW("transcription", { model: "small", engine: "faster-whisper", choices: [CHOICE("speech.stt_parakeet", "off", ["off", "fast", "accurate", "both"])] }),
  ROW("voice", { model: "paola", engine: "Piper" }),
  ROW("separation", { licence: true, engine: "audio-separator", choices: [CHOICE("audio.separation_device", "auto", ["auto", "cpu", "cuda"])] }),
  ROW("image", { available: false }), ROW("video", { available: false }),
  ROW("music", { model: "ace_step_v1_3.5b.safetensors", engine: "ComfyUI",
    choices: [CHOICE("comfyui.music_generator", "ace_step_v1", ["ace_step_v1", "ace_step_15"], { installed: ["ace_step_v1"] })] })] });
const missing = () => { const error = new Error("Not Found"); error.status = 404; throw error; };
const text = (root) => walk(root).map((n) => n._text || "").join(" ");
const rowOf = (root, task) => walk(root).find((n) => n.className.includes("models-engines-row") && n.attrs["data-task"] === task);
const selects = (root) => walk(root).filter((n) => n.tagName === "select");
const flag = (n, name) => Boolean(n[name]) || name in n.attrs;
const { renderModelsAndEngines } = await import("__JS__/components/models_engines_settings.js");
"""


def run_page(script: str) -> dict:
    return run_node(PAGE_SETUP + script)


def test_nothing_loads_at_start_up():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    graph = server.module_graph(ROOT / "interface", "js/main.js")
    assert not [name for name in graph if "models_engines" in name]
    settings = (JS / "llamacpp_settings.js").read_text(encoding="utf-8")
    assert 'import("./models_engines_settings.js")' in settings and 'from "./models_engines' not in settings
    assert 'el("h3", { text: t("Models and engines") })' in settings          # its own heading of Settings
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "models_engines" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up) and "Models and engines" in start_up


@needs_node
def test_one_get_draws_every_task_and_a_choice_is_one_put():
    out = run_page("""
const client = fakeClient({ "/api/engines/proposals": missing,
  "/api/models-and-engines": (path, options) => (options.method === "PUT" ? { ...PAGE(false), written: options.body.key, backup: null } : PAGE(false)) });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const first = client.calls.map((c) => `${c.method} ${c.path}`);
const tasks = walk(box).filter((n) => n.className.includes("models-engines-row")).map((n) => n.attrs["data-task"]);
const licences = walk(box).filter((n) => n.className.includes("models-engines-licence")).map((n) => n.parentNode.attrs["data-task"]);
const chat = selects(rowOf(box, "chat"))[0];
const pdf = selects(rowOf(box, "pdf"))[0];
pdf.value = "pdftotext";
await pdf.dispatch("change"); await wait(5);
const music = selects(rowOf(box, "music"))[0].children.map((o) => ({ value: o.value, disabled: flag(o, "disabled") }));
const drawn = text(box);
console.log(JSON.stringify({ first, tasks, licences, chatDisabled: flag(chat, "disabled"),
  reason: text(rowOf(box, "chat")).includes("Switch on the engine selector above"), checking: drawn.includes("Still checking"),
  notPart: text(rowOf(box, "image")).includes("Not part of this profile."), proposals: drawn.includes("Measured on this computer:"),
  put: client.calls.filter((c) => c.method === "PUT").map((c) => ({ path: c.path, body: c.body })), music }));
""")
    assert out["first"] == ["GET /api/models-and-engines", "GET /api/engines/proposals"]
    assert out["tasks"] == ["chat", "coding", "vision", "embedding", "reranker", "pdf", "transcription", "voice",
                            "separation", "image", "video", "music"]
    assert out["licences"] == ["separation"]
    assert out["chatDisabled"] and out["reason"] and out["checking"] and out["notPart"]
    assert out["proposals"] is False                            # 404: no proposal, no error
    assert out["put"] == [{"path": "/api/models-and-engines", "body": {"key": "knowledge.pdf_extractor", "value": "pdftotext"}}]
    assert out["music"] == [{"value": "ace_step_v1", "disabled": False}, {"value": "ace_step_15", "disabled": True}]


@needs_node
def test_the_selector_and_the_chat_models_engine():
    out = run_page("""
let selector = false;
const client = fakeClient({ "/api/engines/proposals": { proposals: [] },
  "/api/models/qwen3.5%3A4b/engine": (path, options) => ({ model: "qwen3.5:4b", selector: true, preference: options.body?.engine || "auto", today: "ollama",
    options: [{ engine: "ollama", label: "Ollama", available: true, reason: "" },
              { engine: "vllm", label: "vLLM", available: false, reason: "vLLM serves Hugging Face folders" }] }),
  "/api/models/": { options: [] },
  "/api/models-and-engines": (path, options) => { if (options.method === "PUT") selector = options.body.value; return PAGE(selector); } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const toggle = walk(box).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
toggle.checked = true;
await toggle.dispatch("change"); await wait(5);
const chat = selects(rowOf(box, "chat"))[0];
const vllm = chat.children.find((o) => o.value === "vllm");
chat.value = "ollama";
await chat.dispatch("change"); await wait(5);
console.log(JSON.stringify({ calls: client.calls.map((c) => ({ call: `${c.method} ${c.path}`, body: c.body })),
  enabled: !flag(chat, "disabled"), vllm: { disabled: flag(vllm, "disabled"), title: vllm.title } }));
""")
    calls = out["calls"]
    assert {"call": "PUT /api/models-and-engines", "body": {"key": "engines.selector", "value": True}} in calls
    assert {"call": "GET /api/models/qwen3.5%3A4b/engine", "body": None} in calls          # the options, after drawing
    assert {"call": "PUT /api/models/qwen3.5%3A4b/engine", "body": {"engine": "ollama"}} in calls
    assert out["enabled"] and out["vllm"] == {"disabled": True, "title": "vLLM serves Hugging Face folders"}


@needs_node
def test_a_measured_proposal_is_accepted_or_dismissed():
    out = run_page("""
const client = fakeClient({ "/api/engines/proposals/p1/": { ok: true },
  "/api/engines/proposals": { proposals: [{ id: "p1", model: "qwen3.5:4b", engine: "llamacpp", current: "ollama", detail: "38 vs 31 tokens/s" },
                                          { id: "p2", model: "other:7b", engine: "vllm" }] },
  "/api/models-and-engines": PAGE(true), "/api/models/": { options: [] } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const inChat = text(rowOf(box, "chat"));
const drawn = text(box);
await buttonsNamed(rowOf(box, "chat"), "Accept")[0].click(); await wait(5);
const apart = walk(box).find((n) => n.className.includes("models-engines-proposal") && text(n).includes("other:7b"));
await buttonsNamed(apart, "Dismiss")[0].click(); await wait(5);
console.log(JSON.stringify({ inChat: inChat.includes("llama.cpp is faster than Ollama for qwen3.5:4b") && inChat.includes("38 vs 31 tokens/s"),
  apart: drawn.includes("vLLM is faster for other:7b"),
  posts: client.calls.filter((c) => c.method === "POST").map((c) => c.path) }));
""")
    assert out["inChat"] and out["apart"]
    assert out["posts"] == ["/api/engines/proposals/p1/accept", "/api/engines/proposals/p2/dismiss"]


@needs_node
def test_block_e2s_answer_shows_only_open_proposals_with_their_speeds():
    out = run_page("""
const measured = { llamacpp: { decode_tps: 38.4, ttft_s: 0.3 }, ollama: { decode_tps: 31.2, ttft_s: 0.4 } };
const client = fakeClient({ "/api/engines/proposals": { selector: true, calibration: { enabled: true }, proposals: [
    { id: "p1", model: "qwen3.5:4b", engine: "llamacpp", target: "qwen3.5-4b", today: "ollama", status: "open",
      created_at: 2, gain: { decode_pct: 23 }, measured },
    { id: "p0", model: "old:1b", engine: "llamacpp", target: "old-1b", today: "ollama", status: "dismissed",
      created_at: 1, gain: {}, measured: {} }] },
  "/api/models-and-engines": PAGE(true), "/api/models/": { options: [] } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const drawn = text(box);
console.log(JSON.stringify({ faster: drawn.includes("llama.cpp is faster than Ollama for qwen3.5:4b"),
  speeds: drawn.includes("llama.cpp: 38 tokens/s · Ollama: 31 tokens/s"), decided: drawn.includes("old:1b") }));
""")
    assert out == {"faster": True, "speeds": True, "decided": False}


@needs_node
def test_a_proposal_back_says_the_accepted_engine_is_slower_now():
    out = run_page("""
const measured = { ollama: { decode_tps: 50.2 }, colibri: { decode_tps: 40.1 } };
const client = fakeClient({ "/api/engines/proposals/p2/": { ok: true },
  "/api/engines/proposals": { selector: true, calibration: { enabled: true }, proposals: [
    { id: "p2", model: "qwen3.5:4b", engine: "ollama", target: "qwen3.5:4b", today: "colibri", status: "open",
      replaces: "p1", created_at: 2, gain: { decode_pct: 25 }, measured },
    { id: "p3", model: "qwen3.5:9b", engine: "llamacpp", target: "qwen3.5:9b", today: "ollama", status: "open",
      created_at: 3, gain: {}, measured: {} },
    { id: "p1", model: "qwen3.5:4b", engine: "colibri", target: "Qwen-Q4@colibri", today: "ollama", status: "accepted",
      still_faster: false, created_at: 1, gain: {}, measured }] },
  "/api/models-and-engines": PAGE(true), "/api/models/": { options: [] } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const chat = text(rowOf(box, "chat"));
const drawn = text(box);
await buttonsNamed(rowOf(box, "chat"), "Accept")[0].click(); await wait(5);
console.log(JSON.stringify({ faster: chat.includes("Ollama is faster than colibrì for qwen3.5:4b"),
  slower: chat.includes("You accepted colibrì earlier: measured again, it is slower now."),
  speeds: chat.includes("Ollama: 50 tokens/s · colibrì: 40 tokens/s"),
  once: drawn.split("You accepted").length - 1,
  boxes: walk(box).filter((n) => n.className.includes("models-engines-proposal")).length,
  posts: client.calls.filter((c) => c.method === "POST").map((c) => c.path) }));
""")
    assert out == {"faster": True, "slower": True, "speeds": True, "once": 1, "boxes": 2,
                   "posts": ["/api/engines/proposals/p2/accept"]}


@needs_node
def test_a_coding_model_measured_better_is_proposed_on_the_coding_row():
    out = run_page("""
const SIDE = (model, run, day, passed, wrong, median) => ({ model, run, label: run, measured_at: day, tasks: 28, passed,
  false_done: wrong, median_s: median, peak_vram_mb: 7700, peak_ram_mb: 22000 });
const PROPOSAL = { id: "a46596017d47f611", key: "router.agent_model", model: "qwen3.6-35b-a3b", suite: "v2", tasks: 28,
  only_candidate: 14, only_current: 0, p_value: 0.000061, fit: { where: "split", needed_mb: 19456, gpu_mb: 8192, ram_mb: 57139 },
  current: SIDE("qwen3.5:9b", "20261207_130516", "2026-12-07", 11, 7, 549.5),
  candidate: SIDE("qwen3.6-35b-a3b", "20261208_111516", "2026-12-08", 25, 2, 294.0) };
let answered = false;
const client = fakeClient({ "/api/engines/proposals": missing,
  "/api/models-and-engines/coding-proposal/": (path) => { answered = true;
    return { ...PAGE(false), coding_proposal: null, written: path.endsWith("/accept") ? "router.agent_model" : "", backup: null }; },
  "/api/models-and-engines": () => ({ ...PAGE(false), coding_proposal: answered ? null : PROPOSAL }) });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const coding = text(rowOf(box, "coding"));
const chat = text(rowOf(box, "chat"));
await buttonsNamed(rowOf(box, "coding"), "Accept")[0].click(); await wait(5);
const gone = !walk(box).some((n) => n.className.includes("models-engines-coding-proposal"));
answered = false;
const again = new FakeNode("details");
await renderModelsAndEngines(again, client);
await buttonsNamed(rowOf(again, "coding"), "Dismiss")[0].click(); await wait(5);
console.log(JSON.stringify({ coding, chat: chat.includes("qwen3.6-35b-a3b"), gone,
  posts: client.calls.filter((c) => c.method === "POST").map((c) => c.path) }));
""")
    coding = out["coding"]
    assert "Measured on this computer: qwen3.6-35b-a3b solves more coding tasks than qwen3.5:9b." in coding
    assert "qwen3.6-35b-a3b: 25 of 28 tasks passed, 2 claimed done but failed, median 294 s per task" in coding
    assert "qwen3.5:9b: 11 of 28 tasks passed, 7 claimed done but failed, median 550 s per task" in coding
    assert "Coding bench v2 on the same 28 tasks, measured on 2026-12-07, 2026-12-08." in coding
    assert "Fits this computer: about 19.0 GB needed, 63.8 GB available (GPU and RAM)." in coding
    assert not out["chat"] and out["gone"]                      # on the coding row only; gone once answered
    assert out["posts"] == ["/api/models-and-engines/coding-proposal/a46596017d47f611/accept",
                            "/api/models-and-engines/coding-proposal/a46596017d47f611/dismiss"]


@needs_node
def test_a_twins_proposal_says_it_is_another_file_and_reads_no_pictures():
    out = run_page("""
const twin = { engine: "llamacpp", target: "qwen3.5-9b-mtp", file: "Qwen3.5-9B-Q4_K_M.gguf", quant: "Q4_K_M",
  draft: "draft-mtp", text_only: true };
const client = fakeClient({ "/api/engines/proposals": { selector: true, calibration: { enabled: true }, proposals: [
    { id: "p4", model: "qwen3.5:9b", engine: "llamacpp", target: "qwen3.5-9b-mtp", today: "ollama", status: "open",
      created_at: 4, gain: {}, measured: {}, twin },
    { id: "p5", model: "qwen3.5:4b", engine: "llamacpp", target: "qwen3.5:4b", today: "ollama", status: "open",
      created_at: 3, gain: {}, measured: {} }] },
  "/api/models-and-engines": PAGE(true), "/api/models/": { options: [] } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const drawn = text(box);
console.log(JSON.stringify({ file: drawn.includes("qwen3.5-9b-mtp is another file of the same model "
  + "(Qwen3.5-9B-Q4_K_M.gguf, Q4_K_M: the same quantisation) with a speculative draft: its answers may differ slightly."),
  pictures: drawn.includes("It reads no pictures: a message with attachments stays on Ollama."),
  once: drawn.split("another file").length - 1 }));
""")
    assert out == {"file": True, "pictures": True, "once": 1}


@needs_node
def test_a_strata_packs_proposal_and_option_say_the_answers_differ():
    out = run_page("""
const pack = { engine: "strata", target: "inkling-2-mini-sq-10@strata", file: "Inkling-2-Mini-SQ-10.strata", pack: true,
  note: "Strata reads another file of qwen3.5:4b" };
const client = fakeClient({ "/api/engines/proposals": { selector: true, calibration: { enabled: true }, proposals: [
    { id: "p6", model: "qwen3.5:4b", engine: "strata", target: "inkling-2-mini-sq-10@strata", today: "ollama",
      status: "open", created_at: 4, gain: {}, measured: {}, pack }] },
  "/api/models/qwen3.5%3A4b/engine": { model: "qwen3.5:4b", selector: true, preference: "auto", today: "ollama",
    options: [{ engine: "ollama", label: "Ollama", available: true, reason: "", other_file: "" },
              { engine: "strata", label: "Strata", available: true, reason: "",
                other_file: "Strata reads another file" }] },
  "/api/models-and-engines": PAGE(true), "/api/models/": { options: [] } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
await wait(5);
const chat = selects(rowOf(box, "chat"))[0];
const strata = chat.children.find((o) => o.value === "strata");
const ollama = chat.children.find((o) => o.value === "ollama");
console.log(JSON.stringify({
  note: text(box).includes("inkling-2-mini-sq-10@strata is another file of the same model "
    + "(Inkling-2-Mini-SQ-10.strata), in another quantisation: its answers differ. "
    + "Accepting it changes the quality of the answers, not only their speed."),
  boxed: walk(box).some((n) => n.className.includes("models-engines-pack")),
  strata: { text: strata._text || strata.textContent, title: strata.title, disabled: flag(strata, "disabled") },
  ollama: ollama.title || "" }));
""")
    assert out["note"] and out["boxed"]
    assert out["strata"] == {"text": "Strata (another file of the model)", "title": "Strata reads another file",
                             "disabled": False}
    assert out["ollama"] == ""


@needs_node
def test_the_overview_the_groups_and_the_engines_measured_here_as_bars():
    out = run_page("""
const page = PAGE(true);
page.tasks[0].speeds = { ollama: { decode_tps: 31.2, ttft_s: 0.4, measured_at: 1 },
                         llamacpp: { decode_tps: 38.6, ttft_s: 0.3, measured_at: 1 } };
const client = fakeClient({ "/api/models/": { options: [] }, "/api/models-and-engines": page,
  "/api/engines/proposals": { proposals: [
    { id: "p1", model: "qwen3.5:4b", engine: "llamacpp", current: "ollama" }] } });
const box = new FakeNode("details");
await renderModelsAndEngines(box, client);
const part = (node, name) => walk(node).find((n) => n.className.split(" ").includes(name));
const tiles = walk(box).filter((n) => n.className.includes("me-tile ")).map((n) => text(n).trim());
const groups = walk(box).filter((n) => n.className === "me-group").map((n) => n.attrs["aria-label"]);
const bars = walk(rowOf(box, "chat")).filter((n) => n.className.split(" ")[0] === "me-speed").map((n) => ({
  name: part(n, "me-speed-name")._text, value: part(n, "me-speed-value")._text, start: n.attrs.title,
  width: part(n, "me-speed-bar").attrs.style, now: Boolean(part(n, "me-speed-tag")) }));
console.log(JSON.stringify({ tiles, groups, bars, hero: part(box, "me-hero").attrs["data-on"],
  states: ["chat", "coding", "music", "image"].map((task) => rowOf(box, task).attrs["data-state"]),
  none: !walk(rowOf(box, "coding")).some((n) => n.className === "me-speeds") }));
""")
    assert out["tiles"] == ["10 of 10 tasks ready", "1 in use now", "0 tasks measured on this computer",
                            "1 waiting for your decision"]
    assert out["groups"] == ["Chat, code and vision", "Documents", "Voice and sound", "Creation"]
    assert out["bars"] == [
        {"name": "llama.cpp", "value": "39 tokens/s", "start": "0.3 s to the first word", "width": "width:100%",
         "now": False},
        {"name": "Ollama", "value": "31 tokens/s", "start": "0.4 s to the first word", "width": "width:81%",
         "now": True}]                                          # the engine in use is marked, the fastest bar full
    assert out["hero"] == "true" and out["states"] == ["ready", "active", "known", "off"] and out["none"]
