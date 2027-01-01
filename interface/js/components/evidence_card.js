/**
 * Evidence card of a document answer (engine/knowledge/evidence.py): what was searched, every excerpt with its
 * ranks, the reranker, the document check, the versions of the same document, the conflicting values (EV-5), the
 * citations.
 *
 * The [n] numbers of the answer become links that open the document at its page (the engine serves the file of
 * an indexed folder to its owner: /api/knowledge/open), or, for a document without pages (text, slides, sheets), show
 * the cited passage (/api/knowledge/passage); the excerpt is the tooltip. The sentences the document
 * check could not back are marked inline in the answer (markUnsupported).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { isSafeHttpUrl } from "../utils/markdown.js";

const RANK_LABELS = { dense: "d", bm25: "b", exact: "e", fused: "f", reranked: "r" };

/** URL that opens an indexed document in the browser, at its page when the viewer supports it (PDF). */
export function documentUrl(client, path, page) {
  const url = client.withToken(client.url(`/api/knowledge/open?path=${encodeURIComponent(path)}`));
  return page ? `${url}#page=${page}` : url;
}

/**
 * The click of a citation without a page: its passage, or the whole document when the passage is no longer there. A
 * click that asks for a new tab or window stays the browser's.
 */
function passageOpener(client, citation) {
  if (citation.page || !citation.chunk) return null;
  const url = documentUrl(client, citation.path, null);
  return async (event) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    try {
      const { openPassage } = await import("./documents_inspector.js");
      await openPassage(client, { name: citation.name, chunk: citation.chunk, url });
    } catch (_) { window.open(url, "_blank", "noopener"); }
  };
}

/** The citation map ([n] -> {url, title, open}) of an evidence card, for the links in the answer. */
export function citationMap(file, client) {
  return new Map((file.citations || []).map((citation) => [String(citation.n), {
    url: documentUrl(client, citation.path, citation.page),
    title: `${citation.name} (${citation.location})${citation.excerpt ? `\n${citation.excerpt}` : ""}`,
    open: passageOpener(client, citation),
  }]));
}

function ranksText(ranks) {
  const parts = Object.entries(ranks || {}).filter(([key]) => RANK_LABELS[key]).map(([key, value]) => `${RANK_LABELS[key]}${value}`);
  return parts.join(" ");
}

function searchBlock(search, client) {
  const head = search.kind === "automatic" ? t("Excerpts added automatically for: {query}", { query: search.query })
    : t("Searched: {query}", { query: search.query });
  const lines = [el("div", {}, [el("strong", { text: head }), search.seconds ? el("span.muted", { text: ` · ${search.seconds} s` }) : null])];
  if (search.subqueries?.length) lines.push(el("div.muted", { text: t("Sub-questions: {list}", { list: search.subqueries.join(" | ") }) }));
  const filters = Object.entries(search.filters || {}).map(([key, value]) => `${key}=${Array.isArray(value) ? value.join(",") : value}`);
  if (filters.length) lines.push(el("div.muted", { text: t("Filters: {list}", { list: filters.join(" ") }) }));
  const rows = (search.hits || []).map((hit) => el("tr", {}, [
    el("td", { text: `[${hit.n}]` }),
    el("td", {}, [el("a", { href: documentUrl(client, hit.path, hit.page), target: "_blank", rel: "noopener noreferrer",
      title: hit.excerpt || "", text: hit.name, onclick: passageOpener(client, hit) })]),
    el("td.muted", { text: hit.location + (hit.date ? ` · ${hit.date}` : "") }),
    el("td.muted", { text: String(hit.score) }),
    el("td.muted", { text: ranksText(hit.ranks), title: t("ranks: d dense, b full text, e exact terms, f fused, r reranked") }),
  ]));
  lines.push(el("table.commands-table.evidence-table", {}, [el("tbody", {}, rows)]));
  if (search.reranker) lines.push(el("div.muted", { text: t("Reranked by {model}", { model: search.reranker }) }));
  return el("div.evidence-search", {}, lines.filter(Boolean));
}

