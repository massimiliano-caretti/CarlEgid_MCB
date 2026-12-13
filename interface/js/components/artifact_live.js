// @ts-check
/**
 * The live preview of an artifact being written (docs/ARTIFACTS.md §7 "Live preview"): while the model writes it,
 * the panel beside the chat builds it up (artifact_writing.js feeds the text: the "artifact_draft" events of a
 * streamed artifact_publish call, or a fenced block written in the answer).
 *
 *   previewMode(kind, path, text)   html | svg | markdown | mermaid | source
 *   closableHtml(text)              partial HTML safe to parse: a tag, comment or entity cut at the end is left out
 *                                   (the parser itself closes the open elements)
 *   inert(root)                     scripts, frames, objects, base, meta and links removed, on* handlers and
 *                                   javascript: addresses dropped (the frame runs no script anyway)
 *   createScheduler(run)            at most one render per interval (MIN_INTERVAL_MS, 4 a second), on an animation
 *                                   frame, coalesced; the interval grows with what a render costs (4x its time, at
 *                                   most MAX_INTERVAL_MS), so a long artifact never makes the page heavy
 *   createLivePreview({kind, path, client})   {element, push(text, info), finish(), destroy()}
 *
 * The renderers: html and svg go into a sandboxed frame with NO script (sandbox="allow-same-origin" only, so the
 * interface can change its document in place with the shared morph routine, utils/dom_morph.js, and a
 * Content-Security-Policy that loads nothing from outside): the nodes already there stay, so the frame never flickers
 * and keeps its scroll. Markdown is rendered and sanitized like the answers (utils/markdown.js) into the same frame.
 * A diagram is drawn by the engine (/api/diagrams/render) only when the text written so far parses, at most one at a
 * time. React and code show their source growing, highlighted line by line (only the new lines are highlighted:
 * linear in the artifact's length); the artifact itself takes the panel when it is published. Nothing here takes
 * the focus; the frame follows the end of the text while the user has not scrolled it up.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import "../utils/dom_morph.js";
import { codeLines } from "./artifact_code_view.js";

export const MIN_INTERVAL_MS = 250;
export const MAX_INTERVAL_MS = 2000;
export const DIAGRAM_INTERVAL_MS = 1000;
const CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:";
// a page keeps the browser's own defaults (as it will be served); a picture and a document get a frame of their own
const BASE_CSS = "a{pointer-events:none}body.svg{margin:0;display:grid;place-items:center;min-height:100vh}"
  + "body.svg>svg{max-width:calc(100% - 32px);height:auto}"
  + "body.markdown{color-scheme:light dark;max-width:46rem;margin:0 auto;padding:24px;font:16px/1.6 system-ui,sans-serif}"
  + ".markdown img{max-width:100%}.markdown pre{overflow:auto;padding:12px;border-radius:8px;background:rgba(127,127,127,.12)}"
  + ".markdown table{border-collapse:collapse}.markdown td,.markdown th{border:1px solid rgba(127,127,127,.35);padding:4px 8px}";
const SKELETON = `<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="${CSP}">`
  + `<style>${BASE_CSS}</style></head><body></body></html>`;
const REMOVED = "script,iframe,frame,frameset,object,embed,base,meta,link,portal,noscript";
const LANGUAGES = { source: "script", html: "markup", svg: "markup", markdown: "markdown", mermaid: "plain" };
const URL_ATTRIBUTES = ["href", "src", "action", "formaction", "xlink:href", "data"];

/**
 * The renderer of a draft.
 * @param {string|null|undefined} kind
 * @param {string|null|undefined} path
 * @param {string} [text]
 */
export function previewMode(kind, path, text = "") {
  const extension = String(path || "").split(".").pop()?.toLowerCase() || "";
  const head = String(text || "").slice(0, 400);
  if (kind === "react" || kind === "code" || ["jsx", "tsx", "js", "ts", "py", "css", "json"].includes(extension)) return "source";
  if (kind === "mermaid" || extension === "mmd") return "mermaid";
  if (kind === "svg" || extension === "svg" || /^\s*(<\?xml[^>]*>\s*)?<svg\b/i.test(head)) return "svg";
  if (kind === "document" || extension === "md") return "markdown";
  if (kind === "page" || extension === "html" || /^\s*<(!doctype|html|head|body|div|main|section|style|h1|p)\b/i.test(head)) return "html";
  return "source";
}

