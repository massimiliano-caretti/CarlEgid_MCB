// @ts-check
/**
 * The owner's side of the OAuth sign-in of `carlegid mcp-serve --http` (MCPP-C4; engine/integrations/
 * mcp_authorization.py, routes /api/mcp-serve/oauth/* of engine/api/routes/integrations/mcp_serve.py).
 *
 *  showMcpApproval   an MCP client's /authorize sent the browser here (?mcp_approve=<request id>): the dialog shows
 *                    the name the client gives itself (not verified), where the browser goes after the answer (a
 *                    warning when that is not this computer), the tools it may use (read only, or full if asked) and
 *                    how long the permission lasts; Approve / Deny go to the engine, then the browser follows the
 *                    address it answers (the client, with a code or access_denied). Nothing else can approve: the
 *                    CLI never relays this decision.
 *  renderMcpGrants   Settings: the clients signed in, with revoke (shown only while OAuth is on or a grant is left).
 *
 * Loaded only when needed (main.js when the address carries mcp_approve; settings_integrations.js when Settings
 * opens), with its own translations (interface/i18n/pages/mcp_approval): nothing at start-up.
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { askConfirm, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const PARAM = "mcp_approve";
const SCOPE_LABELS = {
  "mcp:read": mark("Read only: the tools that change nothing"),
  "mcp:full": mark("Full: the offered tools; every action that needs a confirmation still asks"),
};
const SHORT_SCOPES = { "mcp:read": mark("read-only tools"), "mcp:full": mark("all offered tools") };
const DAY_LABELS = { 1: mark("One day only"), 7: mark("7 days"), 30: mark("30 days"), 90: mark("90 days"), 365: mark("1 year") };

/** @param {number} seconds */
function when(seconds) {
  return new Date(seconds * 1000).toLocaleString();
}

/**
 * Opens the approval dialog of the request named in the address (?mcp_approve=...).
 * @param {{request: (path: string, options?: any) => Promise<any>}} client
 */
export async function showMcpApproval(client) {
  const params = new URLSearchParams(location.search);
  const requestId = params.get(PARAM) || "";
  if (!requestId) return;
  await loadPageCatalog("mcp_approval");
  const forget = () => {                                   // the request id never stays in the address bar
    params.delete(PARAM);
    const query = params.toString();
    history.replaceState(null, "", location.pathname + (query ? `?${query}` : "") + location.hash);
  };
  let request;
  try {
    request = await client.request(`/api/mcp-serve/oauth/requests/${encodeURIComponent(requestId)}`);
  } catch (error) {
    const status = /** @type {{status?: number}} */ (error).status;
    if (status === 401 || status === 403) {
      showToast(t("Sign in as the owner of CarlEgid, then open the approval link again."), { error: true });
      return;                                              // the link stays: it works once the owner signs in
    }
    forget();
    showToast(t("This approval request has expired or was already answered."), { error: true });
    return;
  }
  forget();
  let answered = false;
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("An MCP client asks to use CarlEgid"), onClose: () => {
    if (!answered) decide(false);                          // closing the dialog is a refusal: the client hears it
  } }));
  const scopes = request.scopes_allowed.map((scope, index) => el("label.form-row", {}, [
    el("input", { type: "radio", name: "mcp-approval-scope", value: scope, checked: index === 0 }),
    el("span", { text: t(SCOPE_LABELS[scope] || scope) })]));
  const days = /** @type {HTMLSelectElement} */ (el("select", {}, request.grant_days.map((/** @type {number} */ value) =>
    el("option", { value: String(value), text: t(DAY_LABELS[value] || `${value}`), selected: value === request.default_days }))));
  body.append(
    el("p", {}, [el("strong", { text: t("Name it gives itself (not verified): {name}", { name: request.client_name }) })]),
    el("p.muted", { text: t("After your answer the browser goes to {address}.", { address: request.redirect_host }) }),
    request.local ? null : el("p.error-box", { text: t("This address is not on this computer: approve only if you started this connection yourself.") }),
    el("h3", { text: t("Allowed tools") }), ...scopes,
    el("label.form-field", {}, [t("The permission lasts"), days]));

  /** @param {boolean} approve */
  async function decide(approve) {
    answered = true;
    const checked = /** @type {HTMLInputElement | null} */ (body.querySelector("input[name=mcp-approval-scope]:checked"));
    try {
      const answer = await client.request(`/api/mcp-serve/oauth/requests/${encodeURIComponent(requestId)}`, { method: "POST",
        body: { approve, scope: checked ? checked.value : "mcp:read", days: Number(days.value) } });
      close();
      location.assign(answer.redirect);                    // back to the client (its own registered address)
    } catch (error) {
      close();
      showToast(error.status === 404 ? t("This approval request has expired or was already answered.") : error.message, { error: true });
    }
  }
  footer.append(el("button.button", { type: "button", text: t("Deny"), onclick: () => decide(false) }),
    el("button.button.primary", { type: "button", text: t("Approve"), onclick: () => decide(true) }));
}

/**
 * Settings: the MCP clients signed in with OAuth (fills `place`, a node Settings already holds in its order).
 * @param {HTMLElement} place @param {{request: (path: string, options?: any) => Promise<any>}} client
 */
export async function renderMcpGrants(place, client) {
  let view;
  try {
    view = await client.request("/api/mcp-serve/oauth/grants");
  } catch (_) {
    place.remove();                                        // not the owner, or an engine without it
    return;
  }
  if (!view.enabled && !view.grants.length) { place.remove(); return; }
  await loadPageCatalog("mcp_approval");
  /** @param {{enabled: boolean, grants: any[]}} listing */
  const render = (listing) => {
    const rows = listing.grants.map((grant) => el("div.memory-item", {}, [
      el("div", {}, [el("strong", { text: grant.client_name }),
        el("div.muted", { text: [t(SHORT_SCOPES[grant.scope] || grant.scope), t("until {date}", { date: when(grant.expires) }),
          grant.last_used ? t("last used {date}", { date: when(grant.last_used) }) : t("never used yet")].join(" · ") })]),
      el("button.button.small.danger", { type: "button", text: t("Revoke"), onclick: async () => {
        if (!(await askConfirm(t("This client will be signed out at once. Continue?"), { label: t("Revoke"), danger: true }))) return;
        try { render(await client.request(`/api/mcp-serve/oauth/grants/${encodeURIComponent(grant.id)}`, { method: "DELETE" })); }
        catch (error) { showToast(error.message, { error: true }); }
      } }),
    ]));
    place.replaceChildren(el("h3", { text: t("MCP clients signed in with OAuth") }),
      el("p.muted", { text: listing.enabled
        ? t("Programs you approved to use CarlEgid's MCP server (carlegid mcp-serve --http). A revoked one is signed out within 15 seconds.")
        : t("OAuth sign-in is off (integrations.mcp_serve.http_oauth): these permissions are left from before.") }),
      ...(rows.length ? rows : [el("p.muted", { text: t("No client is signed in.") })]));
  };
  render(view);
}
