/**
 * The look of Settings > Models and engines (models_engines_settings.js draws the data, this module the shapes):
 * the overview first (tasks ready, in use, measured, decisions waiting), then the tasks grouped by what they are
 * for (chat, code and vision; documents; voice and sound; creation), each a card with its state as words AND colours,
 * its model and engine, and the engines measured on this computer as bars, the one in use marked. Its stylesheet
 * (css/models_engines.css: the app's tokens, light and dark, nothing moves under reduced motion) loads when the
 * section first opens, never at start-up.
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";

const STYLE_ID = "models-engines-style";
const GROUPS = [
  { title: mark("Chat, code and vision"), hint: mark("Talking, writing code, reading pictures"),
    tasks: ["chat", "coding", "vision"] },
  { title: mark("Documents"), hint: mark("Finding, ranking and reading your files"),
    tasks: ["embedding", "reranker", "pdf"] },
  { title: mark("Voice and sound"), hint: mark("Listening, speaking, separating tracks"),
    tasks: ["transcription", "voice", "separation"] },
  { title: mark("Creation"), hint: mark("Pictures, videos and songs"), tasks: ["image", "video", "music"] },
];
const OTHER = { title: mark("Other"), hint: "", tasks: null };
const TASK_ICONS = { chat: "messageSquare", coding: "codeXml", vision: "eye", embedding: "search",
  reranker: "listFilter", pdf: "fileText", transcription: "mic", voice: "volume2", separation: "audioWaveform",
  image: "palette", video: "video", music: "audioLines" };

/** The stylesheet, once (not awaited: the page draws at once, its look follows). */
export function loadStyle() {
  if (!document.head || typeof document.getElementById !== "function" || document.getElementById(STYLE_ID)) return;
  document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/models_engines.css" }));
}

/** One word for a card's colour: active (in use), ready (installed), missing, known (not known without a probe),
 * off (not part of this profile). */
export function rowState(row) {
  if (!row.available) return "off";
  if (row.in_use === true) return "active";
  if (row.installed === true) return "ready";
  if (row.installed === false) return "missing";
  return "known";
}

/** The row's state as pills, each a word and a colour (what is not known is not shown). */
export function statePills(row) {
  const pills = [];
  if (row.in_use === true) pills.push(["active", t("in use")]);
  if (row.installed === true) pills.push(["ready", t("installed")]);
  if (row.installed === false) pills.push(["missing", t("not installed")]);
  if (row.measured === true) pills.push(["measured", t("measured on this computer")]);
  if (row.measured === false && (row.task === "chat" || row.task === "coding")) {
    pills.push(["plain", t("not measured yet")]);
  }
  if (!pills.length) return null;
  return el("span.me-pills", {}, pills.map(([kind, word]) => el(`span.me-pill.me-pill-${kind}`, { text: word })));
}

/** A task's icon (hidden from screen readers: the title says it). */
export function taskIcon(task) {
  const shape = LUCIDE[TASK_ICONS[task]] || LUCIDE.circleDot;
  return el("span.me-card-icon", { "aria-hidden": "true" }, [icon(shape)]);
}

/** The model and the engine as a definition list: the model first and large, the other models beside it. */
export function facts(row) {
  const names = row.model ? [row.model, ...row.also] : row.also;
  const [first, ...others] = names.length ? names : ["—"];
  return el("dl.me-facts", {}, [
    el("dt", { text: t("Model") }),
    el("dd", {}, [el("span.me-model-name", { text: first }),
      ...others.map((name) => el("span.me-also", { text: name }))]),
    el("dt", { text: t("Engine") }),
    el("dd", {}, [el("span.me-chip", { text: row.engine || "—" })]),
  ]);
}

/**
 * The engines measured for a model on this computer as bars, the fastest full, the one in use marked; null when
 * none was measured. `hidden`: the same numbers are written beside it (a proposal's line), so screen
 * readers skip the bars.
 * @param {Record<string, {decode_tps?: number, ttft_s?: number}>} speeds
 * @param {string} current the engine in use (its key or its label)
 * @param {Record<string, string>} names
 */
