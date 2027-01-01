// @ts-check
/**
 * Making an artifact from the artifacts page (artifacts_page.js), without the chat:
 *
 *   CREATE_TILES        the coloured tiles under "Create something new": Documents, Presentations, Spreadsheet,
 *                       Design, Data, CodiCEBook (a Jupyter notebook), Whiteboard, Voice (a text-to-speech studio), Concept map, Timeline, Form /
 *                       calculator, Board, Quiz, Infographic, List, Page, React, Diagram, Code, SVG: every kind (a kind the engine does not store yet is a dim tile saying so: GET
 *                       /api/artifacts/kinds), then a "+" tile with the other kinds
 *   NEW_KINDS           the "+" menu's kinds (the same as the tiles)
 *   createBlank(kind)   POST /api/artifacts {kind, title, language} with no files: the engine's blank of the kind (its
 *                       sample words in the interface language) where it has
 *                       one; refused (an engine without blanks), the same call with this module's minimal source
 *                       (BLANK_SOURCES); the new artifact is then opened full screen, ready to edit
 *   importFile(file)    a file made into an artifact: text formats here (Markdown, text, CSV, HTML, SVG, Mermaid,
 *                       code, a Jupyter notebook .ipynb), the office ones (docx, xlsx, pptx, odt, ods, odp, pdf) through a new chat with the file
 *                       attached and the request in the message box (nothing is sent on its own)
 */

import { currentLanguage, mark, t } from "../i18n/index.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, announceChange, artifactsApi } from "./artifacts_api.js";
import { startChatWith } from "./artifact_chat_actions.js";

/** The tiles: [kind, label, Lucide icon, badge]. */
export const CREATE_TILES = [
  ["document", mark("Documents"), LUCIDE.file, ""],
  ["slides", mark("Presentations"), LUCIDE.presentation, ""],
  ["spreadsheet", mark("Spreadsheet"), LUCIDE.sheet, mark("Beta")],
  ["design", mark("Design"), LUCIDE.palette, ""],
  ["dashboard", mark("Data"), LUCIDE.chartColumn, ""],
  ["notebook", mark("CodiCEBook"), LUCIDE.notebook, mark("New")],
  ["whiteboard", mark("Whiteboard"), LUCIDE.shapes, mark("Beta")],
  ["voice", mark("Voice"), LUCIDE.audioLines, mark("Beta")],
  ["conceptmap", mark("Concept map"), LUCIDE.network, mark("New")],
  ["timeline", mark("Timeline"), LUCIDE.history, mark("New")],
  ["form", mark("Form / calculator"), LUCIDE.calculator, mark("New")],
  ["board", mark("Board"), LUCIDE.squareKanban, mark("New")],
  ["projectmap", mark("Project map"), LUCIDE.gitFork, mark("New")],
  ["audiosummary", mark("Audio summary"), LUCIDE.audioWaveform, mark("New")],
  ["explainer", mark("Animated explanation"), LUCIDE.squarePlay, mark("New")],
  ["quiz", mark("Quiz"), LUCIDE.graduationCap, ""],
  ["infographic", mark("Infographic"), LUCIDE.layoutTemplate, ""],
  ["tracker", mark("List"), LUCIDE.listTodo, ""],
  ["page", mark("Page (HTML)"), LUCIDE.appWindow, ""],
  ["react", mark("React"), LUCIDE.atom, ""],
  ["mermaid", mark("Diagram"), LUCIDE.workflow, ""],
  ["code", mark("Code"), LUCIDE.fileCode, ""],
  ["svg", mark("SVG"), LUCIDE.penTool, ""],
];

/** The "+" menu's kinds: every kind has its tile, so the same list (the menu adds the other ways to start). */
export const NEW_KINDS = CREATE_TILES.map(([kind, label, markup]) => [kind, label, markup]);

export const IMPORT_ACCEPT = ".ipynb,.md,.markdown,.txt,.csv,.tsv,.html,.htm,.svg,.mmd,.json,.js,.ts,.py,.css,.docx,.xlsx,.xls,.pptx,.odt,.ods,.odp,.pdf";
const OFFICE = /\.(docx|xlsx|xls|pptx|odt|ods|odp|pdf)$/i;
const CODE = /\.(js|ts|py|css|json)$/i;
export const MAX_IMPORT_BYTES = 4 * 1024 * 1024;
export const MAX_NOTEBOOK_IMPORT_BYTES = 12 * 1024 * 1024;   // the notebook kind's own limit (kinds/notebook.py)

/**
 * The minimal source of a blank artifact of `kind` (title in the user's language), or null for a kind this module
 * has none for (spreadsheet, whiteboard, voice and list: the engine's own blank only).
 * @param {string} kind
 * @param {string} title
 * @returns {{path: string, content: string}[] | null}
 */
