/**
 * Where a turn's time went (C4, engine/agents/runs/phase_split.py): a compact stacked bar of its phases on the Run page
 * (run_view.js). Each segment shows its numbers on hover and on keyboard focus; the legend under the bar gives every
 * number as text (the bar's text alternative). A phase the backend did not report is "unknown", never a guess.
 *
 *   renderTurnPhases(phases)   the element, or null when the turn recorded nothing
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

// [field of the phases, class of the segment, label]
const PHASES = [
  ["waiting_s", "waiting", mark("Waiting (GPU, loading)")],
  ["prefill_s", "prefill", mark("Reading the prompt")],
  ["decode_s", "decode", mark("Writing")],
  ["model_unsplit_s", "unsplit", mark("Model (split not reported)")],
  ["tools_s", "tools", mark("Tools")],
  ["permission_s", "permission", mark("Waiting for approval")],
  ["overhead_s", "overhead", mark("CarlEgid's own work")],
];

const known = (value) => value !== null && value !== undefined && Number.isFinite(Number(value));
const secs = (value) => `${Number(value).toFixed(Number(value) >= 10 ? 0 : 1)} s`;
const count = (value) => Number(value || 0).toLocaleString();

/** The numbers of one phase, as one line of text. */
function detailOf(key, phases) {
  const value = phases[key];
  if (!known(value)) return t("unknown");
  const parts = [secs(value)];
  if (key === "prefill_s") {
    parts.push(t("{count} prompt tokens", { count: count(phases.prompt_new_tokens ?? phases.prompt_tokens) }));
    if (phases.prefill_tokens_per_s) parts.push(t("{rate} tokens/s", { rate: phases.prefill_tokens_per_s }));
  } else if (key === "decode_s") {
    parts.push(t("{count} tokens", { count: count(phases.decoded_tokens) }));
    if (phases.decode_tokens_per_s) parts.push(t("{rate} tokens/s", { rate: phases.decode_tokens_per_s }));
  } else if (key === "model_unsplit_s" && phases.unsplit_calls) {
    parts.push(t("{count} model calls", { count: phases.unsplit_calls }));
  } else if (key === "tools_s" && (phases.by_tool || []).length) {
    parts.push(phases.by_tool.map((tool) => `${tool.name} ${secs(tool.seconds)} (${tool.calls})`).join(", "));
  }
  return parts.join(" · ");
}

/**
 * @param {object|null|undefined} phases the "phases" of GET /api/runs/... (TurnPhases)
 * @returns {HTMLElement|null}
 */
export function renderTurnPhases(phases) {
  if (!phases || !(phases.model_calls || (phases.by_tool || []).length)) return null;
  // A phase with no time in this turn is left out (unknown ones stay in the legend, saying so)
  const shown = PHASES.filter(([key]) => !known(phases[key]) || Number(phases[key]) > 0);
  const sized = shown.filter(([key]) => known(phases[key]));
  const sum = sized.reduce((total, [key]) => total + Number(phases[key]), 0);
  const total = known(phases.total_s) ? Number(phases.total_s) : sum;
  const detail = el("div.turn-phases-detail.muted", { "aria-live": "polite" });
  const show = (text) => { detail.textContent = text; };
  const segments = sized.map(([key, name, label]) => {
    const text = `${t(label)}: ${detailOf(key, phases)}`;
    const share = sum > 0 ? Number(phases[key]) / sum : 0;
    const segment = el(`span.turn-phase.phase-${name}`, {
      tabindex: "0", role: "img", "aria-label": text, title: text, "data-phase": name,
      style: `flex: ${share.toFixed(4)} 1 0`,
      onmouseenter: () => show(text), onfocus: () => show(text),
    });
    return segment;
  });
  const legend = el("ul.turn-phases-legend", {}, shown.map(([key, name, label]) => el("li", { "data-phase": name }, [
    el(`span.turn-phase-swatch.phase-${name}`, { "aria-hidden": "true" }),
    el("span", { text: `${t(label)}: ${detailOf(key, phases)}` }),
  ])));
  const notes = [];
  if (phases.unsplit_calls && known(phases.prefill_s)) {
    notes.push(t("The backend did not report the prompt / writing split for {count} model calls.", { count: phases.unsplit_calls }));
  } else if (!known(phases.prefill_s)) {
    notes.push(t("The backend did not report the prompt / writing split: the model time is not divided."));
  }
  if (!known(phases.total_s)) notes.push(t("The total time of the turn is unknown: the bar shows the measured parts."));
  return el("div.turn-phases", { role: "group", "aria-label": t("Where the time went") }, [
    el("div.turn-phases-title", {}, [el("strong", { text: t("Where the time went") }),
      el("span.muted", { text: ` ${secs(total)}` })]),
    el("div.turn-phases-bar", {}, segments),
    detail, legend,
    ...notes.map((note) => el("div.turn-phases-note.muted", { text: note })),
  ]);
}
