/**
 * Settings > Models and engines (the owner's page, engine selector block E3a): one card per task (chat,
 * coding, vision, document search, reranker, PDF reading, transcription, voice, audio separation, image / video /
 * music generation) with the model in use, the engine, Automatic or a manual choice, the state (installed / in
 * use / measured) and the engines measured on this computer; the overview and the groups first. Its shapes and
 * stylesheet are models_engines_view.js. Loaded with its translations (i18n/pages/models_engines) the first time the
 * section opens: nothing at start-up, and the engine reads only what its services already know
 * (engine/api/models_engines.py; the measured speeds from the engine calibration, only while the selector is on).
 *
 *   GET  /api/models-and-engines                  the rows
 *   PUT  /api/models-and-engines {key, value}     a choice (written into settings.local.yaml with a backup)
 *   GET  /api/models/{model}/engine               a chat model's engines (available or why not), asked after drawing
 *   PUT  /api/models/{model}/engine {engine}      a chat model's engine: the same choice the chat bar shows
 *   GET  /api/engines/proposals                   an engine measured faster for a model on Automatic (block E2);
 *   POST /api/engines/proposals/{id}/accept       left out without a word when this engine has no such route (404).
 *   POST /api/engines/proposals/{id}/dismiss      A proposal back ("replaces": an accepted one whose engine now
 *                                                 measures slower) also says that the accepted engine is slower now;
 *                                                 a twin's ("twin": another file of the model) says so too, and a
 *                                                 Strata pack's ("pack": another quantisation) says that its answers
 *                                                 differ: a change of quality, not only of speed
 *   POST /api/models-and-engines/coding-proposal/{id}/accept, .../dismiss   the page's coding_proposal: a coding
 *                                                 model the bench measured better here (models_engines_coding.js)
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { clear, el } from "../utils/dom.js";
import { codingProposalBox } from "./models_engines_coding.js";
import { calloutIcon, facts, grouped, loadStyle, rowState, speedBars, statePills, summary, taskIcon } from "./models_engines_view.js";
import { showToast } from "./toast.js";

const BASE = "/api/models-and-engines";
const PROPOSALS = "/api/engines/proposals";
const ENGINE_CHOICE = "engine";
const TASKS = {
  chat: mark("Chat"),
  coding: mark("Coding"),
  vision: mark("Vision (images)"),
  embedding: mark("Document search (embedding)"),
  reranker: mark("Document search: reranker"),
  pdf: mark("PDF reading"),
  transcription: mark("Transcription (speech to text)"),
  voice: mark("Voice (text to speech)"),
  separation: mark("Audio separation"),
  image: mark("Image generation"),
  video: mark("Video generation"),
  music: mark("Music generation"),
};
const CHOICE_LABELS = {
  [ENGINE_CHOICE]: mark("Engine"),
  "knowledge.reranker": mark("Engine"),
  "knowledge.pdf_extractor": mark("Text of the PDF"),
  "knowledge.ocr": mark("Scanned pages (OCR)"),
  "knowledge.granite_docling": mark("Granite-Docling for hard documents (slow on the CPU)"),
  "speech.stt_parakeet": mark("Engine"),
  "audio.separation_device": mark("Device"),
  "comfyui.music_generator": mark("Song generator"),
};
// Values shown as they are: names of programs and models
const NAMES = { ollama: "Ollama", llamacpp: "llama.cpp", colibri: "colibrì", vllm: "vLLM", strata: "Strata", local: "sentence-transformers",
  pypdf: "pypdf", pdftotext: "Poppler pdftotext", docling: "Docling", granite_docling: "Granite-Docling v2",
  tesseract: "Tesseract", cpu: "CPU", cuda: "GPU (CUDA)", ace_step_v1: "ACE-Step v1 3.5B", ace_step_15: "ACE-Step 1.5 turbo" };
const VALUES = { auto: mark("Automatic"), off: mark("Off"), vision: mark("the vision model") };
const PARAKEET = {
  off: mark("faster-whisper (Parakeet off)"),
  fast: mark("Parakeet for the voice input and quick transcriptions"),
  accurate: mark("Parakeet for the accurate transcriptions"),
  both: mark("Parakeet for every transcription"),
};
const REASONS = {
  selector_off: mark("Switch on the engine selector above to choose the engine."),
  feature_off: mark("Not part of this profile."),
  not_configured: mark("Not configured (comfyui.music_model)."),
};
const LICENCE = mark("Licence warning: the separation code is MIT, but the model weights have no clear licence (htdemucs was trained on research-only data; the BS-RoFormer checkpoint publishes none). Use the separated tracks for personal, non-commercial purposes only.");

/** @param {string} key @param {any} value */
function valueLabel(key, value) {
  if (key === "speech.stt_parakeet" && PARAKEET[value]) return t(PARAKEET[value]);
  if (VALUES[value]) return t(VALUES[value]);
  return NAMES[value] || String(value);
}

