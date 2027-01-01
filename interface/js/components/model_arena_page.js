// @ts-check
/**
 * The Model Arena page (UNS-6; the address #/model-arena; docs/MODEL_ARENA.md): one prompt to two local models, side
 * by side, with their measurements and a vote. A full view in place of the chat, like the Training page; owner only.
 * Its module, its stylesheet (css/model_arena_page.css) and its translations (i18n/pages/model_arena) load when it
 * first opens: nothing at start-up. Not the coding Arena (arena_view.js, coding strategies).
 *
 *   Question   the prompt, model A and model B, and the options both share: system prompt, temperature, max tokens,
 *              the reasoning of the models that have it, blind mode (names and numbers hidden until the vote)
 *   Answers    two columns filled by the run's events (throttled by the engine: a few updates a second); Stop ends
 *              the run, and so does leaving the page (the engine then puts the loaded models back)
 *   Vote       A, tie or B once both answered; in blind mode the names and the numbers appear with the vote
 *   Ratings    the leaderboard (model_arena_ratings.js): Bradley-Terry ratings with their 95% interval, fetched
 *              once the page is drawn and after each vote; below the vote gate, the votes still needed
 *   Results    the wins per model pair and per model, from the engine's own small table
 *   Lab        the evaluation lab (model_arena_lab.js, LAB-1): verified solutions per hour, the release gate, the
 *              conquered cases, the offers, the A/B verdicts and the idle runs' switch
 *
 * No polling: one request per action, one stream per run.
 */

import { t, tEngine } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { arenaApi } from "./model_arena_api.js";
import { answerColumn, winsView } from "./model_arena_view.js";
import { ratingsBox } from "./model_arena_ratings.js";
import { labBox } from "./model_arena_lab.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

export const PAGE_ID = "model-arena-page";
export const OPEN_CLASS = "model-arena-page-open";
export const PAGE_HASH = /^#\/model-arena\/?$/;
const STYLE_ID = "model-arena-page-style";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-api-monitor, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";

let active = null;           // the page shown: {close}
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/model_arena_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.model-arena-page#${PAGE_ID}`, { "aria-label": t("Model Arena") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

const eventText = (event) => tEngine(String(event.text || ""), event.text_key, event.text_params);

/** The question form: the prompt, the two models and the shared options. */
function questionForm(catalog) {
  const defaults = catalog.defaults || {};
  const names = (catalog.models || []).map((m) => m.name);
  const picker = (name, chosen) => el("select.arena-input", { name }, names.map((n) => el("option", { value: n, text: n, selected: n === chosen })));
  const fields = {
    prompt: el("textarea.arena-input.arena-prompt", { name: "prompt", rows: 4, placeholder: t("The question both models will answer"),
      maxlength: defaults.prompt_chars }),
    model_a: picker("model_a", names[0]),
    model_b: picker("model_b", names[1] || names[0]),
    system: el("textarea.arena-input", { name: "system", rows: 2, placeholder: t("Optional: the same system prompt for both"),
      maxlength: defaults.system_chars }),
    temperature: el("input.arena-input", { name: "temperature", type: "number", step: "0.1", min: "0", max: String(defaults.temperature_limit ?? 2),
      value: String(defaults.temperature ?? 0.7) }),
    max_tokens: el("input.arena-input", { name: "max_tokens", type: "number", step: "1", min: "1", max: String(defaults.max_tokens_limit ?? 8192),
      value: String(defaults.max_tokens ?? 512) }),
    think: el("input", { name: "think", type: "checkbox" }),
    blind: el("input", { name: "blind", type: "checkbox" }),
  };
  const labelled = (text, input, hint = "") => el("label.arena-field", {}, [el("span.arena-field-label", { text }), input,
    hint ? el("span.arena-field-hint", { text: hint }) : null]);
  const check = (text, input) => el("label.arena-check", {}, [input, el("span", { text })]);
  const element = el("div.arena-form", {}, [
    labelled(t("Prompt"), fields.prompt),
    el("div.arena-pickers", {}, [labelled(t("Model A"), fields.model_a), labelled(t("Model B"), fields.model_b)]),
    el("details.arena-options", {}, [el("summary", { text: t("Options (the same for both)") }),
      labelled(t("System prompt"), fields.system),
      el("div.arena-pickers", {}, [labelled(t("Temperature"), fields.temperature), labelled(t("Max tokens"), fields.max_tokens)]),
      check(t("Let the models reason first (only the ones that can)"), fields.think),
      check(t("Blind: hide the names and the numbers until the vote"), fields.blind)]),
  ]);
  const number = (input) => (String(input.value).trim() === "" ? null : Number(input.value));
  return {
    element,
    values: () => ({ prompt: fields.prompt.value, model_a: fields.model_a.value, model_b: fields.model_b.value,
      system: fields.system.value, temperature: number(fields.temperature), max_tokens: number(fields.max_tokens),
      think: Boolean(fields.think.checked), blind: Boolean(fields.blind.checked) }),
  };
}