/** The card: a summary line, the details on demand. */
export function renderEvidenceCard(file, client) {
  const summary = t("Evidence: {excerpts} excerpts from {documents} documents", { excerpts: file.excerpts || 0, documents: file.documents || 0 });
  const details = el("details.evidence-card", {}, [
    el("summary", { text: summary + (file.documents_only ? ` · ${t("documents only")}` : "")
      + ((file.conflicts || []).length ? ` · ${t("{count} conflicting values", { count: file.conflicts.length })}` : "") }),
    ...(file.searches || []).map((search) => searchBlock(search, client)),
  ]);
  if ((file.versions || []).length) {
    details.append(el("div.evidence-versions", {}, file.versions.map((group) => el("div.muted", {
      text: t("Versions of the same document: {list}; the newest is [{newest}]", {
        list: group.items.map((item) => `[${item.n}] ${item.name} (${item.date})`).join(", "), newest: group.newest }),
    }))));
  }
  // EV-5: two excerpts giving different values for the same subject, both with their sources, left unresolved
  if ((file.conflicts || []).length) {
    details.append(el("div.evidence-conflicts", {}, file.conflicts.map((item) => el("div.unsupported-claim", {
      text: t("Different values for {subject}: [{a}] {first} says {firstValue}; [{b}] {second} says {secondValue} (not resolved)", {
        subject: item.period ? `${item.subject} (${item.period})` : item.subject, a: item.first.n, first: item.first.name,
        firstValue: item.first.value, b: item.second.n, second: item.second.name, secondValue: item.second.value }),
    }))));
  }
  const grounding = file.grounding;
  if (grounding) {
    const backed = grounding.checked - (grounding.unsupported || []).length;
    const text = grounding.checked
      ? t("Document check: {backed} of {checked} statements backed by the excerpts", { backed, checked: grounding.checked })
      : t("Document check: nothing to verify");
    details.append(el("div.evidence-grounding", {}, [
      el("div", { text: text }),
      ...(grounding.unsupported || []).map((sentence) => el("div.unsupported-claim", { text: `– ${sentence}` })),
    ]));
  }
  return details;
}

/** Wraps the sentences the document check could not back, in the rendered answer, with a mark (code left alone). */
export function markUnsupported(root, sentences) {
  const wanted = (sentences || []).map((sentence) => sentence.trim()).filter((sentence) => sentence.length >= 12);
  if (!wanted.length || !root) return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => (node.parentElement.closest("pre, code, mark") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const sentence = wanted.find((candidate) => node.nodeValue.includes(candidate));
    if (!sentence) continue;
    const [before, after] = [node.nodeValue.slice(0, node.nodeValue.indexOf(sentence)), node.nodeValue.slice(node.nodeValue.indexOf(sentence) + sentence.length)];
    const fragment = document.createDocumentFragment();
    fragment.append(before, el("mark.unsupported-claim", { title: t("Not backed by the excerpts of your documents: verify it"), text: sentence }), after);
    node.replaceWith(fragment);
  }
}

/** Turns the "[3]" citation numbers of a rendered answer into links to its sources (code is left alone). */
export function linkCitations(root, sources) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => (node.parentElement.closest("pre, code, a") || !/\[\d{1,3}\]/.test(node.nodeValue)
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const fragment = document.createDocumentFragment();
    node.nodeValue.split(/(\[\d{1,3}\])/).forEach((piece) => {
      const source = /^\[\d{1,3}\]$/.test(piece) ? sources.get(piece.slice(1, -1)) : null;
      if (source && isSafeHttpUrl(source.url)) {
        fragment.append(el("a.citation", { href: source.url, target: "_blank", rel: "noopener noreferrer", title: source.title,
          text: piece.slice(1, -1), onclick: source.open || null }));
      } else {
        fragment.append(piece);
      }
    });
    node.replaceWith(fragment);
  }
}
