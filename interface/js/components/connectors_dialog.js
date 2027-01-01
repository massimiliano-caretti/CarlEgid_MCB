/**
 * The dialog of one native connector (Settings > Native connectors, connectors_settings.js): on / off, the address of
 * a self-hosted service, the account, the options its address reads, writes yes / no (never offered for a read-only
 * entry such as Stripe or Shopify), the reads' permission (ask, or trusted reads: no dialog; the writes always ask),
 * the secret (written by the engine to data/secrets/connector_<name>, mode 600, never sent back: the field only sets
 * or replaces it) and, for the OAuth services, the sign-in with the owner's own OAuth client.
 *
 * The sign-in: the engine answers the provider's page (PKCE S256, a state bound to this account); this tab remembers
 * the connector (CONNECTOR_OAUTH_PENDING) and goes there; the provider sends the browser back to this interface,
 * where main.js posts the code and the state to /api/connectors/oauth/complete.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { askConfirm, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

/** sessionStorage key: the connector whose OAuth sign-in this tab started (main.js completes it on return). */
export const CONNECTOR_OAUTH_PENDING = "carlegid.connectorOAuthPending";

const path = (row, tail = "") => `/api/connectors/${encodeURIComponent(row.name)}${tail}`;

/** The settings typed in the dialog, as PUT /api/connectors/{name} takes them. */
export function collectChanges(row, fields) {
  const options = {};
  for (const [name, input] of Object.entries(fields.options)) {
    if (input.value.trim()) options[name] = input.value.trim();
  }
  const changes = { enabled: fields.enabled.checked, permission: fields.permission.value, options };
  if (fields.url) changes.url = fields.url.value.trim();
  if (fields.account) changes.account = fields.account.value.trim();
  if (fields.verify) changes.verify_tls = fields.verify.checked;
  if (fields.writes) changes.writes = fields.writes.checked;
  return changes;
}

function optionInput(row, name) {
  const current = row.options[name] ?? "";
  const choices = row.choices[name];
  if (choices) {
    return el("select", {}, [el("option", { value: "", text: t("Default") }),
      ...choices.map((value) => el("option", { value, text: value, selected: current === value }))]);
  }
  return el("input", { value: current, placeholder: row.defaults[name] || "" });
}

/** Opens the dialog; `redraw(row)` receives the connector's new state after each change. */
export function openConnectorDialog(row, client, redraw) {
  const { close, body, footer } = openDialog({ title: t("{name} connector", { name: row.label }) });
  const act = async (handler) => {
    try {
      const next = await handler();
      if (next) { redraw(next); showToast(t("Saved")); }
      return next;
    } catch (error) { showToast(error.message, { error: true }); return null; }
  };
  const fields = { options: {} };
  fields.enabled = el("input", { type: "checkbox", checked: row.enabled });
  const grid = [el("label.weekday", {}, [fields.enabled, t("Turn on")])];
  if (row.self_hosted) {
    fields.url = el("input", { value: row.url, placeholder: row.default_url || "https://" });
    fields.verify = el("input", { type: "checkbox", checked: row.verify_tls });
    grid.push(el("label.form-field", {}, [t("Address"), fields.url]),
      el("label.weekday", {}, [fields.verify, t("Check the https certificate")]));
  }
  if (row.account_hint || row.auth === "basic") {
    fields.account = el("input", { value: row.account, placeholder: row.account_hint || "" });
    grid.push(el("label.form-field", {}, [t("Account"), fields.account]));
  }
  for (const name of row.options_known) {
    fields.options[name] = optionInput(row, name);
    grid.push(el("label.form-field", {}, [name, fields.options[name]]));
  }
  const profiles = Object.entries(row.profiles || {});
  if (profiles.length) {
    grid.push(el("h4", { text: t("Profiles") }),
      el("p.muted", { text: t("Several stores behind this connector, edited in settings.yaml (options.profiles); each one has its own secret.") }),
      ...profiles.map(([name, profile]) => el("p", { text: t("{name}: {trust}, {secret} ({variable})", {
        name, trust: profile.permission === "auto" ? t("Trusted reads: no dialog") : t("Ask before each read"),
        secret: { env: t("set in the environment"), file: t("secret saved") }[profile.secret] || t("no secret"),
        variable: profile.secret_env }) })));
  }
  if (row.has_writes && !row.read_only) {
    fields.writes = el("input", { type: "checkbox", checked: row.writes });
    grid.push(el("label.weekday", {}, [fields.writes, t("Allow its writes (each one asks you, every time)")]));
  } else if (row.read_only) {
    grid.push(el("p.muted", { text: t("Read-only in CarlEgid: nothing can be changed from here.") }));
  }
  fields.permission = el("select", {}, [
    el("option", { value: "ask", text: t("Ask before each read"), selected: row.permission !== "auto" }),
    el("option", { value: "auto", text: t("Trusted reads: no dialog"), selected: row.permission === "auto" }),
  ]);
  grid.push(el("label.form-field", {}, [t("Reads"), fields.permission]),
    el("p.muted", { text: t("Writes always ask, on every call. An entry for this tool in agent.permissions wins.") }));
  body.append(el("p.muted", { text: row.summary }), el("div.form-grid", {}, grid));
  if (row.needs_secret) body.append(secretSection(row, client, act));
  if (row.oauth) body.append(signInSection(row, client));
  footer.append(el("button.button", { text: t("Close"), onclick: close }),
    el("button.button.primary", { text: t("Save"), onclick: async () => {
      if (await act(() => client.request(path(row), { method: "PUT", body: collectChanges(row, fields) }))) close();
    } }));
}

