/**
 * Exporting a chat (the sidebar's "Export..." and the /export command): Markdown, JSON, HTML (one page that opens
 * offline), JSONL (one message per line, for training or analysis), PDF (the page printed) or the typeset PDF, made by
 * the engine (GET /api/conversations/{id}/export, engine/api/chat_export.py) and saved by the browser.
 *
 *   openExportDialog(client, conversationId)   the formats, and "include the earlier versions" (the kept versions of
 *                                              the answers and the edited branches; never without the tick)
 *   downloadExport(client, id, format, {versions})   one download; a failure is a toast, never raw JSON in a tab
 *   downloadPdf(client, id)                    the PDF (kept for its callers)
 *
 * The page's fixed words come in the interface language. A temporary chat is exported the same way: the file only
 * reaches the browser, the engine keeps nothing of it.
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const EXPORT_FORMATS = [
  ["md", mark("Markdown")], ["json", mark("JSON")], ["html", mark("HTML")], ["jsonl", mark("JSONL")],
  ["pdf", mark("PDF")], ["pdf_latex", mark("PDF (typeset)")],
];
const SLOW = new Set(["pdf", "pdf_latex"]);

/** The query after ?format=: the earlier versions when asked, the interface language of the page's words. */
export function exportQuery({ versions = false } = {}) {
  return `${versions ? "&versions=true" : ""}&lang=${encodeURIComponent(currentLanguage())}`;
}

/** The file name the engine gave (filename* first: a non-Latin title), else chat-<id>.<extension>. */
export function exportFileName(header, conversationId, format) {
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(header || "");
  if (encoded) {
    try { return decodeURIComponent(encoded[1]); } catch { /* the plain name below */ }
  }
  const plain = /filename="([^"]+)"/i.exec(header || "");
  return plain ? plain[1] : `chat-${conversationId}.${format === "pdf_latex" ? "pdf" : format}`;
}

export async function downloadExport(client, conversationId, format, options = {}) {
  const slow = SLOW.has(format);
  if (slow) showToast(t("Preparing the PDF..."));
  const response = await fetch(client.exportUrl(conversationId, format, exportQuery(options))).catch(() => null);
  if (!response?.ok) {
    const failure = response ? await response.json().catch(() => null) : null;
    showToast(failure?.detail || t(slow ? "PDF export failed" : "Export failed"), { error: true });
    return false;
  }
  const name = exportFileName(response.headers?.get?.("content-disposition"), conversationId, format);
  const link = el("a", { href: URL.createObjectURL(await response.blob()), download: name });
  link.click();
  URL.revokeObjectURL(link.href);
  return true;
}

/** The PDF takes seconds and may fail: fetched here, so a failure is a message and not raw JSON in a new tab. */
export function downloadPdf(client, conversationId) {
  return downloadExport(client, conversationId, "pdf");
}

export function openExportDialog(client, conversationId) {
  const { close, body, footer } = openDialog({ title: t("Export the chat") });
  body.append(el("p.muted", { text: t("Markdown is readable, JSON is complete (every message and tool call), HTML is one page that opens offline, JSONL has one message per line (for training or analysis), PDF is for printing.") }));
  const versions = el("input", { type: "checkbox" });
  body.append(el("label.checkbox-row", {}, [versions, t("Include the earlier versions of the answers")]));
  for (const [format, label] of EXPORT_FORMATS) {
    footer.append(el("button.button", { text: t(label), onclick: () => {
      close();
      downloadExport(client, conversationId, format, { versions: versions.checked });
    } }));
  }
}