export function blankSource(kind, title) {
  const heading = title || t("Untitled");
  switch (kind) {
    case "document": return [{ path: "index.md", content: `# ${heading}\n\n` }];
    case "slides": return [{ path: "slides.md", content: `# ${heading}\n\n${t("Write here")}\n` }];
    case "dashboard": return [
      { path: "dashboard.json", content: JSON.stringify({ title: heading, charts: [{ type: "table", title: t("Data"), data: "data.csv" }] }, null, 2) },
      { path: "data.csv", content: `${t("Name")},${t("Value")}\n` },
    ];
    case "design": return [{ path: "design.json", content: JSON.stringify({ width: 1200, height: 800, background: "#ffffff", shapes: [] }, null, 2) }];
    case "page": return [{ path: "index.html", content: `<!doctype html>\n<html><head><meta charset="utf-8"><title>${escapeHtml(heading)}</title></head>\n<body>\n<h1>${escapeHtml(heading)}</h1>\n</body></html>\n` }];
    case "react": return [{ path: "App.jsx", content: `export default function App() {\n  return <h1>${escapeHtml(heading)}</h1>;\n}\n` }];
    case "mermaid": return [{ path: "diagram.mmd", content: "flowchart LR\n  A --> B\n" }];
    case "code": return [{ path: "snippet.txt", content: "" }];
    case "svg": return [{ path: "image.svg", content: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 240"><text x="200" y="125" text-anchor="middle" font-family="sans-serif" font-size="24">${escapeHtml(heading)}</text></svg>\n` }];
    default: return null;
  }
}

/** @param {string} text */
function escapeHtml(text) {
  return String(text).replace(/[&<>"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;" }[char] || char));
}

/** The label of a kind of the create list. @param {string} kind */
export function kindLabel(kind) {
  return t((NEW_KINDS.find(([name]) => name === kind) || [kind, kind])[1]);
}

/**
 * A blank artifact of `kind` (see the module doc): the created record.
 * @param {any} client
 * @param {string} kind
 */
/**
 * A kind's name as a word inside a sentence: lower case, except a name with a capital past its first letter
 * (CodiCEBook, AppliCE, SVG), which is a proper name or an acronym and keeps its exact spelling.
 * @param {string} label
 */
export function inSentence(label) {
  return /[A-Z]/.test(label.slice(1)) ? label : label.toLowerCase();
}

export async function createBlank(client, kind) {
  const named = t("Untitled {kind}", { kind: inSentence(KINDS[kind] ? t(KINDS[kind].label) : kindLabel(kind)) });
  const title = named.charAt(0).toUpperCase() + named.slice(1);
  let created;
  try {
    created = await artifactsApi.create(client, { kind, title, files: [], language: currentLanguage() });
  } catch (error) {
    const files = blankSource(kind, title);
    if (!files || (error?.status && error.status !== 400 && error.status !== 422)) throw error;
    created = await artifactsApi.create(client, { kind, title, files });
  }
  const record = created?.artifact || created;
  announceChange({ id: record?.id });
  return record;
}

/** The text of a file. @param {Blob} file */
function readText(file) {
  return typeof file.text === "function" ? file.text() : new Response(file).text();
}

/**
 * The kind and files of a text file made into an artifact, or null (an office file: the chat converts it).
 * @param {string} name
 * @param {string} text
 */
export function importedSource(name, text) {
  const base = name.replace(/\.[^.]+$/, "") || t("Imported");
  const lower = name.toLowerCase();
  if (lower.endsWith(".ipynb")) return { kind: "notebook", title: base, files: [{ path: "notebook.ipynb", content: text }] };
  if (/\.(md|markdown|txt)$/.test(lower)) return { kind: "document", title: base, files: [{ path: "index.md", content: lower.endsWith(".txt") ? `# ${base}\n\n${text}` : text }] };
  if (/\.(csv|tsv)$/.test(lower)) {
    const csv = lower.endsWith(".tsv") ? text.replace(/\t/g, ",") : text;
    return { kind: "dashboard", title: base, files: [{ path: "data.csv", content: csv },
      { path: "dashboard.json", content: JSON.stringify({ title: base, charts: [{ type: "table", title: base, data: "data.csv", wide: true }] }, null, 2) }] };
  }
  if (/\.html?$/.test(lower)) return { kind: "page", title: base, files: [{ path: "index.html", content: text }] };
  if (lower.endsWith(".svg")) return { kind: "svg", title: base, files: [{ path: "image.svg", content: text }] };
  if (lower.endsWith(".mmd")) return { kind: "mermaid", title: base, files: [{ path: "diagram.mmd", content: text }] };
  if (CODE.test(lower)) return { kind: "code", title: base, files: [{ path: name.replace(/[^A-Za-z0-9._-]/g, "_"), content: text }] };
  return null;
}

/**
 * A file made into an artifact (module doc): the created record, or null when the chat took it over.
 * @param {any} client
 * @param {File} file
 */
export async function importFile(client, file) {
  if (OFFICE.test(file.name)) {
    startChatWith(t("Make an AppliCE from the attached file \"{name}\", keeping its content and structure: ", { name: file.name }));
    setTimeout(() => document.dispatchEvent(new CustomEvent("carlegid:attach-files", { detail: { files: [file] } })), 300);
    return null;
  }
  const limit = /\.ipynb$/i.test(file.name) ? MAX_NOTEBOOK_IMPORT_BYTES : MAX_IMPORT_BYTES;
  if (file.size > limit) throw new Error(t("The file is too large to import here (at most {size} MB)", { size: limit / 1048576 }));
  const source = importedSource(file.name, await readText(file));
  if (!source) throw new Error(t("This kind of file cannot be imported"));
  const created = await artifactsApi.create(client, { ...source, description: t("Imported from {name}", { name: file.name }) });
  const record = created?.artifact || created;
  announceChange({ id: record?.id });
  return record;
}
