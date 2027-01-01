/**
 * Settings > Integrations: the OAuth2 sign-in of the mail account (owner only; engine/api/routes/integrations/
 * mail_oauth.py). Shown only when the `email` section of config/settings.yaml says `auth: oauth2` (Outlook.com,
 * Microsoft 365, Gmail): the state of the sign-in, the client id (and secret, for a confidential client) of the
 * owner's own app registration, and "Sign in with Microsoft" / "Sign in with Google". The page remembers the flow
 * (MAIL_OAUTH_PENDING) and goes to the provider; the provider sends the browser back to the interface root, where
 * main.js posts the code and the state to /api/email/oauth/complete. No token ever reaches the page.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { askConfirm } from "./dialog.js";
import { fieldError } from "../utils/field_error.js";

export const MAIL_OAUTH_PENDING = "carlegid.mailOAuthPending";

const STATES = {
  signed_in: mark("Signed in"),
  missing: mark("Not signed in"),
  expired: mark("The sign-in expired or was revoked: sign in again"),
  mismatch: mark("The sign-in was made for another provider or tenant: sign in again"),
  invalid: mark("The mail sign-in settings are not valid"),
};

/** Renders the section (nothing for a password account). */
export async function renderMailSignIn(body, client) {
  const section = el("div");
  body.append(section);
  const refresh = async () => {
    let status;
    try { status = await client.request("/api/email/oauth"); } catch (_) { clear(section); return; }
    clear(section);
    if (!status || status.auth !== "oauth2") return;
    section.append(mailSignInCard(status, client, refresh));
  };
  await refresh();
}

function mailSignInCard(status, client, refresh) {
  const label = status.label || "Microsoft";
  const card = el("div.memory-item");
  card.append(
    el("h3", { text: t("Mail account sign-in") }),
    el("div.memory-item-header", {}, [el("span.memory-item-name", { text: label + (status.tenant ? ` (${status.tenant})` : "") }),
      el("span.memory-type", { text: t(STATES[status.state] || STATES.invalid) })]),
    el("p.muted", { text: t("Outlook.com and Microsoft 365 refuse passwords on IMAP and SMTP: CarlEgid signs in with OAuth2. Register an app (Microsoft Entra ID: platform \"Mobile and desktop applications\") with this redirect address: {uri}",
      { uri: `${window.location.origin}/` }) }));
  if (status.problem) card.append(el("p.error-box", { text: status.problem }));
  const clientId = el("input", { autocomplete: "off", placeholder: t("Client id of your OAuth client") });
  const clientSecret = el("input", { type: "password", autocomplete: "off", placeholder: t("Only when the provider needs one") });
  card.append(
    el("label.form-field", {}, [t("Client id"), clientId]),
    el("label.form-field", {}, [t("Client secret"), clientSecret]),
    el("div.form-row", {}, [
      el("button.button.small.primary", { text: t("Sign in with {name}", { name: label }), onclick: async () => {
        if (!clientId.value.trim()) { fieldError(clientId, t("Type the client id first")); return; }
        const secret = clientSecret.value.trim();
        clientSecret.value = "";                                   // never kept in the page
        try { await startMailSignIn(client, clientId.value.trim(), secret); }
        catch (error) { showToast(error.message, { error: true }); }
      } }),
      status.state !== "missing" ? el("button.button.small.danger", { text: t("Sign out"), onclick: async () => {
        if (!(await askConfirm(t("Sign out of the mail account?"), { label: t("Sign out") }))) return;
        try { await client.request("/api/email/oauth", { method: "DELETE" }); refresh(); }
        catch (error) { showToast(error.message, { error: true }); }
      } }) : null,
    ]));
  return card;
}

/** The provider's page, then back to this interface (main.js completes the sign-in). */
export async function startMailSignIn(client, clientId, clientSecret, location = window.location) {
  const answer = await client.request("/api/email/oauth/start", { method: "POST",
    body: { origin: location.origin, client_id: clientId, client_secret: clientSecret } });
  const host = new URL(answer.authorization_url).host;
  if (!(await askConfirm(t("You will now sign in on {host}. Continue?", { host })))) return false;
  try { sessionStorage.setItem(MAIL_OAUTH_PENDING, "1"); } catch (_) { /* storage not available */ }
  location.assign(answer.authorization_url);
  return true;
}

/** Back from the provider's page: code + state posted with this session (main.js calls it once at start). */
export async function completeMailSignIn(client, params) {
  return client.request("/api/email/oauth/complete", { method: "POST",
    body: { state: params.get("state"), code: params.get("code") || "", error: params.get("error") || "" } });
}
