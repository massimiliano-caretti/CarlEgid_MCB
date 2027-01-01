// @ts-check
/**
 * The Model Arena page's pieces (model_arena_page.js puts them together): the two answer columns, the measurements of
 * an answer and the win table. Answers are plain text (never HTML): what a model writes cannot reach the page's DOM.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { count, megabytes, millis } from "./model_arena_api.js";

const STATES = {
  unloading: () => t("Making room on the GPU..."),
  loading: () => t("Loading the model..."),
  answering: () => t("Answering..."),
  waiting: () => t("Waiting for its turn"),
};

/** One answer column: its title, a state line, the answer, the reasoning (when asked) and the measurements. */
export function answerColumn(slot) {
  const title = el("h2.arena-column-title");
  const state = el("div.arena-column-state");
  const answer = el("div.arena-answer");
  const reasoning = el("div.arena-reasoning");
  const reasoningBox = el("details.arena-reasoning-box", { hidden: true }, [el("summary", { text: t("Reasoning") }), reasoning]);
  const numbers = el("div.arena-metrics");
  const element = el(`section.arena-column.slot-${slot}`, {}, [title, state, reasoningBox, answer, numbers]);
  let text = "";
  let thought = "";
  const column = {
    element,
    /** @param {string} name */
    setTitle(name) { title.textContent = name; },
    /** @param {string} key */
    setState(key) { state.textContent = STATES[key] ? STATES[key]() : key; state.classList.remove("failed"); },
    /** @param {string} piece @param {string} [thinking] */
    append(piece, thinking = "") {
      if (piece) { text += piece; answer.textContent = text; }
      if (thinking) { thought += thinking; reasoning.textContent = thought; reasoningBox.hidden = false; }
    },
    failed(message) { state.textContent = message; state.classList.add("failed"); },
    metrics(values) { numbers.replaceChildren(metricsList(values || {})); },
    reset(name) {
      text = ""; thought = "";
      answer.textContent = ""; reasoning.textContent = ""; reasoningBox.hidden = true;
      numbers.replaceChildren();
      column.setTitle(name);
      column.setState("waiting");
    },
    get text() { return text; },
  };
  return column;
}

/** The measurements of one answer, as label / value rows. */
export function metricsList(m) {
  const rows = [
    [t("Time to first token"), millis(m.ttft_ms)],
    [t("Tokens per second"), typeof m.tokens_per_s === "number" ? m.tokens_per_s.toFixed(1) : "–"],
    [t("Prompt tokens"), count(m.prompt_tokens)],
    [t("Output tokens"), count(m.output_tokens)],
    [t("Load time"), m.warm ? t("already loaded") : millis(m.load_ms)],
    [t("Total time"), millis(m.total_ms)],
    [t("Context"), count(m.context)],
    [t("VRAM planned"), megabytes(m.planned_mb)],
    [t("Model in VRAM"), m.model_vram_mb ? `${megabytes(m.model_vram_mb)} (${m.gpu_percent ?? 100}% GPU)` : "–"],
    [t("GPU peak"), m.gpu_peak_mb ? `${megabytes(m.gpu_peak_mb)} / ${megabytes(m.gpu_total_mb)}` : "–"],
  ];
  const list = el("dl.arena-metric-list", {}, rows.flatMap(([label, value]) => [el("dt", { text: label }), el("dd", { text: value })]));
  const notes = [];
  if (m.stopped === "owner") notes.push(t("Stopped by you"));
  if (m.stopped === "chat") notes.push(t("Stopped: a chat turn started"));
  if (m.done_reason === "length") notes.push(t("Cut at the max tokens"));
  return el("div", {}, [list, ...notes.map((note) => el("p.arena-note", { text: note }))]);
}

/** The win table: per pair of models (whichever was A) and per model. */
export function winsView(wins) {
  const pairs = wins?.pairs || [];
  const models = wins?.models || [];
  if (!pairs.length) return el("p.arena-empty", { text: t("No votes yet: compare two models and vote") });
  const head = (...names) => el("tr", {}, names.map((name) => el("th", { text: name })));
  const row = (...cells) => el("tr", {}, cells.map((cell) => el("td", { text: String(cell) })));
  return el("div.arena-wins", {}, [
    el("table.arena-table", {}, [el("thead", {}, [head(t("Pair"), t("Wins"), t("Ties"), t("Votes"))]),
      el("tbody", {}, pairs.map((p) => row(`${p.first} – ${p.second}`, `${p.first_wins} – ${p.second_wins}`, p.ties, p.votes)))]),
    el("table.arena-table", {}, [el("thead", {}, [head(t("Model"), t("Won"), t("Lost"), t("Ties"), t("Score"))]),
      el("tbody", {}, models.map((m) => row(m.name, m.wins, m.losses, m.ties, `${Math.round((m.win_rate || 0) * 100)}%`)))]),
  ]);
}
