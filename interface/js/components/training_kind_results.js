// @ts-check
/**
 * UNS-28: what the Training page shows of an embedding / voice run (loaded by training_page.js the first time one is
 * planned or exported: the type selector of training_kinds.js does not carry it).
 *
 *   kindPlanView(data)             the plan of an embedding / voice run: its own facts, notes, the install commands
 *   retrievalTable(measure)        an embedding run's recall@1/5/10, MRR@10 and nDCG@10 before / after / change
 *   openKindExport(client, run)    an embedding run's measure and adoption note (never adopted from here); a voice
 *                                  run's place in the voices store, stored only after a confirmation
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { trainingApi } from "./training_api.js";

const MEASURES = ["recall@1", "recall@5", "recall@10", "mrr@10", "ndcg@10"];


const fact = (label, value) => (value === undefined || value === null || value === "" ? null
  : el("div.training-fact", {}, [el("span.training-fact-label", { text: label }), el("span.training-fact-value", { text: String(value) })]));

/** @param {any} data the structured result of finetune_read plan for an embedding / voice run */
export function kindPlanView(data) {
  const plan = data?.plan || {};
  const dataset = data?.dataset || {};
  const voice = data?.kind === "voice";
  const head = plan.ok
    ? el("p.training-verdict.ok", { text: t("The plan can run: {method} on {device} ({dtype})", { method: plan.method, device: plan.device, dtype: plan.dtype }) })
    : el("p.training-verdict.refused", { text: t("It cannot run: {reason}", { reason: plan.reason || "?" }) });
  const facts = voice ? [
    fact(t("Recordings"), t("{clips} clips, {minutes} min of speech", { clips: dataset.clips ?? 0, minutes: Math.round((dataset.total_s || 0) / 60) })),
    fact(t("Consent"), plan.consent === "own" ? t("It is my own voice") : plan.consent === "given" ? t("The person whose voice it is agreed") : null),
  ] : [
    fact(t("Examples"), t("{train} training pairs, {held} held-out", { train: dataset.train ?? 0, held: dataset.held_out ?? 0 })),
    fact(t("Loss"), plan.loss === "cached_in_batch" ? t("in-batch negatives, gradient cache ({mini} at a time)", { mini: plan.mini_batch })
      : plan.loss ? t("in-batch negatives") : null),
    fact(t("Tokens per example"), plan.seq_len || null),
  ];
  return el("div.training-plan", {}, [head, el("div.training-facts", {}, [...facts,
    fact(t("Batch"), plan.batch_size || null), fact(t("Learning rate"), plan.learning_rate), fact(t("Epochs"), plan.epochs),
    fact(t("Memory"), plan.estimated_mb ? `${plan.estimated_mb} MB / ${plan.budget_mb} MB` : null),
    fact(t("Disk"), plan.estimated_disk_mb ? `${(plan.estimated_disk_mb / 1024).toFixed(1)} GB` : null)]),
  (plan.notes || []).length ? el("ul.training-notes", {}, plan.notes.map((text) => el("li", { text }))) : null,
  (plan.install || []).length ? el("pre.training-install", { text: plan.install.join("\n") }) : null]);
}

/** The before / after table of an embedding run's retrieval. @param {any} measure */
export function retrievalTable(measure) {
  if (!measure?.before || !measure?.after) return el("p.training-empty", { text: t("Retrieval not measured yet") });
  const cell = (value) => el("td", { text: typeof value === "number" ? value.toFixed(4) : "-" });
  return el("table.training-retrieval", {}, [
    el("tr", {}, [el("th", { text: "" }), el("th", { text: t("Before") }), el("th", { text: t("After") }), el("th", { text: t("Change") })]),
    ...MEASURES.map((key) => el("tr", {}, [el("th", { text: key }), cell(measure.before[key]), cell(measure.after[key]), cell(measure.delta?.[key])])),
    el("tr", {}, [el("th", { text: t("Held-out queries") }), el("td", { text: String(measure.before.queries ?? "-") })]),
  ]);
}

/** @param {any} client @param {any} run */
export async function openKindExport(client, run) {
  let data;
  try { data = await trainingApi.exportRun(client, run.handle, {}); } catch (error) { showToast(error.message, { error: true }); return; }
  const voice = data.route === "voice_store";
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: voice ? t("The voice {name}", { name: data.name }) : t("The embedding model of {run}", { run: run.handle }), wide: true }));
  if (voice) {
    body.append(el("p", { text: t("It goes to the voices store and speaks only when you choose it.") }),
      el("pre.training-export-out", { text: [data.target, data.choose].join("\n") }));
    const store = async () => {
      if (!await confirmDialog(t("Put the voice into the voices store?"), t("{name} is copied to {target}. Nothing that is there is replaced.", { name: data.name, target: data.target }), t("Store"))) return;
      try { await trainingApi.exportRun(client, run.handle, { run: true, confirm: true }); showToast(t("Voice stored")); close(); }
      catch (error) { showToast(error.message, { error: true }); }
    };
    footer.append(el("button.button", { text: t("Close"), onclick: () => close() }),
      el("button.button.primary", { text: t("Put it into the voices store"), disabled: data.ran, onclick: store }));
    return;
  }
  body.append(retrievalTable(data.retrieval),
    el("p.training-warning", { text: t("The trained model is never made CarlEgid's embedding model by itself: the memories would have to be re-embedded first.") }),
    data.adoption?.allowed ? el("pre.training-export-out", { text: [...(data.commands || []), ...(data.adoption.settings || []), data.adoption.then].join("\n") })
      : el("p.training-field-hint", { text: t("The adoption steps are listed only with mlresearch.training_embedding_adopt on.") }),
    el("p.training-field-hint", { text: data.model_dir }));
  footer.append(el("button.button", { text: t("Close"), onclick: () => close() }));
}
