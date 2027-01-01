// @ts-check
/**
 * PC-4.4: the admin panel's shared pieces: a table with a search box and sortable columns (real buttons in the
 * headers with aria-sort, so Tab and Enter sort; a live line says how many rows match), and the number, time and
 * meter helpers the tabs share. Loaded with the panel (admin_panel.js), never at start-up.
 */

import { currentLocale, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

/**
 * @typedef {{key: string, label: string, value?: (row: any) => any, render?: (row: any) => any,
 *   numeric?: boolean, sortable?: boolean, className?: string}} Column
 */

/** A whole number in the user's locale ("1,234"); "—" for nothing. @param {any} value */
export function formatNumber(value) {
  if (value === null || value === undefined || value === "") return "—";
  return Number(value).toLocaleString(currentLocale());
}

/** A large number shortly ("12.3K", "4M"). @param {number} value */
export function compactNumber(value) {
  return Number(value || 0).toLocaleString(currentLocale(), { notation: "compact", maximumFractionDigits: 1 });
}

/** "3 minutes ago", "yesterday"...; "never" for nothing. @param {string | null | undefined} iso */
export function timeAgo(iso) {
  if (!iso) return t("never");
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  const format = new Intl.RelativeTimeFormat(currentLocale(), { numeric: "auto" });
  const steps = /** @type {[Intl.RelativeTimeFormatUnit, number][]} */ ([["second", 60], ["minute", 60],
    ["hour", 24], ["day", 30], ["month", 12], ["year", Infinity]]);
  let value = seconds;
  for (const [unit, size] of steps) {
    if (Math.abs(value) < size) return format.format(Math.round(value), unit);
    value /= size;
  }
  return format.format(Math.round(value), "year");
}

/** The full date and time, for a title attribute. @param {string | null | undefined} iso */
export function fullTime(iso) {
  return iso ? new Date(iso).toLocaleString(currentLocale(), { dateStyle: "medium", timeStyle: "short" }) : "";
}

/**
 * A meter of a use against a limit: a bar that turns amber past 80 % and red at the limit, with its text.
 * @param {number} used @param {number | null | undefined} limit
 */
export function meter(used, limit) {
  if (limit === null || limit === undefined) {
    const text = `${compactNumber(used)} · ${t("no limit")}`;
    return el("span.ad-meter.free", {}, [el("span.ad-meter-text", { text })]);
  }
  const share = limit > 0 ? Math.min(1, used / limit) : 1;
  const state = share >= 1 ? "full" : share >= 0.8 ? "high" : "ok";
  const bar = el("span.ad-meter-bar", { style: `--share:${(share * 100).toFixed(1)}%` });
  return el(`span.ad-meter.${state}`, { role: "meter", "aria-valuemin": "0", "aria-valuemax": String(limit),
    "aria-valuenow": String(Math.min(used, limit)), "aria-label": t("{used} of {limit}", { used, limit }) }, [
    el("span.ad-meter-track", {}, [bar]),
    el("span.ad-meter-text", { text: `${compactNumber(used)} / ${compactNumber(limit)}` }),
  ]);
}

/** Bold text when the search matches part of it (the match in <mark>). @param {string} text @param {string} query */
export function highlight(text, query) {
  const value = String(text ?? "");
  const at = query ? value.toLowerCase().indexOf(query.toLowerCase()) : -1;
  if (at < 0) return value;
  return el("span", {}, [value.slice(0, at), el("mark", { text: value.slice(at, at + query.length) }),
    value.slice(at + query.length)]);
}

let tableCount = 0;

/**
 * A table with a search box and sortable headers.
 * @param {{columns: Column[], label: string, search?: (row: any) => string, empty?: string,
 *   sort?: {key: string, descending?: boolean}, toolbar?: any[]}} options
 * @returns {{node: HTMLElement, update: (rows: any[]) => void, query: () => string}}
 */
export function dataTable({ columns, label, search, empty = t("Nothing here yet."), sort, toolbar = [] }) {
  tableCount += 1;
  let rows = /** @type {any[]} */ ([]);
  let order = sort ? { ...sort } : null;
  const input = /** @type {HTMLInputElement} */ (el("input.ad-search", { type: "search", placeholder: t("Search"),
    "aria-label": t("Search {what}", { what: label }), "aria-controls": `ad-table-${tableCount}` }));
  const count = el("span.ad-count", { role: "status", "aria-live": "polite" });
  const body = el("tbody");
  const heads = columns.map((column) => {
    const sortable = column.sortable !== false;
    const button = sortable ? el("button.ad-sort", { type: "button", text: column.label,
      onclick: () => {
        order = order?.key === column.key ? { key: column.key, descending: !order.descending }
          : { key: column.key, descending: Boolean(column.numeric) };
        draw();
      } }) : column.label;
    return { column, th: el(`th${column.numeric ? ".num" : ""}`, { scope: "col" }, [button]) };
  });
  const table = el(`table.ad-table#ad-table-${tableCount}`, { "aria-label": label }, [
    el("thead", {}, [el("tr", {}, heads.map((head) => head.th))]), body]);
  const valueOf = (/** @type {Column} */ column, /** @type {any} */ row) =>
    (column.value ? column.value(row) : row[column.key]);

  function draw() {
    const query = input.value.trim().toLowerCase();
    let shown = search && query ? rows.filter((row) => search(row).toLowerCase().includes(query)) : rows.slice();
    if (order) {
      const column = columns.find((item) => item.key === order?.key);
      if (column) {
        const direction = order.descending ? -1 : 1;
        shown = shown.sort((a, b) => {
          const left = valueOf(column, a), right = valueOf(column, b);
          if (left === right) return 0;
          if (left === null || left === undefined || left === "") return 1;
          if (right === null || right === undefined || right === "") return -1;
          return (typeof left === "number" && typeof right === "number" ? left - right
            : String(left).localeCompare(String(right), currentLocale(), { sensitivity: "base" })) * direction;
        });
      }
    }
    for (const { column, th } of heads) {
      const sorted = order?.key === column.key;
      th.setAttribute("aria-sort", sorted ? (order?.descending ? "descending" : "ascending") : "none");
    }
    body.replaceChildren(...(shown.length ? shown.map((row) => el("tr", {}, columns.map((column) =>
      el(`td${column.numeric ? ".num" : ""}${column.className ? `.${column.className}` : ""}`, {},
        [column.render ? column.render(row) : String(valueOf(column, row) ?? "")]))))
      : [el("tr.ad-empty-row", {}, [el("td", {
        colspan: String(columns.length), text: query ? t("No match.") : empty })])]));
    count.textContent = query ? t("{shown} of {total}", { shown: shown.length, total: rows.length })
      : t("{count} rows", { count: rows.length });
  }
  input.addEventListener("input", draw);
  const node = el("div.ad-table-box", {}, [
    el("div.ad-toolbar", {}, [search ? input : null, ...toolbar, count]),
    el("div.ad-scroll", {}, [table]),
  ]);
  return { node, update: (next) => { rows = next || []; draw(); }, query: () => input.value.trim() };
}
