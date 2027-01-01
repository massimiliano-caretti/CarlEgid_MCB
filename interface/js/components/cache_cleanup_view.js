// @ts-check
/**
 * The pieces of the Cache cleanup page (cache_cleanup_page.js, UNS-25): sizes as text, one row per item, the groups
 * and the list the confirmation shows. Every title and description comes from the engine's catalog in English and is
 * translated here with the page's own catalog (i18n/pages/cache_cleanup).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/** The groups in their order on the page (engine/maintenance/cache_cleanup/catalog.py GROUPS). */
export const GROUPS = ["caches", "logs", "results", "rebuild", "outside", "protected"];

/** A group's heading, in the interface's language. */
export function groupTitle(group) {
  return { caches: t("Caches"), logs: t("Logs"), results: t("Saved results"), rebuild: t("Rebuilt only by training"),
    outside: t("Outside the data folder"), protected: t("Shown only, never freed here") }[group] || group;
}

const UNITS = ["B", "KB", "MB", "GB", "TB"];

/** 1536 -> "1.5 KB" (binary steps, one decimal from KB on). */
export function formatBytes(bytes) {
  let value = Math.max(0, Number(bytes) || 0);
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) { value /= 1024; unit += 1; }
  return unit ? `${value.toFixed(value >= 100 ? 0 : 1)} ${UNITS[unit]}` : `${value} B`;
}

/** Whether the owner can tick this item. */
export function selectable(item) {
  return !item.protected && item.exists;
}

/** The size column: measured, being measured, missing or protected. */
export function sizeText(item, size) {
  if (item.protected) return t("Never freed here");
  if (size && size.exists === false) return t("Not present");
  if (!item.exists && !size) return t("Not present");
  if (!size) return t("Measuring...");
  const text = t("{size} in {files} files", { size: formatBytes(size.bytes), files: size.files });
  return size.stopped ? `≥ ${text}` : text;
}

/**
 * One item's row: a box (disabled when it cannot be freed), its name, what it is, the note to read first, its folder
 * and its size. onToggle(id, on) when the box changes.
 */
export function itemRow(item, size, chosen, onToggle) {
  const id = `cache-item-${item.id.replace(/[^\w-]/g, "-")}`;
  const box = el(`input.cache-cleanup-check#${id}`, { type: "checkbox", checked: chosen && selectable(item),
    disabled: !selectable(item), onchange: (event) => onToggle(item.id, Boolean(event.target.checked)) });
  return el("li.cache-cleanup-item", { "data-item": item.id }, [
    box,
    el("label.cache-cleanup-text", { for: id }, [
      el("span.cache-cleanup-name", { text: t(item.title) }),
      el("span.cache-cleanup-what", { text: t(item.what) }),
      item.note ? el("span.cache-cleanup-note", { text: t(item.note) }) : null,
      el("code.cache-cleanup-path", { text: item.path, title: item.path })]),
    el("span.cache-cleanup-size", { text: sizeText(item, size) })]);
}

/** The total of what is measured and selectable, and of what is ticked. */
export function totals(items, sizes, chosen) {
  let all = 0;
  let picked = 0;
  for (const item of items) {
    if (!selectable(item)) continue;
    const bytes = Number(sizes.get(item.id)?.bytes) || 0;
    all += bytes;
    if (chosen.has(item.id)) picked += bytes;
  }
  return { all, picked };
}

/** What the confirmation lists: per item its entries and size, what stays in use, what is refused and why. */
export function planList(plan, byId) {
  const rows = plan.items.map((entry) => {
    const item = byId.get(entry.id);
    const parts = [t("{count} entries", { count: entry.paths.length })];
    if (entry.bytes != null) parts.push(formatBytes(entry.bytes));
    if (entry.kept) parts.push(t("{count} in use, left", { count: entry.kept }));
    return el("li.cache-cleanup-plan-item", {}, [
      el("strong", { text: item ? t(item.title) : entry.id }), ` — ${parts.join(" · ")}`]);
  });
  const refused = (plan.refused || []).map((entry) => el("li.cache-cleanup-plan-refused", {}, [
    el("code", { text: entry.path }), ` — ${t(entry.reason)}`]));
  return el("div.cache-cleanup-plan", {}, [
    el("ul.cache-cleanup-plan-list", {}, rows),
    refused.length ? el("p.cache-cleanup-plan-heading", { text: t("Left where they are") }) : null,
    refused.length ? el("ul.cache-cleanup-plan-list", {}, refused) : null]);
}
