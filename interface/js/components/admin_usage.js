// @ts-check
/**
 * PC-4.4: the admin panel's Usage tab, on the usage dashboard's own figures (FEAT-21, GET /api/stats?scope=all):
 * over a chosen period and optionally one group, the totals, a bar per day, then per person and per group the
 * messages, chats, tokens, the time the answers took and the model used most, and the models overall. The time is
 * the answers' duration: the GPU's own time is not recorded apart. A cost shows only where Statistics has a price.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { compactNumber, dataTable, formatNumber } from "./admin_table.js";

const PERIODS = [[1, mark("Today")], [7, mark("7 days")], [30, mark("30 days")], [90, mark("90 days")],
  [365, mark("A year")]];

/** "1 h 20 min", "45 s". @param {number} seconds */
function duration(seconds) {
  const value = Math.round(Number(seconds) || 0);
  if (value < 60) return t("{count} s", { count: value });
  if (value < 3600) return t("{count} min", { count: Math.round(value / 60) });
  return t("{hours} h {minutes} min", { hours: Math.floor(value / 3600), minutes: Math.round((value % 3600) / 60) });
}

/** @param {number | null | undefined} cost */
const money = (cost) => (cost === null || cost === undefined ? "—" : `$${Number(cost).toFixed(2)}`);

/** Tokens read and written. @param {any} row */
const tokens = (row) => (row.prompt_tokens || 0) + (row.output_tokens || 0);

/** @param {HTMLElement} box @param {any} client */
export async function renderUsage(box, client) {
  let days = 30;
  let group = "";
  const totals = el("div.ad-totals");
  const chart = el("div.ad-days", { role: "img" });
  const groupSelect = /** @type {HTMLSelectElement} */ (el("select.ad-select", { "aria-label": t("Group") }));
  const periods = el("div.ad-segments", { role: "radiogroup", "aria-label": t("Period") },
    PERIODS.map(([value, label]) => el("button.ad-segment", {
      type: "button", role: "radio", "aria-checked": String(value === days), text: t(String(label)),
      onclick: (/** @type {Event} */ event) => {
        days = Number(value);
        for (const item of periods.children) item.setAttribute("aria-checked", String(item === event.currentTarget));
        load();
      } })));
  groupSelect.addEventListener("change", () => { group = groupSelect.value; load(); });

  const people = dataTable({
    label: t("People"), empty: t("No answer in this period."),
    search: (row) => [row.name, ...(row.groups || [])].join(" "), sort: { key: "turns", descending: true },
    columns: [
      { key: "name", label: t("Person"), value: (row) => row.name || t("this computer"),
        render: (row) => el("span.ad-person-text", {}, [el("strong", { text: row.name || t("this computer") }),
          el("small", { text: (row.groups || []).join(", ") })]) },
      { key: "turns", label: t("Messages"), numeric: true, render: (row) => formatNumber(row.turns) },
      { key: "chats", label: t("Chats"), numeric: true, render: (row) => formatNumber(row.chats) },
      { key: "tokens", label: t("Tokens"), numeric: true, value: tokens,
        render: (row) => el("span", {
          title: t("{input} read, {output} written",
            { input: formatNumber(row.prompt_tokens), output: formatNumber(row.output_tokens) }),
          text: compactNumber(tokens(row)) }) },
      { key: "seconds", label: t("Answer time"), numeric: true, render: (row) => duration(row.seconds) },
      { key: "top_model", label: t("Model used most"), render: (row) => el("code", { text: row.top_model || "—" }) },
      { key: "cost", label: t("Cost"), numeric: true, render: (row) => money(row.cost) },
    ],
  });
  const groups = dataTable({
    label: t("Groups"), empty: t("No group yet."), search: (row) => row.name, sort: { key: "turns", descending: true },
    columns: [
      { key: "name", label: t("Group"), render: (row) => el("strong", { text: row.name }) },
      { key: "members", label: t("Members"), numeric: true,
        render: (row) => `${formatNumber(row.active_accounts)} / ${formatNumber(row.members)}` },
      { key: "turns", label: t("Messages"), numeric: true, render: (row) => formatNumber(row.turns) },
      { key: "tokens", label: t("Tokens"), numeric: true, value: tokens,
        render: (row) => compactNumber(tokens(row)) },
      { key: "seconds", label: t("Answer time"), numeric: true, render: (row) => duration(row.seconds) },
      { key: "cost", label: t("Cost"), numeric: true, render: (row) => money(row.cost) },
    ],
  });
  const models = el("ol.ad-models");

  async function load() {
    box.setAttribute("aria-busy", "true");
    const query = new URLSearchParams({ scope: "all", days: String(days), ...(group ? { group } : {}) });
    let summary;
    try { summary = await client.request(`/api/stats?${query}`); } finally { box.removeAttribute("aria-busy"); }
    const sum = summary.totals;
    totals.replaceChildren(...[
      [t("Messages"), formatNumber(sum.turns)],
      [t("Tokens"), compactNumber((sum.prompt_tokens || 0) + (sum.output_tokens || 0))],
      [t("Answer time"), duration(sum.seconds)],
      [t("People active"), formatNumber(summary.per_user.filter((/** @type {any} */ row) => row.user_id).length)],
      [t("Cost"), money(sum.cost)],
    ].map(([label, value]) => el("div.ad-total", {}, [el("span", { text: label }), el("strong", { text: value })])));
    const most = Math.max(1, ...summary.per_day.map((/** @type {any} */ day) => day.turns));
    chart.setAttribute("aria-label", t("Messages per day"));
    chart.replaceChildren(...summary.per_day.map((/** @type {any} */ day) => el("span.ad-day", {
      style: `--h:${Math.max(4, (day.turns / most) * 100).toFixed(1)}%`, title: `${day.day}: ${day.turns}` })));
    groupSelect.replaceChildren(el("option", { value: "", text: t("Every group") }),
      ...summary.groups.map((/** @type {any} */ item) => el("option", { value: item.id, text: item.name })));
    groupSelect.value = group;
    people.update(summary.per_user);
    groups.update(summary.per_group);
    const top = summary.per_model.slice(0, 8);
    const peak = Math.max(1, ...top.map((/** @type {any} */ row) => row.turns));
    models.replaceChildren(...(top.length ? top.map((/** @type {any} */ row) => el("li", {}, [
      el("code", { text: row.model }),
      el("span.ad-bar", { style: `--share:${((row.turns / peak) * 100).toFixed(1)}%` }),
      el("span.ad-bar-value", { text: t("{count} messages", { count: row.turns }) })]))
      : [el("li.muted", { text: t("No answer in this period.") })]));
  }

  box.append(
    el("div.ad-usage-head", {}, [periods, groupSelect]),
    totals, chart,
    el("p.muted", { text: t("Answer time is how long the answers took; the GPU's own time is not recorded apart.") }),
    el("h2.ad-section", { text: t("People") }), people.node,
    el("h2.ad-section", { text: t("Groups") }), groups.node,
    el("h2.ad-section", { text: t("Models used most") }), models);
  await load();
  return { reload: load };
}
