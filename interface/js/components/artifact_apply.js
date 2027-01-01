// @ts-check
/**
 * "Apply to the artifact": a small local model sometimes answers a change of the open artifact with the new source in
 * a code block instead of calling artifact_publish. When a turn sent with the open artifact (artifact_chat_chip.js)
 * ends, its answer is looked at once:
 *
 *   offered   exactly ONE code block, of the language of the artifact's source file (Markdown for a document, HTML
 *             for a page, JSON for a design...: languagesFor), and no artifact card of that artifact in the answer
 *             (artifact_publish was called: nothing to apply)
 *   button    "Apply to the artifact" in the block's header; a click (never on its own) publishes the block as the new
 *             source file: PUT /api/artifacts/{id} {files: [{path, content}], base_version, label}; a newer version
 *             meanwhile is refused by the engine (409) and said so
 * The panel then shows the new version (artifact_viewer.js showLatest).
 */

import { t } from "../i18n/index.js";
import { TEXTS, kindText } from "./artifact_noun.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";
import { announceChange, artifactsApi } from "./artifacts_api.js";

const enc = encodeURIComponent;
const ANY = null;

/** The code-block languages that fit a source file (null: any language, e.g. the code kind). @param {string} path */
export function languagesFor(path) {
  const extension = String(path || "").split(".").pop()?.toLowerCase() || "";
  return {
    md: ["md", "markdown", ""], markdown: ["md", "markdown", ""], html: ["html", "htm", "xml"], htm: ["html", "htm"],
    json: ["json", "jsonc"], jsx: ["jsx", "js", "javascript", "tsx", "react"], mmd: ["mermaid", "mmd", ""],
    svg: ["svg", "xml", "html"], csv: ["csv", ""],
  }[extension] || ANY;
}

/**
 * The one code block of an answer that fits, or null.
 * @param {Element} answer the assistant turn's element
 * @param {string} artifactId
 * @param {string[] | null} languages
 */
export function applicableBlock(answer, artifactId, languages) {
  if (!answer) return null;
  if ([...answer.querySelectorAll(".artifact-card")].some((card) => card.getAttribute("data-artifact-id") === artifactId)) return null;
  const blocks = [...answer.querySelectorAll(".code-block")];
  if (blocks.length !== 1) return null;
  const header = blocks[0].querySelector(".code-block-header")?.querySelector("span");
  const language = String(header?.textContent || "").trim().toLowerCase();
  const fits = languages === ANY || languages.includes(language) || (languages.includes("") && /^(code|codice|text|plaintext)$/.test(language));
  const code = blocks[0].querySelector("pre code")?.textContent || "";
  return fits && code.trim() ? { block: blocks[0], code } : null;
}

/**
 * The button on a block: a click publishes `code` as the new source of the artifact.
 * @param {any} client
 * @param {{id: string}} artifact
 * @param {{block: Element, code: string}} found
 * @param {{path: string, version: number}} source
 */
export function offerApply(client, artifact, found, source) {
  const actions = found.block.querySelector(".code-block-actions");
  if (!actions || actions.querySelector(".artifact-apply")) return null;
  const button = el("button.artifact-apply", { type: "button", title: t("Publish this code as a new version of what is open beside the chat") },
    [icon(LUCIDE.check), el("span", { text: kindText(artifact, TEXTS.apply) })]);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await client.request(`/api/artifacts/${enc(artifact.id)}`, { method: "PUT", body: {
        files: [{ path: source.path, content: found.code }], base_version: source.version, label: t("Applied from the chat") } });
    } catch (error) {
      button.disabled = false;
      showToast(error.status === 409 ? t("It changed meanwhile: ask again on its current version") : error.message, { error: true });
      return;
    }
    button.replaceChildren(icon(LUCIDE.check), el("span", { text: t("Applied") }));
    announceChange({ id: artifact.id });
    import("./artifact_viewer.js").then((m) => m.showLatest(client, artifact.id, null, { open: false })).catch(() => {});
  });
  actions.prepend(button);
  return button;
}

/** The turn being watched: {client, artifact, started} (one at a time: the newest message wins). */
let pending = null;
let listening = false;

/** When CarlEgid is no longer busy after the watched turn: its answer is looked at once. */
async function turnEnded() {
  const watched = pending;
  pending = null;
  const answers = document.querySelectorAll?.(".turn.turn-assistant");
  const answer = answers?.[answers.length - 1];
  let source;
  try { source = await artifactsApi.source(watched.client, watched.artifact.id); } catch (_) { return; }
  const found = applicableBlock(answer, watched.artifact.id, languagesFor(source?.path));
  if (found && source?.path) offerApply(watched.client, watched.artifact, found, { path: source.path, version: Number(source.version) });
}

/**
 * Watches the turn just sent with the open artifact.
 * @param {any} client
 * @param {{id: string, kind: string}} artifact
 */
export function watchTurn(client, artifact) {
  pending = { client, artifact, started: false };
  if (listening) return;
  listening = true;
  appState.on("busy", (busy) => {
    if (!pending) return;
    if (busy) { pending.started = true; return; }
    if (pending.started) turnEnded();
  });
}
