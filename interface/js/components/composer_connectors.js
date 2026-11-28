// @ts-check
/**
 * The connectors part of the message box's "+" menu (owner only: the routes answer 403 to anybody else, and the part
 * stays out of the menu then). It shows what CarlEgid already has, nothing invented:
 *   native connectors   the ones in use or set up (on, or with a saved secret, an account or an address), each with
 *                       an on / off switch: PUT /api/connectors/{name} {enabled}, the same call as Settings > Native
 *                       connectors (connectors_settings.js). The switch is for every chat: CarlEgid has no
 *                       per-chat connector switch; "Tools of this chat" (project_toolbox.js) narrows the tool groups
 *   MCP connectors      GET /api/mcp/servers: the name and the state (running, disabled, error); no switch, because
 *                       the engine offers none (Settings > Connectors adds, enables a package, removes)
 *   Manage connectors   opens Settings at its Connectors section
 *   Add a connector     the catalogue dialog of Settings (SettingsPanel.addConnector), and From the Internet
 *                       (Agents-W, mcp_web_dialog.js) while Agents-W is on
 * The list is read when the menu opens (two small requests) and fills its place in the open menu.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { switchEntry } from "./composer_menu_core.js";
import { showToast } from "./toast.js";

/** The native connectors worth a line in the menu: on, or already set up once (a secret, an account, an address). */
export function shownConnectors(rows) {
  return (rows || []).filter((row) => row.status === "native"
    && (row.enabled || (row.secret && row.secret !== "none") || row.account || row.url));
}

/** The words of an MCP connector's state. */
export function mcpState(server) {
  if (server.error) return t("error");
  return server.status === "disabled" ? t("off") : t("on");
}

/** On / off of one native connector: the engine's answer is the new state (the same PUT as its Settings dialog). */
export async function setConnectorEnabled(client, name, enabled) {
  const row = await client.request(`/api/connectors/${encodeURIComponent(name)}`, { method: "PUT", body: { enabled } });
  if (row?.enabled && row.problem) showToast(t("not used: {reason}", { reason: row.problem }), { error: true });
  return Boolean(row?.enabled);
}

/** Settings opened at its Connectors section (the heading is found by its translated text). */
export function openConnectorSettings() {
  document.getElementById("open-settings")?.click();
  const heading = [...document.querySelectorAll(".dialog h3, [role='dialog'] h3")]
    .find((node) => node.textContent === t("Connectors"));
  heading?.scrollIntoView({ block: "start" });
}

/** The catalogue dialog of Settings > Connectors (loaded when asked: the settings module is large). */
export async function addConnector(client) {
  const { SettingsPanel } = await import("./settings_panel.js");
  new SettingsPanel(client, () => {}).addConnector(() => showToast(t("Connector added")));
}

export async function addFromInternet(client) {
  const { openMcpWeb } = await import("./mcp_web_dialog.js");
  openMcpWeb(client, () => {});
}

const owner = () => appState.get("config")?.access?.owner !== false;

/** The lines of the "+" menu's connectors section, filled into `holder` once the engine answered. */
export async function fillConnectors(holder, client) {
  let rows = [], servers = [];
  try {
    const [view, mcp] = await Promise.all([client.request("/api/connectors"), client.mcpServers().catch(() => [])]);
    rows = shownConnectors(view?.connectors);
    servers = mcp || [];
  } catch (_) {
    holder.replaceChildren(el("div.composer-menu-note", { text: t("Connectors are not available here") }));
    return;
  }
  const lines = rows.map((row) => switchEntry({ label: row.label, svg: LUCIDE.plug, checked: row.enabled,
    hint: row.summary, toggle: (value) => setConnectorEnabled(client, row.name, value) }));
  for (const server of servers) {
    lines.push(el("button.composer-menu-item.composer-menu-status", { type: "button", role: "menuitem",
      title: t("Manage connectors"), onclick: openConnectorSettings }, [icon(LUCIDE.cable), el("span.composer-menu-label", {
      text: server.name }), el(`span.composer-menu-state.${server.error ? "error" : server.status === "disabled" ? "off" : "on"}`,
      { text: mcpState(server) })]));
  }
  if (!lines.length) lines.push(el("div.composer-menu-note", { text: t("No connector yet.") }));
  holder.replaceChildren(...lines);
}

/** The connectors section of the "+" menu (null for a network user: the connectors belong to the owner). */
export function connectorsSection(client) {
  if (!owner() || !client) return null;
  const holder = el("div.composer-menu-list", {}, [el("div.composer-menu-note", { text: t("Loading...") })]);
  fillConnectors(holder, client);
  const mcpWebOn = document.getElementById("mcp-web")?.classList.contains("enabled");
  return {
    title: t("Connectors (all chats)"),
    items: [
      { node: holder },
      { label: t("Manage connectors"), svg: LUCIDE.settings, run: openConnectorSettings },
      { label: t("Add a connector"), svg: LUCIDE.plus, run: () => addConnector(client) },
      { label: t("From the Internet (Agents-W)"), svg: LUCIDE.globe, run: () => addFromInternet(client), hidden: !mcpWebOn },
    ],
  };
}