export function speedBars(speeds, current, names, hidden = false) {
  const entries = Object.entries(speeds || {})
    .filter(([, item]) => Number.isFinite(item?.decode_tps) && item.decode_tps > 0)
    .sort((a, b) => b[1].decode_tps - a[1].decode_tps);
  if (!entries.length) return null;
  const top = entries[0][1].decode_tps;
  const rows = entries.map(([name, item]) => {
    const label = names[name] || name;
    const now = Boolean(current) && (current === name || current === label);
    const start = Number.isFinite(item.ttft_s) && item.ttft_s > 0
      ? t("{seconds} s to the first word", { seconds: item.ttft_s }) : "";
    return el(`div.me-speed${now ? ".me-speed-now" : ""}`, { role: hidden ? null : "listitem", title: start || null }, [
      el("span.me-speed-line", {}, [
        el("span.me-speed-name", { text: label }),
        now ? el("span.me-speed-tag", { text: t("in use") }) : null,
        el("span.me-speed-value", { text: t("{rate} tokens/s", { rate: Math.round(item.decode_tps) }) })]),
      el("span.me-speed-track", { "aria-hidden": "true" }, [
        el("span.me-speed-bar", { style: `width:${Math.max(4, Math.round((item.decode_tps / top) * 100))}%` })]),
    ]);
  });
  const title = t("Measured on this computer");
  return el("div.me-speeds", hidden ? { "aria-hidden": "true" } : { role: "list", "aria-label": title }, [
    hidden ? null : el("span.me-speeds-title", { "aria-hidden": "true", text: title }), ...rows]);
}

/**
 * The overview: tasks ready of those in this profile, in use now, measured here, decisions waiting.
 * @param {any[]} rows @param {number} waiting open proposals (engines and the coding model)
 */
export function summary(rows, waiting) {
  const mine = rows.filter((row) => row.available);
  const missing = mine.filter((row) => row.installed === false).length;
  const tiles = [
    ["ready", mine.length - missing, t("of {count} tasks ready", { count: mine.length })],
    ["active", mine.filter((row) => row.in_use === true).length, t("in use now")],
    ["measured", mine.filter((row) => row.measured === true).length, t("tasks measured on this computer")],
    [waiting ? "waiting" : "plain", waiting, t("waiting for your decision")],
  ];
  return el("div.me-summary", { role: "list", "aria-label": t("At a glance") }, tiles.map(([kind, value, label]) =>
    el(`div.me-tile.me-tile-${kind}`, { role: "listitem" }, [
      el("span.me-tile-value", { text: String(value) }), el("span.me-tile-label", { text: label })])));
}

/**
 * The cards in their groups, in the groups' order; a task no group names goes last, under "Other".
 * @param {{task: string, element: any}[]} cards
 */
export function grouped(cards) {
  const left = new Map(cards.map((card) => [card.task, card]));
  const sections = [];
  for (const group of [...GROUPS, OTHER]) {
    const mine = group.tasks ? group.tasks.map((task) => left.get(task)).filter(Boolean) : [...left.values()];
    mine.forEach((card) => left.delete(card.task));
    if (!mine.length) continue;
    sections.push(el("section.me-group", { "aria-label": t(group.title) }, [
      el("div.me-group-head", {}, [el("h4.me-group-title", { text: t(group.title) }),
        group.hint ? el("span.me-group-hint", { text: t(group.hint) }) : null]),
      el("div.me-grid", {}, mine.map((card) => card.element))]));
  }
  return sections;
}

/** A proposal's mark: the sparkles of something measured better, waiting for the owner. */
export function calloutIcon() {
  return el("span.me-callout-icon", { "aria-hidden": "true" }, [icon(LUCIDE.sparkles)]);
}
