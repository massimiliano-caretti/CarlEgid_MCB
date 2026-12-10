// @ts-check
/**
 * The Model Hub page's tabs about this computer (no network):
 *
 *   fineTunedView(client)   the "Fine-tuned" tab: the training runs' adapters, merged GGUF files and Ollama exports,
 *                           each adapter and file with "Publish…" to Hugging Face (FEAT-4, model_hub_publish.js)
 *   localView(client)       "On this computer": the models folder's entries, each with Scan; a path box scans any
 *                           folder or file; the scan (UNS-23) shows the verdict, the pickle-format files, what would
 *                           run code, the custom code its configuration asks for and the trust_remote_code state of
 *                           its exact commit (Approve after a confirmation, Revoke in the list of approvals)
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { bytes, hubApi } from "./model_hub_api.js";
import { showToast } from "./toast.js";

const VERDICTS = { safe: mark("Safe"), info: mark("Nothing to run"), review: mark("Look before loading"), dangerous: mark("Would run code") };
const COMMIT = /^[0-9a-f]{40}$/;

const verdictBadge = (verdict) => el(`span.model-hub-verdict.verdict-${verdict}`, { text: t(VERDICTS[verdict] || verdict) });

async function fill(box, load) {
  box.replaceChildren(el("p.model-hub-empty", { text: t("Reading…") }));
  try { box.replaceChildren(...[].concat(await load())); } catch (error) {
    box.replaceChildren(el("p.model-hub-error", { text: error.message }));
  }
}

// ---------------------------------------------------------------- Fine-tuned

/** "Publish…" of one adapter or model file (FEAT-4, model_hub_publish.js loaded on the click). */
function publishButton(client, item) {
  return el("button.button.small", { type: "button", text: t("Publish…"), title: t("To a Hugging Face repository of yours, private by default"),
    onclick: async () => (await import("./model_hub_publish.js")).openPublish(client, item) });
}

/** FEAT-3: the run's adapter or model chatted with in its own format (the PyTorch worker, no direction). */
function chatButton(client, name, path) {
  return el("button.button.small", { type: "button", text: t("Chat with it"), title: t("Adds it to the model list: it loads in the training Python at the first message"),
    onclick: async () => {
      try {
        const saved = await client.request("/api/steering/models", { method: "PUT", body: { name, path } });
        showToast(t("{name} is in the model list", { name: saved.name }));
      } catch (error) { showToast(error.message, { error: true }); }
    } });
}

function runItem(run, client) {
  const parts = [];
  const about = { base_model: run.base_model, method: run.method };
  if (run.adapter) {
    parts.push(el("li", {}, [t("LoRA adapter: {path} ({size})", { path: run.adapter.path, size: bytes(run.adapter.size) }), " ",
      publishButton(client, { ...about, source: run.adapter.path, kind: "model", name: `${run.handle}-lora`, adapter: true }), " ",
      chatButton(client, run.handle, run.adapter.path)]));
  }
  if (run.full_model) {   // FEAT-14: a full fine-tuning's whole model
    parts.push(el("li", {}, [t("Fully fine-tuned model: {path} ({size})", { path: run.full_model.path, size: bytes(run.full_model.size) }), " ",
      publishButton(client, { ...about, source: run.full_model.path, kind: "model", name: `${run.handle}-full` }), " ",
      chatButton(client, run.handle, run.full_model.path)]));
  }
  for (const model of run.models || []) {
    parts.push(el("li", {}, [t("Model file: {path} ({size})", { path: model.path, size: bytes(model.size) }), " ",
      publishButton(client, { ...about, source: model.path, kind: "model", name: `${run.handle}-gguf` })]));
  }
  if (run.ollama?.name) parts.push(el("li", { text: t("Ollama model {name}: {status}", { name: run.ollama.name, status: run.ollama.status || "" }) }));
  return el("li.model-hub-run", {}, [
    el("div.model-hub-job-head", {}, [el("strong", { text: run.handle }), el("span.model-hub-job-state", { text: run.status || "" })]),
    el("div.model-hub-job-line", { text: [run.method, run.base_model].filter(Boolean).join(" · ") }),
    el("ul", {}, parts),
  ]);
}

