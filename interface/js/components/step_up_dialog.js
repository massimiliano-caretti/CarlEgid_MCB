// @ts-check
/**
 * SR26-06: "Confirm it's you". A sensitive change (accounts and roles, API keys, connector credentials, the full backup)
 * made from an account signed in from the network more than 10 minutes ago asks for the password again: POST
 * /api/auth/verify, then api/step_up.js repeats the change. A wrong password stays in the dialog with its reason under
 * the field; Cancel leaves the change undone and its error is shown as before. One dialog at a time: changes refused
 * together wait for the same answer. Never opened by the chat, and the chat bar is not touched.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { fieldError } from "../utils/field_error.js";
import { ICONS } from "../utils/icons.js";
import { dialogLayer, openDialog } from "./dialog.js";

/** @type {Promise<boolean> | null} */
let pending = null;

/**
 * Asks for the password and confirms it with the engine; true when the change can be sent again.
 * @param {any} client the EngineClient
 * @returns {Promise<boolean>}
 */
export function askStepUp(client) {
  if (!dialogLayer()) return Promise.resolve(false);
  if (!pending) pending = prompt(client).finally(() => { pending = null; });
  return pending;
}

/** @param {any} client */
function prompt(client) {
  return new Promise((resolve) => {
    let confirmed = false;
    const { close, body, footer, dialog } = openDialog(/** @type {any} */ ({ title: t("Confirm it's you"),
      onClose: () => resolve(confirmed) }));
    dialog.classList.add("step-up-dialog");
    const password = /** @type {HTMLInputElement} */ (el("input", {
      type: "password", autocomplete: "current-password", "aria-label": t("Password"), spellcheck: "false" }));
    const confirm = /** @type {HTMLButtonElement} */ (el("button.button.primary", { text: t("Confirm") }));
    const send = async () => {
      if (!password.value) { fieldError(password, t("Enter your password")); return; }
      confirm.disabled = true;
      try {
        await client.request("/api/auth/verify", { method: "POST", body: { password: password.value } });
        confirmed = true;
        close();
      } catch (error) {
        password.select?.();
        fieldError(password, /** @type {Error} */ (error).message);
      } finally {
        confirm.disabled = false;
      }
    };
    confirm.addEventListener("click", send);
    password.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); send(); } });
    body.append(
      el("p.step-up-lead", {}, [icon(ICONS.shield), el("span", {
        text: t("This change needs a recent sign-in. Enter your password again: it will not be asked again for 10 minutes.") })]),
      password,
      el("p.step-up-note", { text: t("Signed in through your organisation? Sign out and sign in again, then repeat the change.") }),
    );
    footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), confirm);
  });
}
