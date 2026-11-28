/**
 * Settings > Plugins (owner only, /api/plugins; engine/integrations/plugins/): Claude Code-compatible plugins.
 *
 *   Install    from a local folder, a git repository (https) or a marketplace (folder or git): a download is
 *              always confirmed first; the preview lists every command, agent, skill, hook (with its exact command
 *              line) and MCP server (command line or address, variable names); "Install" repeats its digest.
 *   Installed  each plugin with its status; Enable / Disable; its hooks and its MCP servers stay off until the
 *              owner approves each group (a dialog shows the commands again); a changed plugin asks again;
 *              Update (preview again from the source), Uninstall (to the trash).
 * Nothing of a plugin runs in this page.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BASE = "/api/plugins";
const KINDS = [["folder", mark("Local folder")], ["git", mark("Git repository (https)")],
  ["marketplace", mark("Marketplace (folder or https)")]];
const STATUS = { active: mark("enabled"), disabled: mark("disabled"), changed: mark("changed on disk: review it again"),
  missing: mark("files missing") };

const failureText = (failure) => failure.message;     // the client already translated the engine's detail

/** The lines of a hook or a server, as the owner reads them before approving. */
export function hookLine(hook) {
  return `[${hook.event}${hook.matcher ? ` ${hook.matcher}` : ""}] $ ${hook.command}`;
}

export function serverLine(server) {
  const target = server.transport === "stdio" ? `$ ${[server.command, ...server.args].join(" ")}` : `${server.transport} ${server.url}`;
  const names = [...server.env, ...server.headers];
  return `${server.name}: ${target}${names.length ? ` (${t("variables")}: ${names.join(", ")})` : ""}`;
}

/** The contents of a plugin (preview or installed row) appended to `container`. */
export function renderContents(container, data) {
  const groups = [
    [t("Commands"), data.commands.map((item) => `/${item.name}${item.description ? ` — ${item.description}` : ""}`), data.commands],
    [t("Agents"), data.agents.map((item) => `${item.name}${item.description ? ` — ${item.description}` : ""}`), data.agents],
    [t("Skills"), data.skills.map((item) => `${item.name}${item.description ? ` — ${item.description}` : ""}`), data.skills],
    [t("Hooks (off until you approve them)"), data.hooks.map(hookLine), []],
    [t("MCP servers (off until you approve them)"), data.mcp_servers.map(serverLine), []],
  ];
  for (const [label, lines, items] of groups) {
    if (!lines.length) continue;
    container.append(el("div.memory-item-meta", { text: label }), el("pre.code-block", { text: lines.join("\n") }));
    items.filter((item) => item.problem).forEach((item) => container.append(el("p.error-box", { text: `${item.name}: ${item.problem}` })));
  }
}

