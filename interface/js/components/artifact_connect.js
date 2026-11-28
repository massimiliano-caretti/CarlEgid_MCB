// @ts-check
/**
 * "Connect a connector" (the artifacts page's "+" menu and a card's "…" menu): an interactive artifact reads live data
 * through one of CarlEgid's connectors, the `connectors` capability (engine/assistant/artifacts/runtime/connectors.py).
 * The owner only: the connectors are his (GET /api/connectors answers 403 to anybody else).
 *
 *   the artifact    given, or chosen among the user's own (a select at the top)
 *   the connectors  the ones on in CarlEgid (Settings > Connectors), each with a switch "Connected" and "Also for the
 *                   people I share it with" (off by default)
 *   connecting      PUT /api/artifacts/{id} {capabilities: {..., connectors: [..., name]}} (a new version that only
 *                   declares it), then the owner's grant PUT .../runtime/permissions/connectors/{name}
 *   disconnecting   the grant taken back and the name out of the declaration
 *   then            "Ask CarlEgid to use it": a chat whose message box asks to make the page read it
 * The page calls carlegid.connectors.call(name, operation, args): reads only, checked by the engine at every call.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { announceChange, artifactsApi } from "./artifacts_api.js";
import { startChatWith } from "./artifact_chat_actions.js";
import { openConnectorSettings } from "./composer_connectors.js";

/** The connector names an artifact declares (the same reading as the engine's declared_connectors). @param {any} artifact */
export function declaredConnectors(artifact) {
  let raw = artifact?.capabilities?.connectors;
  if (raw && typeof raw === "object" && !Array.isArray(raw)) raw = Array.isArray(raw.names) ? raw.names : Object.keys(raw).filter((name) => raw[name]);
  if (typeof raw === "string") raw = [raw];
  return Array.isArray(raw) ? [...new Set(raw.map((name) => String(name || "").trim().toLowerCase()).filter(Boolean))] : [];
}

/** The capabilities with `name` added to (or taken out of) the connectors. */
export function withConnector(capabilities, name, on) {
  const names = declaredConnectors({ capabilities }).filter((one) => one !== name);
  if (on) names.push(name);
  const next = { ...(capabilities || {}) };
  if (names.length) next.connectors = names; else delete next.connectors;
  return next;
}

/** The connectors an artifact may use: on in CarlEgid, with their tool registered. @param {any[]} rows */
export function usableConnectors(rows) {
  return (rows || []).filter((row) => row && row.status === "native" && row.enabled && row.tool);
}

/** The request "Ask CarlEgid to use it" puts in the message box. */
export function connectRequest(artifact, row) {
  return t("Update the artifact \"{title}\" (id {id}) so that its page reads live data from the {connector} connector with carlegid.connectors.call(\"{name}\", operation, args): ",
    { title: artifact.title || artifact.id, id: artifact.id, connector: row.label, name: row.name });
}

/**
 * Opens the dialog.
 * @param {any} client
 * @param {any} [artifact] the artifact (a list row or a record); none: chosen in the dialog
 */
