// @ts-check
/**
 * The Model Hub page's downloads: the consent of ONE file, and the list of the transfers.
 *
 *   askConsent(consent)        the dialog the engine's consent fills: repository, commit, file, size, checksum,
 *                              licence and its class, gated, destination, the free disk; a pickle-format file has a
 *                              second box to tick (it can run code when loaded); resolves {ok, allowPickle}. Nothing
 *                              is fetched before the owner presses Download in it.
 *   download(client, repo, kind, file)   prepare -> the dialog -> start (the token is single use)
 *   jobsView(snapshot, onStop)  the transfers newest first: state, bytes, speed, checksum, the scan's verdict
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { bytes, hubApi } from "./model_hub_api.js";
import { showToast } from "./toast.js";

const STATES = { queued: mark("Waiting"), running: mark("Downloading"), checking: mark("Checking"), done: mark("Done"),
  failed: mark("Failed"), stopped: mark("Stopped") };

function row(name, value) {
  return value === "" || value === null || value === undefined ? [] : [el("dt", { text: name }), el("dd", { text: String(value) })];
}

/** @param {any} consent @returns {Promise<{ok: boolean, allowPickle: boolean}>} */
export function askConsent(consent) {
  return new Promise((resolve) => {
    let answered = false;
    const { close, body, footer } = openDialog(/** @type {any} */ ({ title: t("Download this file?"), onClose: () => { if (!answered) resolve({ ok: false, allowPickle: false }); } }));
    const licence = consent.licence_check || {};
    body.append(...[
      el("p", { text: t("CarlEgid asks huggingface.co for this one file and saves it in your models folder. Nothing else is downloaded.") }),
      el("dl.model-hub-facts", {}, [
        ...row(t("Repository"), consent.repo), ...row(t("Commit"), String(consent.revision || "").slice(0, 12)),
        ...row(t("File"), consent.file), ...row(t("Size"), bytes(consent.size)),
        ...row(t("Licence"), consent.licence ? `${consent.licence}${licence.class ? ` (${licence.class})` : ""}` : t("not stated")),
        ...row(t("Terms"), licence.summary || ""), ...row(t("Destination"), consent.destination),
        ...row(t("Checksum"), consent.checksum ? t("verified with the {method} the Hub lists", { method: consent.checksum }) : t("none listed: only the size is checked")),
        ...row(t("Free disk"), bytes(consent.disk_free)),
      ]),
      consent.resumable_bytes ? el("p.model-hub-note", { text: t("{size} of it are already here: the download resumes.", { size: bytes(consent.resumable_bytes) }) }) : "",
      consent.exists ? el("p.model-hub-note", { text: t("A file with this name is already there: the new one gets its own name, nothing is replaced.") }) : "",
      consent.gated ? el("p.model-hub-warning", { text: consent.hub_token ? t("Gated: your Hugging Face token goes with this download (to huggingface.co only).")
        : t("Gated: without a token the Hub may refuse it.") }) : "",
      consent.disk_ok === false ? el("p.model-hub-warning", { text: t("Not enough free disk space for this file.") }) : "",
    ].filter(Boolean));
    const pickle = el("input", { type: "checkbox" });
    if (consent.pickle) {
      body.append(el("label.model-hub-warning", {}, [pickle, " ", t("This is a pickle file: it can run code when it is loaded. I still want it (it is scanned before anything loads it).")]));
    }
    const confirm = el("button.button.primary", { type: "button", text: t("Download"), disabled: consent.disk_ok === false, onclick: () => {
      if (consent.pickle && !pickle.checked) { showToast(t("Tick the box to accept a pickle file."), { error: true }); return; }
      answered = true; close(); resolve({ ok: true, allowPickle: Boolean(pickle.checked) });
    } });
    footer.append(el("button.button", { type: "button", text: t("Cancel"), onclick: () => close() }), confirm);
  });
}

/** prepare -> consent dialog -> start; returns the job or null (refused or failed: a toast says why). */
export async function download(client, repo, kind, file, ask = askConsent) {
  let consent;
  try { consent = await hubApi.prepare(client, repo, kind, file); } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
  const answer = await ask(consent);
  if (!answer.ok) return null;
  try {
    const job = await hubApi.start(client, consent.token, answer.allowPickle);
    showToast(t("{file}: download queued", { file }));
    return job;
  } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
}

function progress(job) {
  if (job.state === "running" && job.size) {
    const share = Math.min(100, Math.round((job.done / job.size) * 100));
    const speed = job.speed ? ` · ${bytes(job.speed)}/s` : "";
    return `${bytes(job.done)} / ${bytes(job.size)} (${share} %)${speed}`;
  }
  return job.size ? bytes(job.size) : "";
}

function scanLine(job) {
  if (!job.scan || !job.scan.verdict) return "";
  return t("Scan: {verdict} ({note})", { verdict: job.scan.verdict, note: job.scan.note || "" });
}

export function jobsView(snapshot, onStop) {
  const jobs = snapshot?.jobs || [];
  if (!jobs.length) return el("p.model-hub-empty", { text: t("No download yet.") });
  return el("ul.model-hub-jobs", {}, jobs.map((job) => el(`li.model-hub-job.state-${job.state}`, {}, [
    el("div.model-hub-job-head", {}, [el("strong", { text: job.file }), el("span.model-hub-job-repo", { text: job.repo }),
      el("span.model-hub-job-state", { text: t(STATES[job.state] || job.state) })]),
    el("div.model-hub-job-line", { text: progress(job) }),
    job.state === "done" ? el("div.model-hub-job-line", { text: `${job.destination}${job.checksum ? ` · ${t("{method} verified", { method: job.checksum })}` : ""}` }) : null,
    job.error ? el("div.model-hub-job-error", { text: job.error }) : null,
    scanLine(job) ? el(`div.model-hub-job-line.verdict-${job.scan.verdict}`, { text: scanLine(job) }) : null,
    ["queued", "running", "checking"].includes(job.state)
      ? el("button.button.small", { type: "button", text: t("Stop"), onclick: () => onStop(job) }) : null,
  ])));
}