function secretSection(row, client, act) {
  const secret = el("input", { type: "password", autocomplete: "off",
    placeholder: row.secret === "none" ? row.secret_hint || t("Secret") : t("Saved: paste a new one to replace it") });
  const notes = [row.secret === "env" ? t("The environment variable {variable} is set: it wins over a saved secret.",
    { variable: row.secret_env }) : row.secret === "file" ? t("secret saved") : t("no secret")];
  return el("div.form-grid", {}, [
    el("h4", { text: t("Secret") }),
    el("label.form-field", {}, [row.secret_hint || t("Secret"), secret]),
    el("p.muted", { text: notes.join(" · ") }),
    el("div.form-row", {}, [
      el("button.button.small", { text: t("Save the secret"), onclick: async () => {
        const value = secret.value.trim();
        if (!value) return;
        secret.value = "";                                     // never kept in the page
        await act(() => client.request(path(row, "/secret"), { method: "PUT", body: { secret: value } }));
      } }),
      row.secret === "file" ? el("button.button.small.danger", { text: t("Remove the secret"), onclick: async () => {
        if (!(await askConfirm(t("Remove the secret of {name}?", { name: row.label }), { label: t("Remove the secret"), danger: true }))) return;
        await act(() => client.request(path(row, "/secret"), { method: "DELETE" }));
      } }) : null,
    ]),
  ]);
}

/** Sign-in with the owner's OAuth client: the provider's page, then back to this interface (main.js). */
export async function startConnectorSignIn(row, client, clientId, clientSecret, location = window.location) {
  const answer = await client.request(path(row, "/oauth/start"), { method: "POST",
    body: { origin: location.origin, client_id: clientId, client_secret: clientSecret } });
  const host = new URL(answer.authorization_url).host;
  if (!(await askConfirm(t("You will now sign in on {host}. Continue?", { host })))) return false;
  try { sessionStorage.setItem(CONNECTOR_OAUTH_PENDING, row.name); } catch (_) { /* storage not available */ }
  location.assign(answer.authorization_url);
  return true;
}

function signInSection(row, client) {
  const clientId = el("input", { autocomplete: "off", placeholder: t("Client id of your OAuth client") });
  const clientSecret = el("input", { type: "password", autocomplete: "off", placeholder: t("Only when the provider needs one") });
  return el("div.form-grid", {}, [
    el("h4", { text: t("Sign in") }),
    el("p.muted", { text: t("Create an OAuth client at the provider and register this redirect address: {uri}",
      { uri: `${window.location.origin}/` }) }),
    el("label.form-field", {}, [t("Client id"), clientId]),
    el("label.form-field", {}, [t("Client secret"), clientSecret]),
    el("div.form-row", {}, [el("button.button.small.primary", { text: t("Sign in with {name}", { name: row.label }),
      onclick: async () => {
        if (!clientId.value.trim()) { fieldError(clientId, t("Type the client id first")); return; }
        try { await startConnectorSignIn(row, client, clientId.value.trim(), clientSecret.value.trim()); }
        catch (error) { showToast(error.message, { error: true }); }
      } })]),
  ]);
}

/** Back from the provider's page: code + state posted with this session (main.js calls it once at start). */
export async function completeConnectorSignIn(client, params) {
  return client.request("/api/connectors/oauth/complete", { method: "POST",
    body: { state: params.get("state"), code: params.get("code") || "", error: params.get("error") || "" } });
}
