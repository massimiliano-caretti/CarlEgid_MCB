// @ts-check
/**
 * Settings > Import from Claude Code / Cursor (owner only; engine/api/routes/integrations/external_import.py). The
 * button reads the home folder and shows a PREVIEW, group by group: what would be written (new), what is already
 * there and what is only shown (hooks, agents, commands, skills). Nothing is written until the owner presses
 * "Import this group", which sends that group's digest back: a file that changed meanwhile is refused and the new
 * preview is shown. Imported MCP connectors arrive disabled, each with its own "Enable". The chat history has its
 * own list below, where the owner ticks the sessions to import (external_history.js).
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { renderExternalHistory } from "./external_history.js";
import { showToast } from "./toast.js";

const BASE = "/api/import/external";
const GROUP_TITLES = {
  permissions: mark("Permission rules (~/.claude/settings.json)"),
  mcp: mark("MCP servers (~/.claude.json, ~/.cursor/mcp.json)"),
  instructions: mark("Cursor rules (~/.cursor/rules, ~/.cursorrules)"),
  hooks: mark("Hooks (~/.claude/settings.json)"),
  listed: mark("Agents, commands, skills and CLAUDE.md of ~/.claude"),
};
const GROUP_NOTES = {
  permissions: mark("Added to agent.permission_rules in your local settings file; the versioned settings.yaml is never changed."),
  mcp: mark("Added disabled: each one starts only after you enable it, and every call asks you."),
  instructions: mark("Appended to your permanent instructions."),
  hooks: mark("Shown only: CarlEgid never enables them. Copy the ones you want into agent.hooks yourself."),
  listed: mark("CarlEgid reads these folders and ~/.claude/CLAUDE.md itself: nothing is copied."),
};
const STATES = { new: mark("new"), present: mark("already there"), shown: mark("shown only") };

/** One item of a group: its text, its state and, for an imported connector still disabled, "Enable". */
function itemRow(item, group, client, redraw) {
  const enable = group.id === "mcp" && item.enable ? el("button.button.small.primary", { text: t("Enable"),
    onclick: async () => {
      try {
        await client.request(`${BASE}/mcp/${encodeURIComponent(item.label)}/enable`, { method: "POST" });
        showToast(t("{name} enabled", { name: item.label }));
        redraw(await client.request(BASE));
      } catch (error) { showToast(error.message, { error: true }); }
    } }) : null;
  return el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [
      el("span.memory-item-name", { text: item.label }),
      el("span.memory-type", { text: t(STATES[item.state] || item.state) }), enable,
    ]),
    item.detail ? el("div.memory-item-description", { text: item.detail }) : null,
  ]);
}

/** One group: title, note, where it would be written, its items and the confirmation button. */
function groupBlock(group, client, redraw) {
  const apply = group.action === "apply" ? el("button.button.primary", {
    text: t("Import this group ({count} new)", { count: group.new }),
    onclick: async () => {
      try {
        const answer = await client.request(`${BASE}/apply`, { method: "POST", body: { group: group.id, digest: group.digest } });
        showToast(t("Imported: {items}", { items: answer.written.join(", ") || "-" }));
        redraw(answer.preview);
      } catch (error) {
        showToast(error.message, { error: true });
        try { redraw(await client.request(BASE)); } catch (_) { /* the old preview stays */ }
      }
    } }) : null;
  return el("details", { open: group.action === "apply" }, [
    el("summary", { text: `${t(GROUP_TITLES[group.id] || group.id)} · ${group.items.length}` }),
    el("p.muted", { text: t(GROUP_NOTES[group.id] || "") }),
    group.target ? el("p.muted", { text: t("Written to {target}", { target: group.target }) }) : null,
    group.items.length ? null : el("p.muted", { text: t("Nothing found.") }),
    ...group.items.map((item) => itemRow(item, group, client, redraw)),
    apply,
  ]);
}

/** Draws a preview into `section`. */
export function drawImportPreview(section, preview, client) {
  const redraw = (next) => drawImportPreview(section, next, client);
  clear(section);
  for (const group of preview.groups) section.append(groupBlock(group, client, redraw));
  if (preview.problems.length) {
    section.append(el("h4", { text: t("Left out") }), ...preview.problems.map((text) => el("p.error-box", { text })));
  }
  for (const text of preview.not_done) section.append(el("p.muted", { text }));
}

/** Renders the section into `body`: nothing is read before the button is pressed. */
export function renderExternalImport(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Import from Claude Code / Cursor") }),
    el("p.muted", { text: t("Reads your Claude Code and Cursor settings in your home folder and shows what would change. Nothing is written until you confirm a group.") }),
    el("button.button", { text: t("Show what would be imported"), onclick: async () => {
      clear(section);
      try { drawImportPreview(section, await client.request(BASE), client); } catch (error) {
        section.append(el("p.error-box", { text: error.message }));
      }
    } }),
    section);
  renderExternalHistory(body, client);
}