/** A chat model's engines from GET /api/models/{model}/engine: unavailable ones disabled, with their reason; one that
 * reads another file of the model (a twin, a Strata pack) says so, with what differs. */
async function markEngines(select, model, client) {
  let answer;
  try { answer = await client.request(`/api/models/${encodeURIComponent(model)}/engine`); } catch { return; }
  for (const option of answer.options || []) {
    const node = [...select.children].find((item) => item.value === option.engine);
    if (node && option.available && option.other_file) {
      node.title = option.other_file;
      node.textContent = t("{engine} (another file of the model)", { engine: option.label });
    }
    if (!node || option.available) continue;
    node.disabled = true;
    node.title = option.reason;
    node.textContent = `${option.label} (${t("not available")})`;
  }
}

/** One choice of a row: a checkbox (true / false) or a list; `save` writes it and draws the page again. */
function choiceField(choice, client, save) {
  const label = t(CHOICE_LABELS[choice.key] || "Engine");
  if (typeof choice.value === "boolean") {
    const box = el("input", { type: "checkbox", checked: choice.value, disabled: !choice.editable });
    box.addEventListener("change", () => save(choice, box.checked, () => { box.checked = !box.checked; }));
    return el("label.checkbox-row", {}, [box, label]);
  }
  const installed = choice.installed ? new Set(choice.installed) : null;
  const select = el("select", { disabled: !choice.editable, "aria-label": label }, choice.options.map((value) =>
    el("option", { value, selected: value === choice.value, disabled: Boolean(installed && !installed.has(value) && value !== choice.value),
      text: installed && !installed.has(value) ? `${valueLabel(choice.key, value)} (${t("not installed")})` : valueLabel(choice.key, value) })));
  const before = String(choice.value);
  select.addEventListener("change", () => save(choice, select.value, () => { select.value = before; }));
  if (choice.key === ENGINE_CHOICE && choice.editable && choice.model) markEngines(select, choice.model, client);
  return el("label.form-field", {}, [label, select]);
}

/** A task's card: its icon, title and state first, then its model and engine, the engines measured here, the
 * choices, and what waits for the owner (a measured proposal). The licence warning is a child of the card itself. */
function taskCard(row, client, save, proposals, index) {
  const title = t(TASKS[row.task] || row.task);
  const head = el("header.me-card-head", {}, [taskIcon(row.task), el("h5.me-card-title", { text: title }), statePills(row)]);
  const attributes = { "data-task": row.task, "data-state": rowState(row), "aria-label": title, style: `--i:${index}` };
  if (!row.available) {
    return el("section.models-engines-row.me-card", attributes, [head, el("p.me-note", { text: t("Not part of this profile.") })]);
  }
  const fields = row.choices.map((choice) => choiceField(choice, client, save));
  const reasons = [...new Set(row.choices.filter((choice) => !choice.editable && REASONS[choice.reason]).map((choice) => t(REASONS[choice.reason])))];
  return el("section.models-engines-row.me-card", attributes, [
    head,
    facts(row),
    speedBars(row.speeds, row.engine, NAMES),
    fields.length ? el("div.me-fields", {}, fields) : el("p.me-note", { text: t("Only one engine for this task: nothing to choose.") }),
    ...reasons.map((text) => el("p.me-note", { text })),
    row.detail ? el("p.me-note", { text: row.detail === "checking" ? t("Still checking: open the page again in a moment.") : row.detail }) : null,
    row.licence ? el("p.error-box.models-engines-licence", { text: t(LICENCE) }) : null,
    ...proposals.map((item) => item.element),
  ].filter(Boolean));
}

