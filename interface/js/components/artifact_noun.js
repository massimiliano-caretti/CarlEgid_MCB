// @ts-check
/**
 * The name the user sees for an artifact (the owner, 2026-12-14). A page, a React app, a dashboard, a deck, a quiz, an
 * infographic, a sheet, a whiteboard, a list, a voice or a design is an "AppliCE" ("Applicazione di CarlEgid"): a proper
 * name written always and only "AppliCE", the same in the singular and the plural and in every language (Italian:
 * un'AppliCE, l'AppliCE, le AppliCE; English: an AppliCE, two AppliCE). The static kinds keep their own
 * name: document (Document), mermaid (Diagram), code (Code), svg (SVG image). The place that lists them all is the
 * "Showcase" ("Vetrina"). Code names, routes, settings and data keep the word "artifact": only what is shown changes.
 *
 *   nounGroup(kind)                 "applice" | "document" | "diagram" | "code" | "svg" (a record or a kind name)
 *   nounOf(kind)                    the noun alone, translated ("AppliCE", "Documento", "Diagramma", ...)
 *   kindText(kind, texts, params)   the sentence of `texts` ({applice, document, diagram, code, svg}, each marked with
 *                                   mark()) for that kind, translated: articles and agreement change with the noun in
 *                                   most languages, so each kind has its own sentence, never a noun put in a slot
 * The engine has the same groups (engine/assistant/artifacts/naming.py).
 */

import { mark, t } from "../i18n/index.js";

/** kind -> its group (every kind not listed is an AppliCE). */
const STATIC = { document: "document", mermaid: "diagram", code: "code", svg: "svg" };
const NOUNS = { applice: mark("AppliCE"), document: mark("Document"), diagram: mark("Diagram"), code: mark("Code"),
  svg: mark("SVG image") };

/** @param {any} kind a kind name or a record with .kind @returns {"applice"|"document"|"diagram"|"code"|"svg"} */
export function nounGroup(kind) {
  const name = kind && typeof kind === "object" ? kind.kind : kind;
  return /** @type {any} */ (Object.hasOwn(STATIC, String(name)) ? STATIC[String(name)] : "applice");
}

/** The noun of a kind (or record), translated. @param {any} kind */
export function nounOf(kind) {
  return t(NOUNS[nounGroup(kind)]);
}

/**
 * The sentence for the kind of the object, translated (the AppliCE one when the kind has none of its own).
 * @param {any} kind @param {Record<string, string>} texts @param {Record<string, any>} [params]
 */
export function kindText(kind, texts, params) {
  return t(texts[nounGroup(kind)] || texts.applice, params);
}

/** The sentences that name the object open or listed, one per group (kindText(record, TEXTS.deleted)). */
export const TEXTS = {
  untitled: { applice: mark("Untitled AppliCE"), document: mark("Untitled document"), diagram: mark("Untitled diagram"),
    code: mark("Untitled code"), svg: mark("Untitled SVG image") },
  titled: { applice: mark("AppliCE: {title}"), document: mark("Document: {title}"), diagram: mark("Diagram: {title}"),
    code: mark("Code: {title}"), svg: mark("SVG image: {title}") },
  actions: { applice: mark("AppliCE actions"), document: mark("Document actions"), diagram: mark("Diagram actions"),
    code: mark("Code actions"), svg: mark("SVG image actions") },
  created: { applice: mark("AppliCE created"), document: mark("Document created"), diagram: mark("Diagram created"),
    code: mark("Code created"), svg: mark("SVG image created") },
  updated: { applice: mark("AppliCE updated · version {version}"), document: mark("Document updated · version {version}"),
    diagram: mark("Diagram updated · version {version}"), code: mark("Code updated · version {version}"),
    svg: mark("SVG image updated · version {version}") },
  open: { applice: mark("Open the AppliCE"), document: mark("Open the document"), diagram: mark("Open the diagram"),
    code: mark("Open the code"), svg: mark("Open the SVG image") },
  share: { applice: mark("Share the AppliCE"), document: mark("Share the document"), diagram: mark("Share the diagram"),
    code: mark("Share the code"), svg: mark("Share the SVG image") },
  remove: { applice: mark("Delete the AppliCE?"), document: mark("Delete the document?"), diagram: mark("Delete the diagram?"),
    code: mark("Delete the code?"), svg: mark("Delete the SVG image?") },
  deleted: { applice: mark("AppliCE deleted"), document: mark("Document deleted"), diagram: mark("Diagram deleted"),
    code: mark("Code deleted"), svg: mark("SVG image deleted") },
  pinned: { applice: mark("AppliCE pinned"), document: mark("Document pinned"), diagram: mark("Diagram pinned"),
    code: mark("Code pinned"), svg: mark("SVG image pinned") },
  unpinned: { applice: mark("AppliCE unpinned"), document: mark("Document unpinned"), diagram: mark("Diagram unpinned"),
    code: mark("Code unpinned"), svg: mark("SVG image unpinned") },
  error: { applice: mark("This AppliCE has an error"), document: mark("This document has an error"),
    diagram: mark("This diagram has an error"), code: mark("This code has an error"), svg: mark("This SVG image has an error") },
  apply: { applice: mark("Apply to the AppliCE"), document: mark("Apply to the document"), diagram: mark("Apply to the diagram"),
    code: mark("Apply to the code"), svg: mark("Apply to the SVG image") },
};

/** The fallback title of an object without one ("Untitled AppliCE", "Untitled document", ...). @param {any} kind */
export function untitled(kind) {
  return kindText(kind, TEXTS.untitled);
}

/** Its title, or the fallback "Untitled …" of its kind. @param {any} record */
export function titleOf(record) {
  return record?.title || untitled(record);
}
