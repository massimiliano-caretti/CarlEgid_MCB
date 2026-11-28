// @ts-check
/**
 * Settings > Artifacts (owner only, /api/artifact-policy; engine/assistant/artifacts/runtime/policy.py): what the
 * pages of artifacts may do everywhere, for the two capabilities the owner decides:
 *   Pages that ask CarlEgid         ask (decide for each artifact at its first use: the default, as before) | never
 *   Pages that read connectors      the same
 * "Never" refuses them for every artifact; the decisions taken per artifact are kept and count again with "ask".
 * Below, "Always allowed": the capabilities this account always allows an artifact's page (GET /api/artifact-grants,
 * runtime/grants.py), each with Revoke (the page asks again at its next use).
 * The engine validates and saves the choice; this section only builds the request and shows the answer.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { capabilityLabel } from "./artifact_consent.js";

export const POLICY_PATH = "/api/artifact-policy";
export const GRANTS_PATH = "/api/artifact-grants";
const ROWS = [
  { name: "ask", label: mark("Pages that ask CarlEgid"),
    hint: mark("A page sends CarlEgid a question (one model call without tools) and shows the answer.") },
  { name: "connectors", label: mark("Pages that read your connectors"),
    hint: mark("A page reads live data (tasks, calendar, issues...) through a connector, read-only, with your account.") },
];
const CHOICE_LABELS = { ask: mark("Ask me for each artifact"), never: mark("Never") };

/**
 * The section. @param {HTMLElement} container @param {{request: (path: string, options?: any) => Promise<any>}} client
 */
export async function renderArtifactSettings(container, client) {
  const section = el("div.artifact-settings");
  container.append(el("h3", { text: t("Artifacts") }),
    el("p.muted", { text: t("What the pages of your artifacts may do. With \"Ask me\" you decide for each artifact the first time it tries; \"Never\" refuses it for every artifact.") }),
    section);
  /** @param {any} view */
  const render = (view) => {
    section.replaceChildren(...ROWS.map((row) => {
      const select = /** @type {HTMLSelectElement} */ (el("select", { "aria-label": t(row.label) },
        (view.choices || ["ask", "never"]).map((/** @type {string} */ value) => el("option", {
          value, text: t(CHOICE_LABELS[value] || value), selected: value === view[row.name] }))));
      select.addEventListener("change", async () => {
        select.disabled = true;
        try {
          render(await client.request(POLICY_PATH, { method: "PUT", body: { [row.name]: select.value } }));
          showToast(t("Saved"));
        } catch (failure) {
          showToast(String(/** @type {Error} */ (failure).message || failure), { error: true });
          select.disabled = false;
        }
      });
      return el("div.form-row", {}, [el("label", {}, [el("span", { text: t(row.label) }), select]),
        el("p.muted", { text: t(row.hint) })]);
    }));
  };
  try {
    render(await client.request(POLICY_PATH));
  } catch (failure) {
    section.append(el("p.error-box", { text: String(/** @type {Error} */ (failure).message || failure) }));
  }
  const grants = el("div.artifact-grants");
  container.append(el("h4", { text: t("Always allowed") }), grants);
  await renderGrants(grants, client);
}

/**
 * The capabilities always allowed to artifacts' pages, each revocable. @param {HTMLElement} box
 * @param {{request: (path: string, options?: any) => Promise<any>}} client
 */
export async function renderGrants(box, client) {
  /** @param {any[]} rows */
  const draw = (rows) => {
    if (!rows.length) {
      box.replaceChildren(el("p.muted", { text: t("No artifact is always allowed anything: a page asks before it uses your data, comments or files.") }));
      return;
    }
    box.replaceChildren(el("ul.artifact-grant-list", {}, rows.map((row) => el("li.artifact-grant", {}, [
      el("span", { text: `${row.title || t("Artifact")} · ${capabilityLabel(row.capability)}` }),
      el("button.button.small", { type: "button", text: t("Revoke"), onclick: async () => {
        try {
          const path = `${GRANTS_PATH}/${encodeURIComponent(row.artifact_id)}/${encodeURIComponent(row.capability)}`;
          draw((await client.request(path, { method: "DELETE" }))?.grants || []);
          showToast(t("Revoked: it asks again next time"));
        } catch (failure) { showToast(String(/** @type {Error} */ (failure).message || failure), { error: true }); }
      } })]))));
  };
  try {
    draw((await client.request(GRANTS_PATH))?.grants || []);
  } catch (failure) {
    box.replaceChildren(el("p.error-box", { text: String(/** @type {Error} */ (failure).message || failure) }));
  }
}
