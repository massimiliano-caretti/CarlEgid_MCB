/**
 * Settings > Connectors > "From the Internet (Agents-W)" (engine/api/routes/integrations/mcp_web.py; the owner,
 * 2026-10-24): add an MCP server of the Internet in two ways.
 *   Registry  search the official MCP registry; each result says how it is reached, whether it needs a key and
 *             whether it mentions a price; "Add" asks for the keys it needs, shows the download size of a package
 *             (installed into the local MCP_W folder) and adds it.
 *   Address   an https address, Streamable HTTP or the legacy SSE transport, optional headers (an API key, one
 *             "Name: value" per line); "Test" connects without saving (handshake, tools, timing).
 * Every added connector asks before every use unless chosen otherwise, and starts on demand.
 */

import { t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { askText, confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { fieldError } from "../utils/field_error.js";

/** {name: value} of "Name: value" lines (empty lines and lines without ":" are ignored). */
export function parseHeaders(text) {
  const headers = {};
  for (const line of String(text || "").split("\n")) {
    const at = line.indexOf(":");
    if (at > 0 && line.slice(at + 1).trim()) headers[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return headers;
}

/** The badges of a registry result: key, price. */
export function serverBadges(server) {
  const badges = [server.free ? t("no key needed") : t("needs {names}", { names: (server.needs || []).join(", ") || t("a key") })];
  if (server.priced) badges.push(t("mentions a price"));
  return badges;
}

function megabytes(bytes) {
  return bytes ? t("{size} MB", { size: (bytes / 1048576).toFixed(1) }) : t("size not published");
}

export function openMcpWeb(client, refresh) {
  const { close, body } = openDialog({ title: t("Add an MCP server from the Internet (Agents-W)") });
  const permission = el("select", {}, [el("option", { value: "ask", text: t("Ask before every use") }),
    el("option", { value: "auto", text: t("Use without asking") })]);
  const agents = el("input", { placeholder: t("e.g. mlresearch, travel (empty: only CarlEgid; * = every agent)") });
  const agentList = () => agents.value.split(",").map((name) => name.trim()).filter(Boolean);
  const added = (servers) => { refresh(servers); showToast(t("Connector added")); close(); };

  // --- Registry ------------------------------------------------------------------------------------------------
  const query = el("input", { placeholder: t("What should it do? e.g. weather, maps, translation") });
  const results = el("div");
  const search = async () => {
    clear(results);
    results.append(el("p.muted", { text: t("Searching the MCP registry…") }));
    let found;
    try {
      found = await client.request(`/api/mcp-web/search?q=${encodeURIComponent(query.value.trim())}&limit=12`);
    } catch (error) { clear(results); results.append(el("p.error-box", { text: error.message })); return; }
    clear(results);
    if (!found.servers.length) results.append(el("p.muted", { text: t("No MCP server found: try other words (in English).") }));
    for (const server of found.servers) {
      const usable = !server.plan.problem;
      results.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: server.title || server.name }),
          ...serverBadges(server).map((badge) => el("span.memory-type", { text: badge })),
          usable ? el("button.button.small.primary", { text: t("Add"), onclick: () => addFromRegistry(server) }) : null,
        ]),
        el("div.memory-item-description", { text: `${server.description} (${server.name} v${server.version}` +
          `${server.plan.how ? `, ${server.plan.how}` : ""})` + (usable ? "" : ` — ${server.plan.problem}`) }),
      ]));
    }
  };
  query.addEventListener("keydown", (event) => { if (event.key === "Enter") search(); });

  const addFromRegistry = async (server) => {
    let plan;
    try {
      plan = await client.request(`/api/mcp-web/plan?server=${encodeURIComponent(server.name)}&how=${encodeURIComponent(server.plan.how)}`);
    } catch (error) { showToast(error.message, { error: true }); return; }
    const values = {};
    for (const secret of plan.secrets || []) {
      const value = await askText(server.title || server.name,
        t("{name} needs {field} (stored only on this computer):", { name: server.title || server.name, field: secret }), { secret: true });
      if (!value) return;
      values[secret] = value;
    }
    const where = plan.how === "remote" ? plan.url : plan.folder;
    const ok = await confirmDialog(t("Add the MCP server {name}", { name: server.title || server.name }),
      plan.how === "remote" ? t("A remote address: nothing is downloaded ({where}).", { where })
        : t("Installed into {where}. Download: {size} (the package itself; its dependencies come on top).", { where, size: megabytes(plan.size_bytes) }),
      t("Add"));
    if (!ok) return;
    try {
      added(await client.request("/api/mcp-web/add", { method: "POST",
        body: { server: server.name, how: plan.how, values, permission: permission.value, agents: agentList() } }));
    } catch (error) { showToast(error.message, { error: true }); }
  };

  // --- Address -------------------------------------------------------------------------------------------------
  const url = el("input", { placeholder: "https://search.parallel.ai/mcp", autocomplete: "off" });
  const transport = el("select", {}, [el("option", { value: "streamable-http", text: "Streamable HTTP" }),
    el("option", { value: "sse", text: t("SSE (older servers)") })]);
  const headers = el("textarea", { rows: 2, placeholder: "Authorization: Bearer …", autocomplete: "off" });
  const name = el("input", { placeholder: t("Short name, e.g. github") });
  const report = el("div");
  const address = () => ({ url: url.value.trim(), transport: transport.value, headers: parseHeaders(headers.value) });
  const test = async () => {
    clear(report);
    report.append(el("p.muted", { text: t("Connecting…") }));
    try {
      const result = await client.request("/api/mcp-web/test", { method: "POST", body: address() });
      clear(report);
      report.append(el(result.ok ? "p.muted" : "p.error-box", { text: result.ok
        ? t("Connected: {count} tools ({names})", { count: (result.tools || []).length, names: (result.tools || []).slice(0, 8).join(", ") })
        : (result.error || t("The connection failed")) }));
    } catch (error) { clear(report); report.append(el("p.error-box", { text: error.message })); }
  };
  const addAddress = async () => {
    if (!name.value.trim()) { fieldError(name, t("Give the connector a short name")); return; }
    try {
      added(await client.request("/api/mcp-web/add", { method: "POST",
        body: { ...address(), name: name.value.trim().toLowerCase(), permission: permission.value, agents: agentList() } }));
    } catch (error) { showToast(error.message, { error: true }); }
  };

  body.append(
    el("p.muted", { text: t("Servers of the Internet: their descriptions and answers are written by others and are untrusted. Each added connector asks before every use unless you choose otherwise, and starts only when it is used.") }),
    el("label.form-field", {}, [t("Permission"), permission]),
    el("label.form-field", {}, [t("Agents that may use it too"), agents]),
    el("h4", { text: t("Search the official MCP registry") }),
    el("div.form-row", {}, [query, el("button.button", { text: t("Search"), onclick: search })]), results,
    el("h4", { text: t("Or an address") }),
    el("div.form-grid", {}, [el("label.form-field", {}, [t("Server address"), url]), el("label.form-field", {}, [t("Transport"), transport]),
      el("label.form-field", {}, [t("Headers (optional, one \"Name: value\" per line)"), headers]), el("label.form-field", {}, [t("Name"), name])]),
    el("div.form-row", {}, [el("button.button", { text: t("Test the connection"), onclick: test }),
      el("button.button.primary", { text: t("Add"), onclick: addAddress })]), report,
  );
  query.focus();
}
