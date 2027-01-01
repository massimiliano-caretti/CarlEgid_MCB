// @ts-check
/**
 * FEAT-4: "Publish…" of a fine-tuned adapter or model file (Model Hub > Fine-tuned) or of a dataset made on the
 * Synthetic data page (data_builder_page.js, kind "dataset"; engine/domains/science/mlresearch/model_hub/publish.py):
 * the repository (<user or organisation>/<name>), private unless unticked; "Check" lists what would leave this computer
 * (files, size, the card written when there is none, a dataset's personal data) and whether the Hugging Face token is on; "Publish" uploads in the background and the window follows it to the link. Loaded on
 * the first click. Opened from another page, publishAssets() first loads the Model Hub's stylesheet and translations.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { bytes } from "./model_hub_api.js";
import { showToast } from "./toast.js";

const POLL_MS = 2000;
const STYLE_ID = "model-hub-page-style";            // the Model Hub page's own link (model_hub_page.js), added once

/** The window's stylesheet and translations, when it opens outside the Model Hub page (the Synthetic data page). */
export function publishAssets() {
  const style = document.getElementById(STYLE_ID) ? Promise.resolve() : new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/model_hub_page.css", onload: resolve, onerror: resolve }));
  });
  return Promise.all([style, loadPageCatalog("model_hub")]);
}

/** A repository name from a run handle: letters, digits, - _ . only. @param {string} text */
export function repoName(text) {
  return String(text || "").replace(/[^\w.-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "").slice(0, 96) || "model";
}

/**
 * @param {any} client
 * @param {{source: string, kind: string, name: string, base_model?: string, method?: string, adapter?: boolean}} item
 */
export function openPublish(client, item) {
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Publish {name} to Hugging Face", { name: item.name }), wide: true }));
  const repo = /** @type {HTMLInputElement} */ (el("input.input", { placeholder: t("user-or-organisation/name"), value: `/${repoName(item.name)}` }));
  const dataset = item.kind === "dataset";
  const privateBox = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox" }));
  privateBox.checked = true;
  const result = el("div.model-hub-publish");
  const check = el("button.button", { type: "button", text: t("Check") });
  body.append(el("p.model-hub-note", { text: t("Nothing leaves this computer until you press Publish. Training leftovers (optimizer states, checkpoints, logs) and anything that looks like a key are never sent.") }),
    el("label", { text: t("Repository") }), repo,
    el("label.checkbox-row", {}, [privateBox, el("span", { text: t("Private repository (only you see it)") })]),
    el("div.training-buttons", {}, [check]), result);
  const request = () => ({ source: item.source, repo_id: repo.value.trim(), kind: item.kind, private: privateBox.checked,
    base_model: item.base_model || "", method: item.method || "", adapter: Boolean(item.adapter) });

  check.addEventListener("click", async () => {
    footer.replaceChildren();
    result.replaceChildren(el("p.model-hub-empty", { text: t("Reading…") }));
    let plan;
    try {
      plan = await client.request("/api/model-hub/publish/plan", { method: "POST", body: request() });
    } catch (error) {
      result.replaceChildren(el("p.model-hub-error", { text: /** @type {Error} */ (error).message }));
      return;
    }
    const ready = plan.token.enabled && plan.token.stored;
    const accept = /** @type {HTMLInputElement} */ (el("input", { type: "checkbox" }));
    result.replaceChildren(...[       // the DOM writes a null child as the text "null": only the parts that apply
      el("p", { text: t("{count} files, {size}, to {url} ({visibility})", { count: plan.files.length, size: bytes(plan.total),
        url: plan.url, visibility: plan.private ? t("private") : t("public") }) }),
      el("ul.model-hub-files", {}, plan.files.slice(0, 40).map((/** @type {any} */ file) => el("li", { text: `${file.name} (${bytes(file.size)})` }))),
      plan.card ? el("p.model-hub-note", { text: dataset ? t("It has no README: CarlEgid writes a short dataset card.")
        : t("It has no README: CarlEgid writes a short card (base model, method).") }) : null,
      plan.personal_data.length ? el("div.error-box", {}, [
        el("p", { text: t("Personal data found in {count} files (e-mail addresses, phone numbers, bank or tax codes):", { count: plan.personal_data.length }) }),
        ...plan.personal_data.slice(0, 5).map((/** @type {any} */ file) => el("p", { text: `${file.path}: ${file.samples.join(", ")}` })),
        plan.private ? null : el("label.checkbox-row", {}, [accept, el("span", { text: t("Publish it public anyway") })]),
      ]) : null,
      ready ? null : el("p.model-hub-error", { text: t("The Hugging Face token is off or not stored: turn it on and save it in the Model Hub settings first.") }),
    ].filter(Boolean));
    if (!ready) return;
    const publishButton = el("button.button.primary", { type: "button", text: t("Publish") });
    publishButton.addEventListener("click", async () => {
      publishButton.setAttribute("disabled", "");
      try {
        const send = (extra) => client.request("/api/model-hub/publish", { method: "POST",
          body: { ...request(), accept_warnings: accept.checked, ...extra } });
        let job;
        try { job = await send({}); } catch (error) {
          // PC-5.3: a training run's model waits for its evaluation gate's "better" verdict (423): the owner may go on
          if (/** @type {any} */ (error).status !== 423) throw error;
          const why = /** @type {Error} */ (error).message;
          if (!await confirmDialog(t("Publish without a better verdict?"), why, t("Publish anyway"))) {
            publishButton.removeAttribute("disabled");
            return;
          }
          job = await send({ anyway: true });
        }
        const status = el("p.model-hub-note", { text: t("Uploading…") });
        result.append(status);
        while (job.state === "running" && body.isConnected) {
          await new Promise((resolve) => setTimeout(resolve, POLL_MS));
          job = await client.request(`/api/model-hub/publish/${encodeURIComponent(job.id)}`);
        }
        if (job.state === "done") {
          status.replaceChildren(el("span", { text: t("Published in {seconds} s: ", { seconds: job.seconds }) }),
            el("a", { href: job.url, target: "_blank", rel: "noopener", text: job.url }));
          showToast(t("Published to Hugging Face"));
        } else if (job.state === "failed") {
          status.textContent = job.error;
          publishButton.removeAttribute("disabled");
        }
      } catch (error) {
        showToast(/** @type {Error} */ (error).message, { error: true });
        publishButton.removeAttribute("disabled");
      }
    });
    footer.replaceChildren(el("button.button", { type: "button", text: t("Close"), onclick: close }), publishButton);
  });
}
