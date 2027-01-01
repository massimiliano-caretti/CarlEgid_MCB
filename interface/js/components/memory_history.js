// @ts-check
/**
 * Memory panel > History (P32; engine/api/routes/knowledge/memory_history.py): every version of a memory with what
 * changed it and who (you, the remember tool, a conversation, a correction...), two versions compared word by word,
 * an older version restored (the restore is itself a new version, so it can be undone the same way). "Deleted
 * memories" lists the memories deleted or forgotten: each can be looked at and brought back.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { formatTime } from "../utils/dates.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const ACTIONS = {
  earlier: mark("As it was before its history began"), created: mark("Created"), updated: mark("Saved again"),
  merged: mark("Merged with a similar fact"), edited: mark("Edited"), confirmed: mark("Confirmed"),
  kept: mark("Kept at its review"), reverted: mark("Undone"), deleted: mark("Deleted"), forgotten: mark("Forgotten"),
  restored: mark("Restored"),
};
const ACTORS = {
  user: mark("by you"), remember_tool: mark("by CarlEgid (remember tool)"), photo_tool: mark("by CarlEgid (photo)"),
  extractor: mark("learned from a conversation"), correction: mark("learned from a correction"),
  proposal: mark("from a proposal you saved"), rating: mark("from a negative rating"), earlier: mark("before the history"),
  engine: mark("by CarlEgid"),
};
const FIELDS = { name: mark("Name"), type: mark("Type"), description: mark("Description"), content: mark("Content"),
  why: mark("Why"), scope: mark("Scope"), review_at: mark("Review date"), confirmed: mark("Confirmed"),
  valid_until: mark("Holds until") };

/** @param {import("../types/api").MemoryVersion} version */
export function versionLabel(version) {
  const what = ACTIONS[version.action] ? t(ACTIONS[version.action]) : version.action;
  const who = ACTORS[version.actor] ? t(ACTORS[version.actor]) : version.actor;
  const detail = /^from version (\d+)$/.exec(version.detail || "");
  return [t("Version {number}", { number: version.version }), `${what} ${who}`, formatTime(version.created_at),
    detail ? t("from version {number}", { number: detail[1] }) : ""].filter(Boolean).join(" · ");
}

/** @param {import("../types/api").DiffRun[]} runs */
function diffText(runs) {
  return el("div.memory-diff", {}, runs.map((run) => el(run.op === "insert" ? "ins" : run.op === "delete" ? "del" : "span",
    { text: run.text })));
}

/** The two chosen versions side by side: the fields that differ, then the texts word by word. */
async function renderComparison(client, memoryId, older, newer, section) {
  clear(section);
  try {
    /** @type {import("../types/api").MemoryComparison} */
    const comparison = await client.request(`/api/memory/${memoryId}/compare?older=${older}&newer=${newer}`);
    if (!comparison.changed.length) {
      section.append(el("p.muted", { text: t("The two versions are the same.") }));
      return;
    }
    section.append(el("p.muted", { text: t("Changed: {fields}", {
      fields: comparison.changed.map((field) => (FIELDS[field] ? t(FIELDS[field]) : field)).join(", ") }) }));
    if (comparison.changed.includes("description")) section.append(el("h5", { text: t("Description") }), diffText(comparison.description));
    if (comparison.changed.includes("content")) section.append(el("h5", { text: t("Content") }), diffText(comparison.content));
    for (const field of comparison.changed.filter((name) => !["description", "content"].includes(name))) {
      section.append(el("div.memory-item-meta", { text: `${FIELDS[field] ? t(FIELDS[field]) : field}: ${
        String(comparison.older[field] ?? "—")} → ${String(comparison.newer[field] ?? "—")}` }));
    }
  } catch (error) {
    section.append(el("p.error-text", { text: error.message }));
  }
}

