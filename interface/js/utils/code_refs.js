// @ts-check
/**
 * Clickable code references of the answers: an inline code span that is exactly a project file (`src/app.py:42`,
 * `src/app.py:42-51`, `README.md`) becomes a button that opens those lines in the canvas
 * (GET /api/conversations/{id}/code, engine/coding/workspace/code_excerpt.py).
 *
 * Only in a chat bound to a project folder, for the owner (the engine reads the computer's files): elsewhere the span
 * stays plain text. The model's text only ever goes through textContent.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "./dom.js";

// Optional "./", '/'-separated segments of [\w.@+-], an extension, optional ":line" or ":line-end"
const REFERENCE = /^(?:\.\/)?((?:[\w.@+-]+\/)*[\w@+-][\w.@+-]*\.([A-Za-z0-9]{1,10}))(?::(\d{1,7})(?:-(\d{1,7}))?)?$/;
// A bare "name.ext" is a file only with one of these extensions (`os.path`, `self.run` stay code)
const FILE_EXTENSIONS = new Set(("py pyi ipynb js mjs cjs jsx ts tsx json jsonc md rst txt html htm css scss less xml svg " +
  "yaml yml toml ini cfg conf sh bash zsh ps1 bat sql c h cc cpp hpp cxx rs go java kt kts swift rb php r jl lua tex " +
  "bib cs fs dart scala vue svelte proto gradle csv tsv lock mk cmake dockerfile tf hcl graphql gql").split(" "));

/**
 * @typedef {{path: string, line: number | null, end: number | null, label: string}} CodeRef
 * @typedef {{available: () => boolean, open: (ref: CodeRef) => Promise<void> | void}} CodeRefHandler
 */

/**
 * The file reference written in a code span, or null when it is not one.
 * @param {string} text
 * @returns {CodeRef | null}
 */
export function parseCodeRef(text) {
  const match = REFERENCE.exec(String(text || "").trim());
  if (!match) return null;
  const [, path, extension, lineText, endText] = match;
  if (path.split("/").some((segment) => segment === ".." || segment === ".")) return null;
  if (!lineText && !path.includes("/") && !FILE_EXTENSIONS.has(extension.toLowerCase())) return null;
  const line = lineText ? Number(lineText) : null;
  const end = endText && line && Number(endText) > line ? Number(endText) : null;
  if (line === 0) return null;
  const name = path.split("/").pop();
  return { path, line, end, label: `${name}${line ? `:${line}` : ""}${end ? `-${end}` : ""}` };
}

/** @type {CodeRefHandler | null} */
let handler = null;

/** @param {CodeRefHandler | null} next who opens the references (set by the canvas) */
export function setCodeRefHandler(next) {
  handler = next;
}

/**
 * Turns the inline code spans of a rendered answer that name a project file into "code-ref" buttons.
 * @param {Element} container
 */
export function linkCodeRefs(container) {
  const opener = handler;
  if (!opener || !opener.available()) return;
  container.querySelectorAll("code").forEach((code) => {
    if (code.closest("pre, .code-ref")) return;
    const text = code.textContent || "";
    const ref = parseCodeRef(text);
    if (!ref) return;
    const button = el("button.code-ref", { type: "button", title: t("Open {file} in the canvas", { file: ref.path }) },
      [el("code", { text })]);
    button.addEventListener("click", () => opener.open(ref));
    code.replaceWith(button);
  });
}

/**
 * The handler of the web interface: fetches the excerpt of the current chat and opens it in the canvas.
 * @param {{client: any, canvas: {open: Function}, toast: (text: string) => void,
 *          chat?: () => any, owner?: () => boolean}} parts
 * @returns {CodeRefHandler}
 */
export function codeRefOpener({ client, canvas, toast, chat = () => appState.get("currentConversation"),
  owner = () => appState.get("config")?.access?.owner !== false }) {
  return {
    available: () => Boolean(chat()?.code_folder) && owner(),
    async open(ref) {
      const conversation = chat();
      if (!conversation?.id) return;
      try {
        const excerpt = await client.codeExcerpt(conversation.id, ref.path, ref.line, ref.end);
        canvas.open(excerpt.text, excerpt.language, {
          title: ref.label, firstLine: excerpt.start, totalLines: excerpt.total_lines,
          focus: excerpt.line ? [excerpt.line, excerpt.line_end || excerpt.line] : null,
        });
      } catch (error) {
        const missing = error?.status === 404 || error?.status === 403;
        toast(missing || !error?.message ? t("File not found in the project") : error.message);
      }
    },
  };
}