/**
 * Where a model on this computer comes from when another app keeps it (hf_cache.py, app_caches.py); "" otherwise.
 * @param {string | undefined} origin
 */
function cacheLabel(origin) {
  if (origin === "hf_cache") return t("Hugging Face cache");
  if (origin === "modelscope_cache") return t("ModelScope cache");
  return origin === "lmstudio" ? "LM Studio" : "";
}

export function fineTunedView(client) {
  const box = el("div.model-hub-finetuned");
  fill(box, async () => {
    const { runs } = await hubApi.finetuned(client);
    if (!runs.length) return el("p.model-hub-empty", { text: t("No fine-tuned model yet: the Training page makes them.") });
    return el("ul.model-hub-jobs", {}, runs.map((run) => runItem(run, client)));
  });
  return box;
}

// ---------------------------------------------------------------- the scan

function approveButton(client, result, refresh) {
  const code = result.remote_code || {};
  if (!code.needed) return null;
  if (code.approved) {
    return el("p.model-hub-note", { text: t("Its own code may run: you approved {repo} at {commit}.", { repo: code.repo, commit: String(code.revision).slice(0, 12) }) });
  }
  if (!code.repo || !COMMIT.test(String(code.revision || ""))) {
    return el("p.model-hub-note", { text: t("Its own code stays refused: the exact commit it came from is not known, so it cannot be approved.") });
  }
  return el("button.button.small", { type: "button", text: t("Allow its own code for this commit"), onclick: async () => {
    const ok = await confirmDialog(t("Allow this model's own code?"),
      t("{repo} at commit {commit} may run the Python files listed here when it is loaded. Only this commit: a new one needs a new OK. You can revoke it any time.",
        { repo: code.repo, commit: String(code.revision).slice(0, 12) }), t("Allow"), true);
    if (!ok) return;
    try { await hubApi.approve(client, code.repo, code.revision, result.path); refresh(); } catch (error) { showToast(error.message, { error: true }); }
  } });
}

export function scanView(client, result, refresh) {
  const counts = result.counts || {};
  const risky = (result.files || []).filter((row) => row.verdict === "dangerous" || row.verdict === "review");
  const code = result.custom_code || {};
  return el("div.model-hub-scan", {}, [
    el("div.model-hub-job-head", {}, [el("strong", { text: result.path }), verdictBadge(result.verdict)]),
    el("p.model-hub-note", { text: t("{files} files, {size}, read in {seconds} s: {safe} safe, {review} to look at, {dangerous} would run code.", {
      files: (result.files || []).length, size: bytes(result.bytes), seconds: result.seconds, safe: counts.safe || 0,
      review: counts.review || 0, dangerous: counts.dangerous || 0 }) }),
    (result.flagged || []).length ? el("p.model-hub-note", { text: t("Pickle formats (prefer safetensors): {files}", { files: result.flagged.slice(0, 20).join(", ") }) }) : null,
    risky.length ? el("ul.model-hub-scan-files", {}, risky.slice(0, 60).map((row) => el("li", {}, [verdictBadge(row.verdict), " ", el("strong", { text: row.name }), ` — ${row.note}`]))) : null,
    Object.keys(code.auto_map || {}).length || (code.python_files || []).length ? el("div.model-hub-warning", {}, [
      el("strong", { text: t("Its own code") }),
      el("ul", {}, [...Object.entries(code.auto_map || {}).map(([name, ref]) => el("li", { text: `${name}: ${ref}` })),
        ...(code.python_files || []).map((name) => el("li", { text: name }))]),
    ]) : null,
    (result.links_outside || []).length ? el("p.model-hub-note", { text: t("Links leaving the folder: {links}", { links: result.links_outside.slice(0, 10).join(", ") }) }) : null,
    result.truncated ? el("p.model-hub-note", { text: t("Only the first files were read (a very large folder).") }) : null,
    approveButton(client, result, refresh),
  ]);
}