/** One version: what it said, who changed it, and Restore (not on the memory as it is now). */
function versionRow(version, current, restore) {
  const text = el("div.memory-item-content", { text: version.content, hidden: true });
  return el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [
      el("span.memory-item-name", { text: versionLabel(version) }),
      el("div.memory-item-actions", {}, [
        el("button.button.small", { text: t("Show"), onclick: () => { text.hidden = !text.hidden; } }),
        current ? null : el("button.button.small", { text: t("Restore"), onclick: () => restore(version.version) }),
      ]),
    ]),
    el("div.memory-item-description", { text: version.description }),
    text,
  ]);
}

/**
 * The history dialog of a memory (id + name); `onChange` refreshes the memory panel after a restore.
 * @param {any} client
 * @param {{id: string, name: string}} memory
 * @param {() => void} [onChange]
 */
export async function openMemoryHistory(client, memory, onChange) {
  const { body } = openDialog(/** @type {any} */ ({ title: t("History of {name}", { name: memory.name }), wide: true }));
  const show = async () => {
    clear(body);
    /** @type {import("../types/api").MemoryVersions} */
    const data = await client.request(`/api/memory/${memory.id}/history`);
    const versions = data.versions;
    body.append(el("p.muted", { text: t("Every change of this memory, newest first, with who or what made it. Restoring a version adds a new one: nothing is lost.") }));
    if (!data.exists) body.append(el("p.muted", { text: t("This memory was deleted: restore a version to bring it back.") }));
    if (versions.length > 1) {
      const choice = (selected) => el("select", {}, versions.map((version) => el("option", {
        value: String(version.version), text: t("Version {number}", { number: version.version }), selected: version.version === selected })));
      const older = choice(versions[1].version);
      const newer = choice(versions[0].version);
      const result = el("div.memory-comparison");
      body.append(el("div.memory-decision", {}, [
        el("span", { text: t("Compare") }), older, newer,
        el("button.button.small.primary", { text: t("Compare"), onclick: () => renderComparison(client, memory.id, older.value, newer.value, result) }),
      ]), result);
    }
    const restore = async (number) => {
      try {
        await client.request(`/api/memory/${memory.id}/restore`, { method: "POST", body: { version: number } });
        showToast(t("Version {number} restored", { number }));
        onChange?.();
        await show();
      } catch (error) {
        showToast(error.message, { error: true });
      }
    };
    versions.forEach((version, index) => body.append(versionRow(version, data.exists && index === 0, restore)));
  };
  try {
    await show();
  } catch (error) {
    body.replaceChildren(el("p.error-text", { text: error.message }));
  }
}

/**
 * The deleted (or forgotten) memories, newest first: each one's history, or brought back as it was.
 * @param {any} client
 * @param {() => void} [onChange]
 */
export async function openDeletedMemories(client, onChange) {
  const { body } = openDialog(/** @type {any} */ ({ title: t("Deleted memories"), wide: true }));
  const show = async () => {
    /** @type {import("../types/api").MemoryVersion[]} */
    const deleted = await client.request("/api/memory/deleted");
    clear(body);
    if (!deleted.length) {
      body.append(el("p.muted", { text: t("No deleted memory to restore.") }));
      return;
    }
    for (const version of deleted) {
      body.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: version.name }),
          el("span.muted", { text: versionLabel(version) }),
          el("div.memory-item-actions", {}, [
            el("button.button.small", { text: t("History"), onclick: () => openMemoryHistory(client, { id: version.memory_id, name: version.name }, async () => { onChange?.(); await show(); }) }),
            el("button.button.small.primary", { text: t("Restore"), onclick: async () => {
              try {
                await client.request(`/api/memory/${version.memory_id}/restore`, { method: "POST", body: { version: version.version } });
                showToast(t("Memory restored"));
                onChange?.();
                await show();
              } catch (error) {
                showToast(error.message, { error: true });
              }
            } }),
          ]),
        ]),
        el("div.memory-item-description", { text: version.description }),
      ]));
    }
  };
  try {
    await show();
  } catch (error) {
    body.replaceChildren(el("p.error-text", { text: error.message }));
  }
}
