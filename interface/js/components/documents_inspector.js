/**
 * Document inspector of the Documents panel (engine/knowledge/inspector.py).
 *
 *   openFileInspector()  one indexed file: extractor, text quality, OCR status, index format, the import report line
 *                        and the chunks in order with their contextual header, location and boundaries (first / last
 *                        line), paged for long documents
 *   openPassage()        the passage a citation points to, marked, between its neighbours
 *   renderQueryTest()    "Test a query": the hits of the hybrid search with the rank each had in the dense
 *                        (embeddings), BM25 (full text), exact-term, fused and reranked rankings, and the top of each
 *                        separate ranking side by side, so it is visible why a chunk came first or was missed
 *
 * The engine applies the per-user rules: only the user's own folders and the collections shared with them.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

const PAGE = 50;
const RANK_LABELS = { dense: mark("dense"), bm25: mark("BM25"), exact: mark("exact terms"), fused: mark("fused"), reranked: mark("reranked") };
const QUALITY_LABELS = { ok: mark("good text"), sparse: mark("poor text layer"), empty: mark("no text") };
const OCR_LABELS = { done: mark("OCR done"), missing: mark("OCR needed, no OCR engine"), pending: mark("OCR pending") };

/** "dense 3 · BM25 1 · fused 1" (missing rankings are shown as "-"). */
export function ranksText(ranks) {
  return ["dense", "bm25", "fused"].map((kind) => `${t(RANK_LABELS[kind])} ${ranks?.[kind] ?? "-"}`)
    .concat(["exact", "reranked"].filter((kind) => ranks?.[kind] != null).map((kind) => `${t(RANK_LABELS[kind])} ${ranks[kind]}`))
    .join(" · ");
}

function fileFacts(data) {
  const facts = [];
  if (data.extractor) facts.push(t("extractor: {name}", { name: data.extractor }));
  if (data.quality) facts.push(t(QUALITY_LABELS[data.quality] || data.quality));
  facts.push(data.ocr_status ? t(OCR_LABELS[data.ocr_status] || data.ocr_status) : t("no OCR needed"));
  if (data.indexed) facts.push(t("{count} chunks", { count: data.chunk_count }));
  if (data.outdated) facts.push(t("older index format: being updated"));
  if (!data.contextual_headers) facts.push(t("contextual headers off"));
  return facts.join(" · ");
}

function chunkElement(chunk) {
  return el("div.inspector-chunk", {}, [
    el("div.inspector-chunk-head", {}, [
      el("span.memory-type", { text: `#${chunk.index + 1}` }),
      el("span.muted", { text: chunk.location || "" }),
      el("span.muted", { text: t("{count} characters", { count: chunk.chars }) }),
      chunk.embedded ? null : el("span.memory-type", { text: t("not embedded") }),
    ]),
    chunk.header ? el("div.inspector-header", { text: chunk.header }) : null,
    el("pre.inspector-text", { text: chunk.text + (chunk.truncated ? " …" : "") }),
    el("div.inspector-bounds.muted", { text: t("starts: {start} · ends: {end}", { start: chunk.starts, end: chunk.ends }) }),
  ]);
}

/** The inspector dialog of one file of a folder. */
export async function openFileInspector(client, sourceId, path, statusLabel = (status) => status) {
  const { body } = openDialog({ title: t("Document inspector"), wide: true });
  body.append(el("p.muted", {}, [el("code", { text: path })]));
  const facts = el("p");
  const report = el("p.muted");
  const chunks = el("div.inspector-chunks");
  const more = el("button.button.small", { text: t("More chunks"), hidden: true });
  body.append(facts, report, chunks, more);
  let offset = 0;
  const load = async () => {
    let data;
    try {
      data = await client.request(`/api/knowledge/inspect?source_id=${encodeURIComponent(sourceId)}&path=${encodeURIComponent(path)}&offset=${offset}&limit=${PAGE}`);
    } catch (error) {
      chunks.append(el("p.muted", { text: error.message }));
      more.hidden = true;
      return;
    }
    facts.textContent = fileFacts(data);
    report.textContent = data.report ? `${statusLabel(data.report.status)}${data.report.detail ? `: ${data.report.detail}` : ""}` : "";
    if (!data.indexed) chunks.replaceChildren(el("p.muted", { text: t("This file is not in the index (see the report line above).") }));
    else data.chunks.forEach((chunk) => chunks.append(chunkElement(chunk)));
    offset += data.chunks.length;
    more.hidden = !data.indexed || offset >= data.chunk_count;
  };
  more.addEventListener("click", load);
  await load();
}

