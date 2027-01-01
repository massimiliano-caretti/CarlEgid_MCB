// @ts-check
/**
 * UNS-10: the training logs of a fine-tuning run on the Training page (training_page.js), loaded with the page.
 * The run writes them itself (scripts/training/lora_scalars.py) into its own folder: TensorBoard event files and / or
 * an OFFLINE Weights & Biases run, never sent online. The live charts stay on hold (UNS-2): this module shows where
 * the files are and how to open them, nothing is run from here.
 *
 *   LOG_FIELD            the form's "Training logs" choice (empty = none, the default: nothing written)
 *   loggingNote(facts)   the plan's line: where the logs go, or the library to install (CarlEgid installs nothing)
 *   openLogs(client, h)  "Open logs": GET /api/training/runs/{handle}/logs -> the folders and the tensorboard command
 */

import { mark, t } from "../i18n/index.js";
import { copyToClipboard, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const LOG_FIELD = {
  name: "log_to", kind: "choice", label: mark("Training logs"), empty: mark("None"),
  choices: ["tensorboard", "wandb_offline", "both"],
  labels: { tensorboard: mark("TensorBoard"), wandb_offline: mark("W&B offline"), both: mark("TensorBoard and W&B offline") },
  hint: mark("Files in the run folder, never sent online"),
};

/** @param {any} facts the plan's "logging" (absent: none) */
export function loggingNote(facts) {
  if (!facts?.to) return null;
  const choice = t(LOG_FIELD.labels[facts.to] || facts.to);
  if (!(facts.missing || []).length) {
    return el("p.training-empty", { text: t("Training logs: {choice}, in the run folder (logs)", { choice }) });
  }
  return el("div", {}, [
    el("p.training-warning", { text: t("Training logs {choice} need {packages} in the training Python: install it yourself, or choose None", { choice, packages: facts.missing.join(", ") }) }),
    facts.install ? el("pre.training-install", { text: facts.install }) : null,
  ]);
}

const line = (label, value) => el("div.training-fact", {}, [el("span.training-fact-label", { text: label }),
  el("span.training-fact-value", { text: value })]);

/** @param {any} client @param {string} handle */
export async function openLogs(client, handle) {
  let logs;
  try { logs = await client.request(`/api/training/runs/${encodeURIComponent(handle)}/logs`); }
  catch (error) { showToast(error.message, { error: true }); return; }
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Training logs of {run}", { run: handle }), wide: true }));
  if (!logs.folder) {
    body.append(el("p.training-empty", { text: t("This run wrote no training logs. Choose them under Parameters before starting a run.") }));
  } else {
    body.append(el("div.training-facts", {}, [
      line(t("Folder"), logs.folder),
      logs.tensorboard ? line("TensorBoard", logs.tensorboard) : null,
      logs.wandb ? line(t("W&B offline"), logs.wandb) : null,
    ]));
    for (const command of logs.commands || []) {
      body.append(el("p.training-empty", { text: t("Open them with TensorBoard in a terminal:") }), el("pre.training-install", { text: command }));
      footer.append(el("button.button", { type: "button", text: t("Copy the command"),
        onclick: async () => { await copyToClipboard(command); showToast(t("Command copied")); } }));
    }
    if (logs.wandb) body.append(el("p.training-empty", { text: t("The W&B run stays on this computer. Uploading it to an account (wandb sync) is your choice: CarlEgid never does it.") }));
  }
  footer.append(el("button.button", { type: "button", text: t("Copy the folder"), hidden: !logs.folder,
    onclick: async () => { await copyToClipboard(logs.folder); showToast(t("Folder copied")); } }),
  el("button.button.primary", { type: "button", text: t("Close"), onclick: () => close() }));
}