let proposalsMissing = false;              // this engine answered 404: not asked again while the page lives

/** The proposals of block E2 (null: this engine has none of those routes; nothing is shown). */
async function loadProposals(client) {
  if (proposalsMissing) return null;
  try {
    const answer = await client.request(PROPOSALS);
    const list = Array.isArray(answer) ? answer : answer?.proposals;
    const open = (item) => item && item.id !== undefined && (item.status === undefined || item.status === "open");
    return Array.isArray(list) ? list.filter(open) : [];     // block E2 also lists the accepted and dismissed ones
  } catch (error) {
    if (error?.status === 404) proposalsMissing = true;
    return null;
  }
}

/** "llama.cpp: 38 tokens/s · Ollama: 31 tokens/s" from block E2's measurements ("" when not measured). */
function speeds(proposal, current) {
  const rate = (name) => proposal.measured?.[name]?.decode_tps;
  return [proposal.engine, current].filter((name) => name && Number.isFinite(rate(name)))
    .map((name) => `${NAMES[name] || name}: ${t("{rate} tokens/s", { rate: Math.round(rate(name)) })}`).join(" · ");
}

function proposalBox(proposal, client, redraw) {
  const engine = NAMES[proposal.engine] || proposal.label || proposal.engine || "";
  const current = proposal.current || proposal.today;                    // block E2 calls it "today"
  const text = current
    ? t("Measured on this computer: {engine} is faster than {current} for {model}.", { engine, current: NAMES[current] || current, model: proposal.model || "" })
    : t("Measured on this computer: {engine} is faster for {model}.", { engine, model: proposal.model || "" });
  const act = async (action, button) => {
    button.disabled = true;
    try {
      await client.request(`${PROPOSALS}/${encodeURIComponent(String(proposal.id))}/${action}`, { method: "POST" });
      if (action === "accept") showToast(t("Engine changed for {model}: {engine}", { model: proposal.model || "", engine }));
      await redraw();
    } catch (error) { button.disabled = false; showToast(error.message, { error: true }); }
  };
  const accept = el("button.button.small.primary", { text: t("Accept"), onclick: () => act("accept", accept) });
  const dismiss = el("button.button.small", { text: t("Dismiss"), onclick: () => act("dismiss", dismiss) });
  const detail = proposal.detail || proposal.reason || speeds(proposal, current);
  const bars = speedBars(proposal.measured, current, NAMES, true);     // the speeds drawn: their line for screen readers
  const back = proposal.replaces && current
    ? el("p.muted", { text: t("You accepted {engine} earlier: measured again, it is slower now.", { engine: NAMES[current] || current }) })
    : null;
  return { model: proposal.model || "", element: el("div.models-engines-proposal.me-callout", { role: "group", "aria-label": text }, [
    calloutIcon(), el("p.me-callout-text", { text }), back, twinNote(proposal, current), packNote(proposal),
    bars,
    detail ? el(bars && !proposal.detail && !proposal.reason ? "p.visually-hidden" : "p.me-note", { text: detail }) : null,
    el("div.me-actions", {}, [accept, dismiss])].filter(Boolean)) };
}

/** A twin (llamacpp.local_models same_as): another file of the same model, e.g. with its MTP head (null: none). */
function twinNote(proposal, current) {
  const twin = proposal.twin;
  if (!twin) return null;
  const lines = [t("{target} is another file of the same model ({file}, {quant}: the same quantisation) with a speculative draft: its answers may differ slightly.",
    { target: twin.target || proposal.target || "", file: twin.file || "", quant: twin.quant || "" })];
  if (twin.text_only) lines.push(t("It reads no pictures: a message with attachments stays on {engine}.", { engine: NAMES[current] || current || "" }));
  return el("p.muted", { text: lines.join(" ") });
}