export async function renderPluginSettings(container, client, { confirm = confirmDialog } = {}) {
  const installed = el("div");
  const results = el("div");
  const kind = el("select", { "aria-label": t("Plugin source") }, KINDS.map(([value, label]) => el("option", { value, text: t(label) })));
  kind.value = "folder";
  const location = el("input", { type: "text", placeholder: t("/path/to/plugin or https://github.com/owner/repository.git") });
  container.append(
    el("h3", { text: t("Plugins") }),
    el("p.muted", { text: t("Plugins in Claude Code's format: commands, agents and skills, plus hooks and MCP servers that stay off until you approve them. You see everything a plugin contains before installing it, and nothing of it runs here.") }),
    el("div.form-row", {}, [kind, location, el("button.button", { text: t("Preview"), onclick: () => start() })]),
    results, installed,
  );

  const refresh = (data) => {
    clear(installed);
    if (!data.plugins.length) { installed.append(el("p.muted", { text: t("No plugin installed.") })); return; }
    data.plugins.forEach((plugin) => installed.append(pluginRow(plugin)));
  };
  const act = async (url, options, done) => {
    try {
      refresh(await client.request(url, options));
      if (done) showToast(done);
    } catch (failure) { showToast(failureText(failure), { error: true }); }
  };

  const askDownload = (address) => confirm(t("Download the repository?"),
    t("Download {url} to show what it contains? Nothing in it is run; you review everything before installing.", { url: address }),
    t("Download"));

  const showPreview = (answer) => {
    clear(results);
    const shown = answer.preview;
    const title = `${shown.name}${shown.version ? ` ${shown.version}` : ""}`;
    results.append(el("h4", { text: title }), shown.description ? el("p.muted", { text: shown.description }) : null);
    if (shown.installed) results.append(el("p.muted", { text: shown.installed.same ? t("Already installed with the same files.") : t("Installing replaces the installed version {version}; its hooks and MCP servers are asked again if they changed.", { version: shown.installed.version || "?" }) }));
    shown.problems.forEach((problem) => results.append(el("p.error-box", { text: problem })));
    renderContents(results, shown);
    results.append(el("div.memory-item-meta", { text: `${t("Digest")}: ${shown.digest}` }), el("div.form-row", {}, [
      el("button.button.primary", { text: t("Install"), onclick: () => act(`${BASE}/install`, { method: "POST", body: { preview_id: answer.preview_id, digest: shown.digest } }, t("Plugin installed")).then(() => clear(results)) }),
      el("button.button", { text: t("Cancel"), onclick: () => clear(results) }),
    ]));
  };

  const preview = async (body) => {
    try { showPreview(await client.request(`${BASE}/preview`, { method: "POST", body })); }
    catch (failure) { clear(results); results.append(el("p.error-box", { text: failureText(failure) })); }
  };

  const showMarketplace = (listing) => {
    clear(results);
    results.append(el("h4", { text: listing.name || listing.location }), listing.description ? el("p.muted", { text: listing.description }) : null);
    if (!listing.plugins.length) results.append(el("p.muted", { text: t("The marketplace lists no plugin.") }));
    for (const entry of listing.plugins) {
      results.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: `${entry.name}${entry.version ? ` ${entry.version}` : ""}` }),
          el("div.memory-item-actions", {}, [entry.problem ? null : el("button.button.small", { text: t("Preview"),
            onclick: () => preview({ kind: "marketplace", location: listing.location, entry: entry.name, confirmed: true }) })]),
        ]),
        entry.description ? el("div.memory-item-description", { text: entry.description }) : null,
        entry.problem ? el("p.error-box", { text: entry.problem }) : null,
      ]));
    }
  };

  async function start() {
    const address = location.value.trim();
    if (!address) return;
    const remote = kind.value === "git" || address.toLowerCase().startsWith("https://");
    if (remote && !(await askDownload(address))) return;
    clear(results);
    results.append(el("p.muted", { text: t("Reading…") }));
    if (kind.value !== "marketplace") { await preview({ kind: kind.value, location: address, entry: "", confirmed: remote }); return; }
    try { showMarketplace(await client.request(`${BASE}/marketplace`, { method: "POST", body: { location: address, confirmed: remote } })); }
    catch (failure) { clear(results); results.append(el("p.error-box", { text: failureText(failure) })); }
  }

  const approve = async (plugin, group) => {
    const lines = group === "hooks" ? plugin.hooks.map(hookLine) : plugin.mcp_servers.map(serverLine);
    const question = group === "hooks"
      ? t("Allow the hooks of {name}? They run these commands on this computer (each run still asks like a shell command):\n\n{lines}", { name: plugin.name, lines: lines.join("\n") })
      : t("Allow the MCP servers of {name}? They start when a tool of theirs is used (every call asks):\n\n{lines}", { name: plugin.name, lines: lines.join("\n") });
    if (!(await confirm(t("Approve"), question, t("Approve"), true))) return;
    await act(`${BASE}/${plugin.name}/consent`, { method: "POST", body: { group, digest: plugin.digest, approved: true } }, t("Approved"));
  };

  const update = async (plugin) => {
    const address = String(plugin.source.location || "");
    const remote = plugin.source.kind === "git" || address.toLowerCase().startsWith("https://");
    if (remote && !(await askDownload(address))) return;
    try { showPreview(await client.request(`${BASE}/${plugin.name}/update`, { method: "POST", body: { confirmed: remote } })); }
    catch (failure) { showToast(failureText(failure), { error: true }); }
  };

  const uninstall = async (plugin) => {
    if (!(await confirm(t("Uninstall"), t("Uninstall {name}? Its folder goes to the trash.", { name: plugin.name }), t("Uninstall"), true))) return;
    await act(`${BASE}/${plugin.name}`, { method: "DELETE" }, t("Plugin uninstalled"));
  };

  function groupButton(plugin, group, has, approved) {
    if (!has || plugin.status !== "active") return null;
    if (!approved) return el("button.button.small", { text: group === "hooks" ? t("Approve hooks") : t("Approve MCP servers"), onclick: () => approve(plugin, group) });
    return el("button.button.small", { text: group === "hooks" ? t("Turn hooks off") : t("Turn MCP servers off"),
      onclick: () => act(`${BASE}/${plugin.name}/consent`, { method: "POST", body: { group, digest: plugin.digest, approved: false } }) });
  }

  function pluginRow(plugin) {
    const toggle = plugin.enabled && plugin.status !== "changed"
      ? el("button.button.small", { text: t("Disable"), onclick: () => act(`${BASE}/${plugin.name}/enabled`, { method: "POST", body: { enabled: false } }) })
      : el("button.button.small", { text: plugin.status === "changed" ? t("Review and enable") : t("Enable"),
        onclick: () => act(`${BASE}/${plugin.name}/enabled`, { method: "POST", body: { enabled: true, digest: plugin.digest } }) });
    const row = el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: `${plugin.name}${plugin.version ? ` ${plugin.version}` : ""}` }),
        el("div.memory-item-actions", {}, [
          toggle,
          groupButton(plugin, "hooks", plugin.hooks.length > 0, plugin.hooks_approved),
          groupButton(plugin, "mcp", plugin.mcp_servers.length > 0, plugin.mcp_approved),
          plugin.source.kind && plugin.source.kind !== "package" ? el("button.button.small", { text: t("Update"), onclick: () => update(plugin) }) : null,
          el("button.button.small.danger", { text: t("Uninstall"), onclick: () => uninstall(plugin) }),
        ]),
      ]),
      el("div.memory-item-meta", { text: `${t(STATUS[plugin.status] || plugin.status)} · ${plugin.source.kind || ""} ${plugin.source.location || ""}`.trim() }),
      plugin.description ? el("div.memory-item-description", { text: plugin.description }) : null,
      plugin.problem ? el("p.error-box", { text: plugin.problem }) : null,
    ]);
    renderContents(row, plugin);
    return row;
  }

  try { refresh(await client.request(BASE)); }
  catch (failure) { installed.append(el("p.error-box", { text: failureText(failure) })); }
}
