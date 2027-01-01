// @ts-check
/**
 * "Copy table" on a table of an answer (GRK-21): one clipboard item with two forms of the same rows, so the paste
 * keeps rows and columns where the target understands tables (a spreadsheet, a mail or document editor) and stays
 * readable where it does not (a plain text editor):
 *   text/html   a clean table rebuilt from the cells' TEXT only (no attribute, link, style or markup of the page)
 *   text/plain  tab-separated rows (TSV), the form spreadsheets split into cells
 * Browsers without ClipboardItem (or a page outside a secure context) get the plain form through copyToClipboard.
 */

import { t } from "../i18n/index.js";
import { copyToClipboard, el, icon } from "./dom.js";
import { ICONS } from "./icons.js";

const COPIED_MS = 1800;

/** One cell's text on one line: tabs and line breaks would split it into other cells or rows. */
export function cellText(text) {
  return String(text ?? "").replace(/[\t\r\n]+/g, " ").replace(/\s{2,}/g, " ").trim();
}

/** The rows as TSV: one line per row, cells separated by a tab. */
export function tableText(rows) {
  return rows.map((row) => row.map(cellText).join("\t")).join("\n");
}

const ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const escapeHtml = (text) => cellText(text).replace(/[&<>"']/g, (c) => ESCAPES[c]);

/** The rows as a minimal HTML table; the first `headerRows` rows are header cells. */
export function tableHtml(rows, headerRows = 0) {
  const line = (row, index) => {
    const tag = index < headerRows ? "th" : "td";
    return `<tr>${row.map((cell) => `<${tag}>${escapeHtml(cell)}</${tag}>`).join("")}</tr>`;
  };
  const head = rows.slice(0, headerRows).map(line).join("");
  const body = rows.slice(headerRows).map((row, i) => line(row, i + headerRows)).join("");
  return `<table>${head ? `<thead>${head}</thead>` : ""}<tbody>${body}</tbody></table>`;
}

/** The text of every cell of a rendered table, row by row, and how many rows are in its header. */
export function readTable(table) {
  const rows = Array.from(table.querySelectorAll("tr"));
  const headerRows = rows.filter((row) => row.parentElement?.tagName === "THEAD").length;
  return { rows: rows.map((row) => Array.from(row.children).map((cell) => cell.textContent || "")), headerRows };
}

/** Writes both forms; the plain one alone when the browser cannot write HTML. */
export async function copyTable(table) {
  const { rows, headerRows } = readTable(table);
  const text = tableText(rows);
  const Item = /** @type {any} */ (globalThis).ClipboardItem;
  if (Item && navigator.clipboard?.write) {
    try {
      await navigator.clipboard.write([new Item({
        "text/html": new Blob([tableHtml(rows, headerRows)], { type: "text/html" }),
        "text/plain": new Blob([text], { type: "text/plain" }),
      })]);
      return;
    } catch (_) { /* refused (permissions, insecure page): the plain form below */ }
  }
  await copyToClipboard(text);
}

/** A "Copy table" button over every table of a rendered answer (once per table). */
export function enhanceTables(container) {
  container.querySelectorAll("table").forEach((table) => {
    if (table.parentElement?.classList.contains("table-block")) return;
    const label = () => [icon(ICONS.copy), el("span", { text: t("Copy table") })];
    const button = el("button.table-copy", { type: "button", title: t("Copy table") }, label());
    button.addEventListener("click", async () => {
      await copyTable(table);
      button.replaceChildren(icon(ICONS.check), el("span", { text: t("Copied") }));
      setTimeout(() => button.replaceChildren(...label()), COPIED_MS);
    });
    const block = el("div.table-block");
    table.replaceWith(block);
    block.append(button, table);
  });
}
