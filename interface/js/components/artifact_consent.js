// @ts-check
/**
 * "Allow / Always allow" before a page's first use of a capability it asks for (the owner, 2026-11-16;
 * engine/assistant/artifacts/runtime/grants.py). The engine names in the runtime info the capabilities to ask about
 * (`consent`: a page or a React app's data, comments, files, chat files, voices; never CarlEgid's own kinds):
 *
 *   Allow          this opening of the page only (asked again next time)
 *   Always allow   kept for this artifact and account (PUT .../runtime/grants/{capability}); Settings > Artifacts
 *                  lists it and revokes it
 *   Cancel         the call is refused, nothing is kept
 *
 *   ensureConsent(bridge, info, capability)   resolves when allowed, else throws the bridge's refusal
 */

import { mark, t } from "../i18n/index.js";

export const CAPABILITY_LABELS = {
  db: mark("its shared data"), comments: mark("comments"), files: mark("files (add and save)"),
  chat_files: mark("the files of its chat"), speech: mark("CarlEgid's voices"), ask: mark("questions to CarlEgid"),
  connectors: mark("your connectors"),
};

/** The words of a capability. @param {string} name */
export function capabilityLabel(name) {
  return CAPABILITY_LABELS[name] ? t(CAPABILITY_LABELS[name]) : name;
}

/**
 * The question (the dialog is loaded only then). @param {string} title @param {string} capability
 * @returns {Promise<"once"|"always"|"">}
 */
export async function askConsent(title, capability) {
  const { openDialog } = await import("./dialog.js");
  const { el } = await import("../utils/dom.js");
  return new Promise((resolve) => {
    let answer = /** @type {"once"|"always"|""} */ ("");
    const { close, body, footer } = openDialog(/** @type {any} */ ({
      title: t("Let this artifact use {capability}?", { capability: capabilityLabel(capability) }), onClose: () => resolve(answer) }));
    body.append(el("p", { text: t("The page \"{title}\" wants to use {capability}. \"Always allow\" keeps the choice for this artifact: you can revoke it in Settings > Artifacts.",
      { title: title || t("Artifact"), capability: capabilityLabel(capability) }) }));
    const pick = (value) => { answer = value; close(); };
    footer.append(
      el("button.button", { type: "button", text: t("Cancel"), onclick: () => pick("") }),
      el("button.button", { type: "button", text: t("Allow"), onclick: () => pick("once") }),
      el("button.button.primary", { type: "button", text: t("Always allow"), onclick: () => pick("always") }));
  });
}

/**
 * @param {{artifactId: string, title: string, consented: Set<string>, call: (path: string, options?: any) => Promise<any>,
 *          confirmConsent: (title: string, capability: string) => Promise<string>}} bridge
 * @param {{consent?: string[]}} info
 * @param {string|null} capability
 */
export async function ensureConsent(bridge, info, capability) {
  if (!capability || !(info.consent || []).includes(capability) || bridge.consented.has(capability)) return;
  const waiting = pending.get(bridge) || new Map();      // two calls at once: one question
  pending.set(bridge, waiting);
  if (!waiting.has(capability)) {
    waiting.set(capability, decide(bridge, capability).finally(() => waiting.delete(capability)));
  }
  return waiting.get(capability);
}

/** @type {WeakMap<object, Map<string, Promise<void>>>} */
const pending = new WeakMap();

/** @param {any} bridge @param {string} capability */
async function decide(bridge, capability) {
  const answer = await bridge.confirmConsent(bridge.title, capability);
  if (!answer) {
    const error = /** @type {Error & {status?: number}} */ (new Error(t("Not allowed: {capability}", { capability: capabilityLabel(capability) })));
    error.status = 403;
    throw error;
  }
  if (answer === "always") {
    await bridge.call(`/api/artifacts/${encodeURIComponent(bridge.artifactId)}/runtime/grants/${encodeURIComponent(capability)}`,
      { method: "PUT", body: { always: true } });
  }
  bridge.consented.add(capability);
}