/**
 * Opens the page (or keeps the one open).
 * @param {any} client @param {{onClose?: () => void}} [options]
 */
export async function openModelArenaPage(client, { onClose } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("model_arena")]);
  let catalog;
  try { catalog = await arenaApi.catalog(client); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const form = questionForm(catalog);
  const columns = { a: answerColumn("a"), b: answerColumn("b") };
  const status = el("p.arena-status");
  const voteBar = el("div.arena-vote", { hidden: true });
  const winsBox = el("div.arena-wins-box", {}, [winsView(catalog.wins)]);
  const ratings = ratingsBox(client);
  const lab = labBox(client);
  const compare = el("button.button.primary", { type: "button", text: t("Compare") });
  const stop = el("button.button", { type: "button", text: t("Stop"), hidden: true });
  let controller = null;
  let run = null;            // {id, blind, models}

  // ---------------------------------------------------------------- one run
  const onEvent = (event) => {
    const column = columns[event.slot];
    if (event.type === "start") {
      run = { id: event.run_id, blind: event.blind, models: event.models || null };
      columns.a.reset(run.models?.a || t("Model A"));
      columns.b.reset(run.models?.b || t("Model B"));
      status.textContent = event.together ? t("Both models fit in memory: they stay loaded, and answer one after the other")
        : t("One model at a time: the first is unloaded before the second loads");
    } else if (event.type === "phase" && column) column.setState(event.state);
    else if (event.type === "delta" && column) column.append(event.text || "", event.thinking || "");
    else if (event.type === "result" && column) {
      if (event.metrics) column.metrics(event.metrics);
      column.setState(event.metrics?.stopped || event.stopped ? t("Stopped") : t("Done"));
    } else if (event.type === "error") {
      if (column) column.failed(eventText(event)); else status.textContent = eventText(event);
    } else if (event.type === "yielded") status.textContent = t("A chat turn started: the arena stopped to leave the GPU to it");
    else if (event.type === "done") {
      voteBar.hidden = !event.votable;
      if (run) run.id = event.run_id;
    }
  };
  const start = async () => {
    const body = form.values();
    if (!body.prompt.trim()) { fieldError(form.element.querySelector('[name="prompt"]'), t("Write the prompt both models will answer")); return; }
    if (body.model_a === body.model_b) { showToast(t("Choose two different models"), { error: true }); return; }
    controller = new AbortController();
    run = null;
    voteBar.hidden = true;
    compare.disabled = true;
    stop.hidden = false;
    status.textContent = t("Starting...");
    try { await arenaApi.run(client, body, onEvent, controller.signal); } catch (error) {
      if (error?.name !== "AbortError") { status.textContent = error.message; showToast(error.message, { error: true }); }
    } finally {
      controller = null;
      compare.disabled = false;
      stop.hidden = true;
    }
  };
  const vote = async (choice) => {
    if (!run?.id) return;
    try {
      const done = await arenaApi.vote(client, run.id, choice);
      voteBar.hidden = true;
      columns.a.setTitle(done.models.a);
      columns.b.setTitle(done.models.b);
      if (run.blind) { columns.a.metrics(done.metrics?.a); columns.b.metrics(done.metrics?.b); }
      winsBox.replaceChildren(winsView(done.wins));
      ratings.refresh();
      status.textContent = t("Vote recorded");
    } catch (error) { showToast(error.message, { error: true }); }
  };
  compare.addEventListener("click", start);
  stop.addEventListener("click", () => controller?.abort());
  voteBar.replaceChildren(el("span.arena-vote-label", { text: t("Which answer is better?") }),
    el("button.button", { type: "button", text: t("A is better"), onclick: () => vote("a") }),
    el("button.button", { type: "button", text: t("Tie"), onclick: () => vote("tie") }),
    el("button.button", { type: "button", text: t("B is better"), onclick: () => vote("b") }));
  columns.a.reset(t("Model A"));
  columns.b.reset(t("Model B"));

  // ---------------------------------------------------------------- the page
  const section = (title, ...children) => el("section.arena-section", {}, [el("h2.arena-section-title", { text: title }), ...children]);
  root.replaceChildren(el("div.model-arena-inner", {}, [
    el("header.model-arena-header", {}, [
      el("button.arena-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.model-arena-title", { text: t("Model Arena") })]),
    (catalog.models || []).length < 2 ? el("p.arena-empty", { text: t("The arena needs at least two local models") }) : null,
    form.element,
    el("div.arena-buttons", {}, [compare, stop]),
    status,
    el("div.arena-columns", {}, [columns.a.element, columns.b.element]),
    voteBar,
    section(t("Leaderboard"), ratings.element),
    section(t("Results"), winsBox),
    section(t("Evaluation lab"), lab.element),
  ]));
  ratings.refresh();                                      // after the page is drawn: it never delays it
  lab.refresh();
  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    controller?.abort();                                  // the engine stops the run and restores the models
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    onClose?.();
  };
  if (!watchingChats) {                                   // another chat opened from anywhere closes the page
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  root.scrollTop = 0;
  return page;
}