/**
 * The passage a citation of an answer points to, marked, with the text before and after it and a link to the document.
 * Rejects when the engine no longer has it (the document was indexed again): the caller opens the document instead.
 * @param {any} client @param {{ name: string, chunk: string, url: string }} citation
 */
export async function openPassage(client, citation) {
  const data = await client.request(`/api/knowledge/passage?chunk_id=${encodeURIComponent(citation.chunk)}`);
  const { body, footer } = openDialog({ title: data.title || citation.name, wide: true });
  body.append(el("p.muted", {}, [el("code", { text: data.path })]),
    el("div.inspector-chunks", {}, data.chunks.map((chunk) => el(`div.inspector-chunk${chunk.index === data.passage ? ".cited" : ""}`, {}, [
      el("div.inspector-chunk-head", {}, [el("span.muted", { text: chunk.location || "" })]),
      el("pre.inspector-text", { text: chunk.text + (chunk.truncated ? " …" : "") }),
    ]))));
  footer.append(el("a.button", { href: citation.url, target: "_blank", rel: "noopener noreferrer", text: t("Open the document") }));
  body.querySelector(".inspector-chunk.cited")?.scrollIntoView({ block: "nearest" });
}

function rankingColumn(kind, entries) {
  return el("div.inspector-ranking", {}, [
    el("strong", { text: t(RANK_LABELS[kind] || kind) }),
    el("ol", {}, entries.map((entry) => el("li", { title: entry.text }, [
      el("span", { text: `${entry.path.split("/").pop()} (${entry.location})` }),
      el("span.muted", { text: ` ${ranksText(entry.ranks)}` }),
    ]))),
  ]);
}

/**
 * "Test a query on this collection": a box with its own input; the scope is the select of the search section.
 * @param {EngineClient} client
 * @param {HTMLSelectElement} scope the collection select ("" = all the documents)
 */
export function renderQueryTest(client, scope) {
  const input = el("input", { placeholder: t("Test a query: see its dense, BM25 and fused ranks"), "aria-label": t("Query to test") });
  const results = el("div");
  const run = async () => {
    const query = input.value.trim();
    if (!query) return;
    clear(results).append(el("p.muted", { text: t("Searching...") }));
    let data;
    try {
      data = await client.request("/api/knowledge/query-test", { method: "POST", body: { query, collection_id: scope?.value || null } });
    } catch (error) {
      clear(results).append(el("p.muted", { text: error.message }));
      return;
    }
    clear(results);
    if (data.queries?.length > 1) results.append(el("p.muted", { text: t("Sub-questions: {list}", { list: data.queries.slice(1).join(" | ") }) }));
    if (data.reranker) results.append(el("p.muted", { text: t("Reranked by {model}", { model: data.reranker }) }));
    if (!data.hits.length) results.append(el("p.muted", { text: t("No results.") }));
    data.hits.forEach((hit, position) => results.append(el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-type", { text: `${position + 1}` }),
        el("span.memory-item-name", { text: hit.path }), el("span.memory-type", { text: hit.location }),
        el("span.muted", { text: ranksText(hit.ranks) }),
      ]),
      hit.header ? el("div.inspector-header", { text: hit.header }) : null,
      el("div.memory-item-content", { text: hit.text }),
    ])));
    const columns = Object.entries(data.rankings || {}).filter(([kind]) => kind !== "reranked");
    if (columns.length) results.append(el("div.inspector-rankings", {}, columns.map(([kind, entries]) => rankingColumn(kind, entries))));
  };
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") run(); });
  return el("div.inspector-query", {}, [
    el("div.form-row", {}, [el("label.form-field", {}, [input]), el("button.button.small", { text: t("Test"), onclick: run })]),
    results,
  ]);
}