export async function openConnectDialog(client, artifact = null) {
  const { close, body, footer } = openDialog(/** @type {any} */ ({ title: t("Connect a connector") }));
  body.classList.add("artifact-connect-body");
  body.append(el("p.muted", { text: t("Loading...") }));
  let rows = [], mine = [];
  try {
    [rows, mine] = await Promise.all([
      client.request("/api/connectors").then((view) => usableConnectors(view?.connectors)),
      artifact ? Promise.resolve([]) : artifactsApi.list(client, { scope: "mine" }),
    ]);
  } catch (error) {
    body.replaceChildren(el("p.error-box", { text: error.status === 403 ? t("Only the owner of CarlEgid can connect connectors.") : error.message }));
    return { close };
  }
  const state = { artifact: artifact || mine[0] || null, grants: /** @type {any[]} */ ([]) };
  const lead = el("p.artifact-connect-lead", { text: t("The page of the artifact can then read live data through the connector, with your account. It only reads: nothing is ever changed.") });
  const picker = artifact ? null : el("select.artifact-connect-select", { "aria-label": t("Artifact"),
    onchange: () => { state.artifact = mine.find((item) => item.id === picker.value) || null; refresh(); } },
  mine.map((item) => el("option", { value: item.id, text: item.title || item.id })));
  const list = el("div.artifact-connect-list", { role: "list" });
  body.replaceChildren(...[lead, picker ? el("label.artifact-connect-field", {}, [el("span", { text: t("Artifact") }), picker]) : null, list]
    .filter((node) => node !== null));
  footer.append(el("button.button", { type: "button", text: t("Manage connectors"), onclick: () => { close(); openConnectorSettings(); } }),
    el("button.button.primary", { type: "button", text: t("Done"), onclick: () => close() }));

  const toggle = async (row, on, shared) => {
    const current = state.artifact;
    try {
      if (on && !declaredConnectors(current).includes(row.name)) {
        const updated = await artifactsApi.publishCapabilities(client, current.id, withConnector(current.capabilities, row.name, true),
          t("Connected to {connector}", { connector: row.label }));
        state.artifact = { ...current, ...(updated?.artifact || updated) };
      }
      await artifactsApi.decideConnector(client, state.artifact.id, row.name, on, on ? shared : false);
      if (!on && declaredConnectors(current).includes(row.name)) {
        const updated = await artifactsApi.publishCapabilities(client, current.id, withConnector(current.capabilities, row.name, false),
          t("Disconnected from {connector}", { connector: row.label }));
        state.artifact = { ...current, ...(updated?.artifact || updated) };
      }
      showToast(on ? t("{connector} connected to \"{title}\"", { connector: row.label, title: state.artifact.title })
        : t("{connector} disconnected", { connector: row.label }));
      announceChange({ id: state.artifact.id });
    } catch (error) { showToast(error.message, { error: true }); }
    refresh();
  };
  const line = (row) => {
    const grant = state.grants.find((item) => item.name === row.name);
    const connected = Boolean(grant && grant.allowed === "allowed" && declaredConnectors(state.artifact).includes(row.name));
    const sharedToo = Boolean(grant && grant.shared === "allowed");
    const shared = el("input", { type: "checkbox", checked: sharedToo, disabled: !connected,
      onchange: () => toggle(row, true, shared.checked) });
    const main = el("input", { type: "checkbox", role: "switch", checked: connected, "aria-label": t("Connected"),
      onchange: () => toggle(row, main.checked, shared.checked) });
    return el(`div.artifact-connect-row${connected ? ".on" : ""}`, { role: "listitem" }, [
      el("span.artifact-connect-icon", { "aria-hidden": "true" }, [icon(LUCIDE.plug)]),
      el("div.artifact-connect-text", {}, [
        el("strong", { text: row.label }), el("span.muted", { text: row.summary || "" }),
        el("label.artifact-connect-shared", {}, [shared, el("span", { text: t("Also for the people I share it with") })]),
        connected ? el("button.artifacts-link", { type: "button", text: t("Ask CarlEgid to use it"),
          onclick: () => { close(); startChatWith(connectRequest(state.artifact, row)); } }) : null,
      ]),
      el("label.artifact-connect-switch", { title: t("Connected") }, [main, el("span", { "aria-hidden": "true" })]),
    ]);
  };
  const refresh = async () => {
    if (!state.artifact) { list.replaceChildren(el("p.muted", { text: t("Make an artifact first: then connect it here.") })); return; }
    if (!rows.length) { list.replaceChildren(el("p.muted", { text: t("No connector is on in CarlEgid yet: turn one on in Settings > Connectors.") })); return; }
    state.grants = declaredConnectors(state.artifact).length ? await artifactsApi.grants(client, state.artifact.id).catch(() => []) : [];
    list.replaceChildren(...rows.map(line));
  };
  await refresh();
  return { close };
}
