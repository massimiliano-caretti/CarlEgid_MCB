/**
 * The plan of a one-time conversion of a Hugging Face folder (UNS-27), shown BEFORE anything runs: route and type,
 * the exact commands, where the output goes (beside the source, never inside it), its size, the disk it needs and
 * has, the estimated time, what is missing. "Convert" stays disabled until the owner ticks the consent and the plan
 * has no problem; the request carries the plan's token, so it runs exactly what was shown.
 *
 *   GET  /api/models/folders/plan?folder=&route=&type=
 *   POST /api/models/folders/convert   {folder, route, type, token, consent: true}
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el, formatBytes } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/models/folders";
const ROUTES = { gguf: mark("GGUF beside the folder (llama.cpp converter)"), ollama: mark("Into Ollama (ollama create)") };

export const localized = (item) => (item ? tEngine(item.text, item.key, item.params) : "");

export function duration(seconds) {
  if (seconds < 90) return t("about {n} s", { n: Math.max(1, Math.round(seconds)) });
  if (seconds < 5400) return t("about {n} min", { n: Math.round(seconds / 60) });
  return t("about {n} h", { n: (seconds / 3600).toFixed(1) });
}

function lines(label, items) {
  return items.length ? el("div", {}, [el("strong", { text: label }), el("ul", {}, items.map((item) => el("li", { text: localized(item) })))]) : null;
}

/** The plan and its consent inside `box`; onStarted(job) after a conversion starts. */
export async function renderPlan(box, client, folder, { types = {}, route = "gguf", type = "q8_0", onStarted } = {}) {
  await loadPageCatalog("model_sources");
  box.replaceChildren();
  const routeSelect = el("select", { "aria-label": t("Conversion route") }, Object.entries(ROUTES).map(([value, label]) =>
    el("option", { value, text: t(label), selected: value === route })));
  const typeSelect = el("select", { "aria-label": t("GGUF type") });
  const details = el("div.model-plan");
  const chosen = { route, type };                       // what the selects show (read back on their change)
  const fillTypes = () => {
    typeSelect.replaceChildren();
    const offered = types[chosen.route] || [chosen.type];
    if (!offered.includes(chosen.type)) chosen.type = offered.includes(type) ? type : offered[0];
    for (const kind of offered) typeSelect.append(el("option", { value: kind, text: kind, selected: kind === chosen.type }));
  };
  const show = async () => {
    details.replaceChildren();
    details.append(el("p.muted", { text: t("Reading the plan...") }));
    let plan;
    try {
      plan = await client.request(`${BASE}/plan?${new URLSearchParams({ folder, route: chosen.route, type: chosen.type })}`);
    } catch (error) { details.replaceChildren(); details.append(el("p.error-box", { text: error.message })); return; }
    details.replaceChildren();
    const consent = el("input", { type: "checkbox" });
    const go = el("button.button.primary", { text: t("Convert now"), disabled: true });
    consent.addEventListener("change", () => { go.disabled = !consent.checked || plan.problems.length > 0; });
    go.addEventListener("click", async () => {
      go.disabled = true;
      try {
        const job = await client.request(`${BASE}/convert`, { method: "POST", body: { folder, route: plan.route, type: plan.type, token: plan.token, consent: true } });
        showToast(t("Conversion started: {folder}", { folder }));
        onStarted?.(job);
      } catch (error) { showToast(error.message, { error: true }); go.disabled = false; }
    });
    details.append(
      el("p", { text: t("{parameters} parameters, {dtype}, {size} of weights", { parameters: (plan.parameters / 1e9).toFixed(2) + "B", dtype: plan.source_dtype || "?", size: formatBytes(plan.source_bytes) }) }),
      el("p", { text: t("Output: {path} (about {size})", { path: plan.outputs.length ? plan.outputs[plan.outputs.length - 1] : plan.ollama_name, size: formatBytes(plan.output_bytes) }) }),
      el("p", { text: t("Disk: {needed} needed, {free} free. Time: {time}{measured}", { needed: formatBytes(plan.disk_needed), free: formatBytes(plan.disk_free), time: duration(plan.seconds), measured: plan.measured_speed ? "" : t(" (estimate: not measured on this computer yet)") }) }),
      el("p.muted", { text: t("The source folder is never written. It runs at the lowest priority, offline, and can be stopped.") }),
      el("details", {}, [el("summary", { text: t("Commands") }), el("pre", { text: plan.commands.map((command) => command.join(" ")).join("\n") })]),
      ...[lines(t("Missing"), plan.problems), lines(t("Notes"), plan.notes)].filter(Boolean),
      el("label.checkbox-row", {}, [consent, t("I agree to this conversion")]), go);
  };
  routeSelect.addEventListener("change", () => { chosen.route = routeSelect.value; fillTypes(); show(); });
  typeSelect.addEventListener("change", () => { chosen.type = typeSelect.value; show(); });
  fillTypes();
  box.append(el("div.row", {}, [routeSelect, typeSelect]), details);
  await show();
}