function approvalsList(client, refresh) {
  const box = el("div.model-hub-approvals");
  fill(box, async () => {
    const { approvals } = await hubApi.approvals(client);
    if (!approvals.length) return el("p.model-hub-empty", { text: t("No model may run its own code.") });
    return el("ul.model-hub-jobs", {}, approvals.map((item) => el("li.model-hub-job", {}, [
      el("strong", { text: item.repo }), ` @ ${String(item.revision).slice(0, 12)} `,
      item.revoked_at ? el("span.model-hub-job-state", { text: t("Revoked") })
        : el("button.button.small", { type: "button", text: t("Revoke"), onclick: async () => {
          try { await hubApi.revoke(client, item.repo, item.revision); refresh(); } catch (error) { showToast(error.message, { error: true }); }
        } }),
    ])));
  });
  return box;
}

// ---------------------------------------------------------------- On this computer

/** A model the Hub downloaded, to the Trash after one confirmation that names it and its size (OWN-3). */
async function trashModel(client, name, refresh) {
  try {
    const preview = await hubApi.trashPreview(client, name);
    const message = t("{name}: {count} files, {size}. It goes to the Trash: you can restore it from Settings > Trash until it expires.",
      { name, count: preview.file_count, size: bytes(preview.bytes) });
    if (!(await confirmDialog(t("Move this model to the Trash?"), message, t("Move to the Trash"), true))) return;
    await hubApi.trash(client, name, preview.bytes);
    showToast(t("{name} moved to the Trash", { name }));
    refresh();
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

export function localView(client) {
  const root = el("div.model-hub-local");
  const result = el("div.model-hub-scan-box");
  let lastPath = "";
  const runScan = (path) => {
    lastPath = path;
    fill(result, async () => scanView(client, await hubApi.scan(client, path), () => { runScan(lastPath); render(); }));
  };
  const input = el("input.model-hub-input", { type: "text", placeholder: t("A folder or file on this computer"), "aria-label": t("Path to scan") });
  const list = el("div.model-hub-local-list");
  const approvals = el("div");
  function render() {
    approvals.replaceChildren(approvalsList(client, render));
    fill(list, async () => {
      const local = await hubApi.local(client);
      if (!local.entries.length) return el("p.model-hub-empty", { text: t("The models folder {root} is empty.", { root: local.root }) });
      return [el("p.model-hub-note", { text: t("Models folder: {root}", { root: local.root }) }),
        el("ul.model-hub-local-entries", {}, local.entries.map((entry) => el("li", {}, [
          el("span.model-hub-result-id", { text: entry.name }),
          el("span.model-hub-result-meta", { text: [(entry.kinds || []).join(", "),
            cacheLabel(entry.origin) || entry.source?.repo].filter(Boolean).join(" · ") }),
          el("button.button.small", { type: "button", text: t("Scan"), onclick: () => runScan(entry.path) }),
          entry.trashable ? el("button.button.small.danger", { type: "button", text: t("Move to the Trash"),
            onclick: () => trashModel(client, entry.name, render) }) : null,
        ])))];
    });
  }
  root.append(
    el("p.model-hub-note", { text: t("The scan reads the files without loading them: nothing is run, changed or deleted.") }),
    el("form.model-hub-row", { onsubmit: (event) => { event.preventDefault(); if (input.value.trim()) runScan(input.value.trim()); } }, [
      input, el("button.button", { type: "submit", text: t("Scan") })]),
    result, el("h3.model-hub-subtitle", { text: t("Models that may run their own code") }), approvals,
    el("h3.model-hub-subtitle", { text: t("In the models folder") }), list);
  render();
  return root;
}