/** A Strata pack (remote_models.strata same_as): another file in another quantisation, other answers (null: none). */
function packNote(proposal) {
  const pack = proposal.pack;
  if (!pack) return null;
  return el("p.error-box.models-engines-pack", { text: t("{target} is another file of the same model ({file}), in another quantisation: its answers differ. Accepting it changes the quality of the answers, not only their speed.",
    { target: pack.target || proposal.target || "", file: pack.file || "" }) });
}

function selectorBox(page, save) {
  const box = el("input", { type: "checkbox", checked: page.selector });
  box.addEventListener("change", () => save({ key: "engines.selector" }, box.checked, () => { box.checked = !box.checked; }));
  return el("div.models-engines-selector.me-hero", { "data-on": String(Boolean(page.selector)) }, [
    el("label.checkbox-row", {}, [box, t("Choose the engine of each chat model (engine selector)")]),
    el("p.muted", { text: !page.selector
      ? t("Off: every chat runs exactly as before. Automatic is today's choice until this computer has been measured. Your choice here is the same one the chat bar shows.")
      : page.calibrated
        ? t("Automatic uses what was measured on this computer. Your choice here is the same one the chat bar shows.")
        : t("On: Automatic is today's choice until this computer has been measured. Your choice here is the same one the chat bar shows.") }),
  ]);
}

/**
 * Renders the page into `box` (the folded section under the heading Settings > Models and engines).
 * @param {HTMLElement} box
 * @param {any} client
 */
export async function renderModelsAndEngines(box, client) {
  loadStyle();
  await loadPageCatalog("models_engines");
  const body = el("div.models-engines");
  box.append(body);
  let busy = false;

  const save = async (choice, value, undo) => {
    if (busy) { undo(); return; }
    busy = true;
    try {
      if (choice.key === ENGINE_CHOICE) {
        await client.request(`/api/models/${encodeURIComponent(choice.model)}/engine`, { method: "PUT", body: { engine: value } });
        draw(await client.request(BASE), await loadProposals(client));
      } else {
        draw(await client.request(BASE, { method: "PUT", body: { key: choice.key, value } }), await loadProposals(client));
      }
      showToast(t("Saved"));
    } catch (error) { undo(); showToast(error.message, { error: true }); }
    busy = false;
  };

  const refresh = async () => {
    try {
      const [page, proposals] = await Promise.all([client.request(BASE), loadProposals(client)]);
      draw(page, proposals);
    } catch (error) { clear(body); body.append(el("p.error-box", { text: error.message })); }
  };

  let drawn = 0;
  function draw(page, proposals) {
    const boxes = (proposals || []).map((proposal) => proposalBox(proposal, client, refresh));
    const placed = new Set();
    const coding = page.coding_proposal
      ? { element: codingProposalBox(page.coding_proposal, client, async (answer) => draw(answer, await loadProposals(client))) } : null;
    const cards = page.tasks.map((row, index) => {
      const mine = boxes.filter((item) => !placed.has(item) && item.model && item.model === row.model && (row.task === "chat" || row.task === "coding"));
      mine.forEach((item) => placed.add(item));
      return { task: row.task, element: taskCard(row, client, save, row.task === "coding" && coding ? [...mine, coding] : mine, index) };
    });
    const rest = boxes.filter((item) => !placed.has(item));
    if (drawn++ === 0) body.classList.add("me-enter");                  // the cards rise in once, not at every save
    else body.classList.remove("me-enter");
    body.replaceChildren(
      el("p.me-intro", { text: t("One card per task: the model in use, the engine that runs it, Automatic or your choice, and its state. Opening this page loads no model.") }),
      summary(page.tasks, boxes.length + (coding ? 1 : 0)),
      selectorBox(page, save),
      ...(rest.length ? [el("section.me-group", { "aria-label": t("Measured on this computer") }, [
        el("div.me-group-head", {}, [el("h4.me-group-title", { text: t("Measured on this computer") })]),
        ...rest.map((item) => item.element)])] : []),
      ...grouped(cards),
      el("div.me-footer", {}, [el("button.button.small", { text: t("Check again"), onclick: refresh })]));
  }

  body.append(el("p.muted", { text: t("Checking...") }));
  await refresh();
}
