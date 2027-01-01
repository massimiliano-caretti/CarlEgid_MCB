// @ts-check
/**
 * Settings > Hugging Face token (owner only; UNS-D1, engine/domains/science/mlresearch/model_hub/hub_token.py). Built
 * and switched OFF (integrations.huggingface.token_enabled: false): the field is shown, disabled, with a note on how
 * to switch it on. On: the owner pastes a token, it is kept in data/secrets and never shown again (the engine only
 * says whether one is stored), and it goes to huggingface.co only to download a file of a gated repository in the
 * Model Hub. Remove works with the switch off too. Loaded when Settings opens (settings_integrations.js), with the
 * Model Hub's translations: nothing at start-up.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

export const TOKEN_PATH = "/api/model-hub/token";

/**
 * Fills `place` (a node Settings already holds in its order).
 * @param {HTMLElement} place @param {{request: (path: string, options?: any) => Promise<any>}} client
 */
export async function renderHubTokenSettings(place, client) {
  let state;
  try {
    [state] = await Promise.all([client.request(TOKEN_PATH), loadPageCatalog("model_hub")]);
  } catch (_) {
    place.remove();                                    // not the owner, or an engine without it
    return;
  }
  const input = /** @type {HTMLInputElement} */ (el("input", { type: "password", autocomplete: "off", spellcheck: "false",
    placeholder: "hf_...", "aria-label": t("Hugging Face token") }));
  const save = /** @type {HTMLButtonElement} */ (el("button.button.small", { type: "button", text: t("Save") }));
  const remove = /** @type {HTMLButtonElement} */ (el("button.button.small", { type: "button", text: t("Remove") }));
  const status = el("p.muted");
  const note = el("p.muted");
  const send = async (method, body) => {
    try {
      render(await client.request(TOKEN_PATH, { method, ...(body ? { body } : {}) }));
      input.value = "";
      showToast(method === "PUT" ? t("Saved") : t("Removed"));
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  save.addEventListener("click", () => { if (input.value.trim()) send("PUT", { token: input.value.trim() }); });
  remove.addEventListener("click", () => send("DELETE"));
  /** @param {{enabled: boolean, stored: boolean}} view */
  const render = (view) => {
    state = view;
    input.disabled = save.disabled = !view.enabled;
    remove.disabled = !view.stored;
    place.classList[view.enabled ? "remove" : "add"]("is-off");     // the dimmed look of a feature built and off
    status.textContent = view.stored ? t("A token is stored (it is never shown again).") : t("No token stored.");
    note.textContent = view.enabled
      ? t("Sent to huggingface.co only to download a file of a gated repository in the Model Hub; searches and every other request carry none.")
      : t("Built, switched off: nothing is stored or sent, the Model Hub works as before. To use it, set integrations.huggingface.token_enabled: true in config/settings.local.yaml and restart.");
  };
  place.replaceChildren(el("h3", { text: t("Hugging Face token") }), note,
    el("div.form-row", { style: "align-items: end" }, [el("label.form-field", {}, [t("Hugging Face token"), input]), save, remove]),
    status);
  render(state);
}