/** @param {string} text */
export function closableHtml(text) {
  let value = String(text || "");
  const comment = value.lastIndexOf("<!--");
  if (comment >= 0 && value.indexOf("-->", comment) < 0) value = value.slice(0, comment);
  const open = value.lastIndexOf("<");
  if (open >= 0 && value.indexOf(">", open) < 0) value = value.slice(0, open);
  return value.replace(/&[#a-zA-Z0-9]{0,12}$/, "");
}

/** @param {any} root a Document or an element */
export function inert(root) {
  for (const node of [...root.querySelectorAll(REMOVED)]) node.remove();
  for (const node of [...root.querySelectorAll("*")]) {
    for (const attribute of [...node.attributes]) {
      const name = attribute.name.toLowerCase();
      if (name.startsWith("on") || name === "srcdoc" || (URL_ATTRIBUTES.includes(name) && /^\s*(javascript|vbscript|data:text\/html)/i.test(attribute.value))) {
        node.removeAttribute(attribute.name);
      }
    }
  }
  return root;
}

/**
 * @param {() => void} run
 * @param {{now?: () => number, frame?: (callback: () => void) => any, later?: (callback: () => void, ms: number) => any}} [hooks]
 */
export function createScheduler(run, hooks = {}) {
  const now = hooks.now || (() => performance.now());
  const frame = hooks.frame || ((callback) => (typeof requestAnimationFrame === "function" ? requestAnimationFrame(callback) : setTimeout(callback, 16)));
  const later = hooks.later || ((callback, ms) => setTimeout(callback, ms));
  let interval = MIN_INTERVAL_MS;
  let last = -Infinity;
  let waiting = false;
  let stopped = false;
  const fire = () => {
    if (stopped) return;
    waiting = false;
    const started = now();
    last = started;
    try { run(); } finally {
      interval = Math.min(MAX_INTERVAL_MS, Math.max(MIN_INTERVAL_MS, (now() - started) * 4));
    }
  };
  return {
    request() {
      if (waiting || stopped) return;
      waiting = true;
      const wait = Math.max(0, last + interval - now());
      if (wait > 0) later(() => frame(fire), wait); else frame(fire);
    },
    flush() { if (!stopped) fire(); },
    stop() { stopped = true; },
    get interval() { return interval; },
  };
}

/**
 * The growing, highlighted source: only the complete lines added since the last call are highlighted.
 * @param {HTMLElement} code
 * @param {string} language
 */
function sourceView(code, language) {
  let done = 0;                                   // characters already shown as complete lines
  let count = 0;
  const tail = el("div.artifact-code-line.artifact-live-tail");
  const row = (tokens) => {
    count += 1;
    return el("div.artifact-code-line", {}, [el("span.artifact-code-number", { text: String(count), "aria-hidden": "true" }),
      el("span.artifact-code-text", {}, tokens.length ? tokens.map((token) => (token.cls ? el(`span.tok-${token.cls}`, { text: token.text }) : token.text)) : ["​"])]);
  };
  code.append(tail);
  return (/** @type {string} */ text) => {
    if (text.length < done) { done = 0; count = 0; code.replaceChildren(tail); }
    const end = text.lastIndexOf("\n");
    if (end >= done) {
      const lines = codeLines(text.slice(done, end), language);
      code.insertBefore(el("div.artifact-live-chunk", {}, lines.map(row)), tail);
      done = end + 1;
    }
    tail.replaceChildren(el("span.artifact-code-number", { text: String(count + 1), "aria-hidden": "true" }),
      el("span.artifact-code-text", { text: text.slice(done) || "​" }));
  };
}

/**
 * The preview of a draft (see the module doc).
 * @param {{kind?: string|null, path?: string|null, client?: any}} options
 */
export function createLivePreview({ kind = null, path = null, client = null } = {}) {
  let text = "";
  let mode = previewMode(kind, path);
  let chosen = "preview";                          // the user's choice of view
  let view = mode === "source" ? "source" : "preview";
  let follow = true;
  let ready = false;
  let finished = false;
  let diagramBusy = false;
  let diagramShown = "";
  let diagramAt = -Infinity;
  const frame = /** @type {HTMLIFrameElement} */ (el("iframe.artifact-live-frame", { sandbox: "allow-same-origin", srcdoc: SKELETON,
    title: t("Live preview of the artifact being written"), tabindex: "-1", referrerpolicy: "no-referrer" }));
  const diagram = el("div.artifact-live-diagram", { hidden: true });
  const code = el("code");
  const source = el("pre.artifact-code-body.artifact-live-source", { tabindex: "0", "aria-label": t("Source being written") }, [code]);
  let showSource = sourceView(code, LANGUAGES[mode] || "plain");
  const note = el("p.artifact-live-note.muted", { hidden: mode !== "source",
    text: t("The preview appears when the code is complete.") });
  const size = el("span.artifact-live-size.muted", { "aria-live": "off" });
  const buttons = {
    preview: el("button.artifact-live-tab", { type: "button", "aria-pressed": "true", onclick: () => { chosen = "preview"; setView("preview"); } },
      [icon(LUCIDE.eye), el("span", { text: t("Preview") })]),
    source: el("button.artifact-live-tab", { type: "button", "aria-pressed": "false", onclick: () => { chosen = "source"; setView("source"); } },
      [icon(LUCIDE.codeXml), el("span", { text: t("Source") })]),
  };
  const tabs = el("div.artifact-live-tabs", { role: "group", "aria-label": t("View") }, [buttons.preview, buttons.source]);
  const stage = el("div.artifact-live-stage", {}, [frame, diagram, source]);
  const element = el("div.artifact-live.building", { "data-mode": mode }, [
    el("div.artifact-live-bar", {}, [el("span.artifact-live-dot", { "aria-hidden": "true" }),
      el("span.artifact-live-label", { text: t("Live preview") }), size, el("span.artifact-toolbar-spacer"), tabs]),
    note, stage]);

  const frameDocument = () => { try { return frame.contentDocument; } catch (_) { return null; } };
  frame.addEventListener("load", () => {
    ready = true;
    const page = frameDocument();
    page?.defaultView?.addEventListener("scroll", () => {
      const view = page.defaultView;
      if (!view) return;
      follow = view.scrollY + view.innerHeight >= page.documentElement.scrollHeight - 48;
    }, { passive: true });
    scheduler.request();
  });
  function setView(name) {
    view = mode === "source" ? "source" : name;
    for (const [key, button] of Object.entries(buttons)) button.setAttribute("aria-pressed", String(key === view));
    tabs.hidden = mode === "source";
    frame.hidden = view !== "preview" || mode === "mermaid";
    diagram.hidden = view !== "preview" || mode !== "mermaid";
    source.hidden = view !== "source";
    note.hidden = mode !== "source";
    element.setAttribute("data-mode", mode);
    scheduler.request();
  }

  function renderFrame() {
    const page = frameDocument();
    const Morph = /** @type {any} */ (globalThis).CarlEgidMorph;
    if (!page?.body || !Morph || typeof DOMParser === "undefined") return;
    let wanted;
    if (mode === "markdown") {
      if (!markdown) { loadMarkdown(); return; }
      wanted = new DOMParser().parseFromString(`<body class="markdown">${markdown.sanitizeMarkdownHtml(/** @type {any} */ (window).marked.parse(text))}</body>`, "text/html");
    } else {
      wanted = new DOMParser().parseFromString(closableHtml(text), "text/html");
      if (mode === "svg") wanted.body.classList.add("svg");
    }
    inert(wanted);
    const holder = wanted.createElement("div");
    for (const style of [...wanted.head.querySelectorAll("style")]) holder.append(style);
    holder.append(...wanted.body.childNodes);
    const view = page.defaultView;
    const atEnd = follow;
    Morph.syncAttributes(page.body, wanted.body, { changed: 0 });
    Morph.morphChildren(page.body, holder, {});
    if (atEnd && view && !finished) view.scrollTo(0, page.documentElement.scrollHeight);
  }

  /** @type {any} */
  let markdown = null;
  let markdownLoading = false;
  function loadMarkdown() {
    if (markdownLoading) return;
    markdownLoading = true;
    import("../utils/markdown.js").then((module) => { markdown = module; scheduler.request(); }).catch(() => { mode = "source"; setView("source"); });
  }

  function renderDiagram() {
    const complete = text.slice(0, text.lastIndexOf("\n") + 1).trim();
    const now = Date.now();
    if (!client || diagramBusy || !complete || complete === diagramShown) return;
    if (now - diagramAt < DIAGRAM_INTERVAL_MS && !finished) { setTimeout(() => scheduler.request(), DIAGRAM_INTERVAL_MS); return; }
    diagramBusy = true;
    diagramAt = now;
    Promise.all([client.request("/api/diagrams/render", { method: "POST", body: { text: complete, format: "mermaid" } }),
      import("./diagram_view.js")]).then(([result, module]) => {
      const svg = (result?.warnings || []).length ? null : module.safeSvg(result?.svg);
      if (svg) { diagram.replaceChildren(svg); diagramShown = complete; }      // only a drawing that parses
    }).catch(() => {}).finally(() => { diagramBusy = false; if (text.trim() !== diagramShown) scheduler.request(); });
  }

  function render() {
    size.textContent = t("{count} characters", { count: text.length.toLocaleString() });
    if (view === "source" || mode === "source") { showSource(text); if (view === "source") return; }
    if (mode === "mermaid") { renderDiagram(); return; }
    if (ready) renderFrame();
  }
  const scheduler = createScheduler(render);
  setView(view);

  return {
    element,
    /** The whole draft so far; info: {kind, path} once the model wrote them. @param {string} next @param {{kind?: string, path?: string}} [info] */
    push(next, info = {}) {
      text = String(next || "");
      const wanted = previewMode(info.kind || kind, info.path || path, text);
      if (wanted !== mode) {
        mode = wanted;
        code.replaceChildren();
        showSource = sourceView(code, LANGUAGES[mode] || "plain");
        setView(chosen);
      }
      scheduler.request();
    },
    finish() { finished = true; element.classList.remove("building"); scheduler.flush(); },
    destroy() { scheduler.stop(); element.remove(); },
    get mode() { return mode; },
  };
}
