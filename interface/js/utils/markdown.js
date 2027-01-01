/**
 * Rendering of the Markdown of the answers:
 *   marked (parsing) + DOMPurify (security) + KaTeX (formulas) + highlight.js (code); KaTeX and
 *   highlight.js are loaded on demand (utils/vendor_loader.js)
 *   + header of the code blocks with "Copy", "Canvas" and, for HTML/SVG, "Preview"
 *   + inline code that names a project file (`src/app.py:42`) opens it in the canvas (utils/code_refs.js).
 *
 * Security:
 *   - only http/https links are allowed (no javascript:)
 *   - remote images and video players are loaded only with a click, never while the WEB button is red (an image hidden in an
 *     answer could otherwise send data to an external server)
 *   - the model output is untrusted: a dedicated DOMPurify instance drops every element or attribute that
 *     loads a remote resource by itself (srcset, style, video/audio/svg...), form controls (phishing),
 *     id/name (DOM clobbering: a fake #dialog-layer would capture the permission dialogs) and the
 *     interface's own classes (only "language-*" of the code blocks stays). KaTeX and highlight.js run
 *     AFTER the sanitizer on trusted libraries, so their markup (classes, inline styles) is not affected.
 */

import { t } from "../i18n/index.js";
import { linkCodeRefs } from "./code_refs.js";
import { copyToClipboard, el, icon } from "./dom.js";
import { ICONS } from "./icons.js";
import { enhanceTables } from "./table_copy.js";
import { highlightCode, typesetFormula } from "./vendor_loader.js";
import { webBlocked } from "./web_blocked.js";

window.marked.setOptions({ gfm: true, breaks: false });

// Strict policy for the untrusted Markdown (model output, documents): its own instance, so the hooks
// below never apply to any other use of DOMPurify.
const SANITIZE_OPTIONS = {
  ADD_ATTR: ["target"],
  FORBID_TAGS: ["form", "button", "textarea", "select", "option", "optgroup", "datalist", "fieldset", "output",
    "video", "audio", "source", "track", "picture", "svg", "math", "style", "template", "dialog"],
  FORBID_ATTR: ["id", "name", "style", "srcset", "sizes", "background", "poster", "action", "formaction",
    "ping", "xlink:href", "usemap"],
  SANITIZE_NAMED_PROPS: true,
  ALLOW_DATA_ATTR: false,
};
const CODE_LANGUAGE_CLASS = /^language-[\w+#-]+$/;
const purifier = window.DOMPurify(window);
purifier.addHook("uponSanitizeAttribute", (node, data) => {
  // Only the language of the code blocks: no interface class (e.g. a full-screen "dialog-backdrop")
  if (data.attrName !== "class") return;
  const kept = String(data.attrValue || "").split(/\s+/).filter((name) => CODE_LANGUAGE_CLASS.test(name)).join(" ");
  if (kept) data.attrValue = kept;
  else data.keepAttr = false;
});
purifier.addHook("afterSanitizeAttributes", (node) => {
  if (node.nodeName === "INPUT") {
    // Only the disabled checkboxes of the task lists ("- [x] done"); <input type=image> would load a remote image
    if ((node.getAttribute("type") || "").toLowerCase() !== "checkbox") node.remove();
    else node.setAttribute("disabled", "");
  } else if (node.nodeName === "IMG" && node.hasAttribute("src")) {
    // The image must not load while the fragment is built: decorateImage() decides (local, engine, or click)
    node.setAttribute("data-source", node.getAttribute("src"));
    node.removeAttribute("src");
  }
});

/** Sanitizes the HTML produced by marked from untrusted Markdown (exported for the tests). */
export function sanitizeMarkdownHtml(html) {
  return purifier.sanitize(html, SANITIZE_OPTIONS);
}

const PREVIEWABLE_LANGUAGES = new Set(["html", "svg", "xml"]);
const MATH_PLACEHOLDER = (index) => `KATEXPH${index}KATEXPH`;
const MATH_PLACEHOLDER_PATTERN = /KATEXPH(\d+)KATEXPH/g;
// Not global: a global regex keeps lastIndex between test() calls and would skip the next text node
const HAS_MATH_PLACEHOLDER = /KATEXPH\d+KATEXPH/;
// $$...$$  \[...\]  \(...\)  $...$ (the closing $ not followed by a digit: "$5 and $10" is not a formula)
const MATH_PATTERN = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$([^\s$](?:[^$\n]*?[^\s$])?)\$(?!\d)/g;

let engineBaseUrl = "";
let tokenDecorator = (url) => url;
let openPreviewHandler = null;
let openHtmlPreviewHandler = null;

// ---------------------------------------------------------------------------
// Configuration (set at startup by main.js)
// ---------------------------------------------------------------------------

/** Engine address, used to show the images referenced with a local path. */
export function setEngineBaseUrl(url) {
  engineBaseUrl = url;
}

/** Function that adds the session token to the links. */
export function setTokenDecorator(decorator) {
  tokenDecorator = decorator;
}

/** Function that opens a preview (video) in the right panel. */
export function setPreviewHandler(handler) {
  openPreviewHandler = handler;
}

/** Function that shows the live preview of HTML/SVG code in the canvas. */
export function setHtmlPreviewHandler(handler) {
  openHtmlPreviewHandler = handler;
}

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------

/** URL of the embeddable player for YouTube/Vimeo links, otherwise null. */
export function videoEmbedUrl(url) {
  try {
    const parsed = new URL(url);
    const host = parsed.hostname.replace(/^(www|m)\./, "");
    let id = null;
    if (host === "youtube.com" && parsed.pathname === "/watch") id = parsed.searchParams.get("v");
    else if (host === "youtube.com" && /^\/(shorts|embed|live)\//.test(parsed.pathname)) id = parsed.pathname.split("/")[2];
    else if (host === "youtu.be") id = parsed.pathname.slice(1).split("/")[0];
    if (id) return `https://www.youtube-nocookie.com/embed/${id}?autoplay=1&rel=0`;
    if (host === "vimeo.com" && /^\/\d+$/.test(parsed.pathname)) return `https://player.vimeo.com/video${parsed.pathname}`;
  } catch (_) { /* invalid URL */ }
  return null;
}

export function isSafeHttpUrl(url) {
  return /^https?:\/\//i.test(url || "");
}

function safeDecode(text) {
  try { return decodeURIComponent(text); } catch (_) { return text; }
}

// ---------------------------------------------------------------------------
// Mathematical formulas (KaTeX)
// ---------------------------------------------------------------------------

/**
 * Replaces the formulas with placeholders before the Markdown parsing (which would otherwise
 * alter _ and * inside the formulas). Code (``` and `) is not touched.
 */
function extractMath(text) {
  const formulas = [];      // KaTeX is loaded on demand (vendor_loader.js): the formulas are extracted anyway
  const parts = text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g);
  const processed = parts.map((part, index) => {
    if (index % 2 === 1) return part;        // code block or inline code
    return part.replace(MATH_PATTERN, (match, block, bracket, paren, inline) => {
      const source = block ?? bracket ?? paren ?? inline;
      formulas.push({ source, display: block !== undefined || bracket !== undefined });
      return MATH_PLACEHOLDER(formulas.length - 1);
    });
  });
  return { text: processed.join(""), formulas };
}

function restoreMath(container, formulas) {
  if (!formulas.length) return;
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  const nodes = [];
  while (walker.nextNode()) if (HAS_MATH_PLACEHOLDER.test(walker.currentNode.nodeValue)) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const fragment = document.createDocumentFragment();
    let last = 0;
    const value = node.nodeValue;
    value.replace(MATH_PLACEHOLDER_PATTERN, (match, index, offset) => {
      fragment.append(value.slice(last, offset));
      const formula = formulas[Number(index)];
      if (formula) {
        const span = document.createElement("span");
        typesetFormula(span, formula.source, formula.display);     // now, or when KaTeX has been loaded
        fragment.append(span);
      } else {
        fragment.append(match);             // the text itself contains a placeholder-like word: kept as written
      }
      last = offset + match.length;
      return match;
    });
    fragment.append(value.slice(last));
    node.replaceWith(fragment);
  }
}

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------

/** Converts the Markdown into a safe DOM fragment. */
export function renderMarkdown(text) {
  const { text: withoutMath, formulas } = extractMath(text || "");
  const html = sanitizeMarkdownHtml(window.marked.parse(withoutMath));
  const container = el("div.markdown", { html });
  restoreMath(container, formulas);
  container.querySelectorAll("a").forEach((link) => decorateLink(link));
  container.querySelectorAll("img").forEach((image) => decorateImage(image));
  container.querySelectorAll("blockquote").forEach((quote) => decorateHint(quote));
  return container;
}

/** "> **Hint:** ..." blockquotes ("Explain my choices" mode) are shown as hint callouts. */
function decorateHint(quote) {
  const first = quote.querySelector("p > strong:first-child, strong:first-child");
  if (first && /^hint\s*:?$/i.test(first.textContent.trim())) quote.classList.add("hint-callout");
}

function decorateLink(link) {
  const href = link.getAttribute("href") || "";
  if (!isSafeHttpUrl(href) && !href.startsWith("#")) {
    link.removeAttribute("href");            // no javascript:, file:, etc.
    return;
  }
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const embed = videoEmbedUrl(link.href);
  if (embed && openPreviewHandler) {
    const watch = el("button.watch-button", { title: t("Watch in the panel on the right"), text: `▶ ${t("Watch here")}` });
    watch.addEventListener("click", () => webBlocked() ? (watch.textContent = `⛔ ${WEB_BLOCKED_NOTE()}`) : openPreviewHandler({
      id: `link-${link.href}`, kind: "preview", preview_kind: "video_embed", embed_url: embed,
      source_url: link.href, title: link.textContent.slice(0, 60) || t("Video"),
    }));
    link.after(watch);
  }
}

function decorateImage(image) {
  const source = image.getAttribute("data-source") || "";
  image.removeAttribute("data-source");
  image.addEventListener("error", () => image.remove());
  // Local path (e.g. /home/...): the engine serves it, only if it is a registered file of the chat
  if (source.startsWith("/") && !source.startsWith("/api/")) {
    image.src = tokenDecorator(`${engineBaseUrl}/api/files/by-path?path=${encodeURIComponent(safeDecode(source))}`);
    return;
  }
  if (source.startsWith(`${engineBaseUrl}/api/`) || source.startsWith("/api/")) {
    image.src = source;
    return;
  }
  // Remote image: it is loaded only on explicit request of the user
  let host = "";
  try { host = new URL(source).hostname; } catch (_) { /* invalid URL */ }
  const label = host ? t("Load image from {host}", { host }) : t("Load image from an external site");
  const loader = el("button.remote-image-button", { text: `🖼 ${label}`, title: source });
  loader.addEventListener("click", () => {
    if (webBlocked()) {                      // even on a click: the address may carry data out (2026-12-18)
      loader.textContent = `⛔ ${WEB_BLOCKED_NOTE()}`;
      return;
    }
    if (isSafeHttpUrl(source)) {
      image.referrerPolicy = "no-referrer";
      image.src = source;
      loader.replaceWith(image);
    }
  });
  image.replaceWith(loader);
}

const WEB_BLOCKED_NOTE = () => t("Not loaded: the red WEB button blocks the Internet");

/** Language declared in the block (```python) or guessed by highlight.js. */
export function detectLanguage(codeElement) {
  const match = (codeElement.className || "").match(/language-([\w+#-]+)/);
  return match ? match[1] : "";
}

/**
 * Replaces the <pre><code> elements with decorated blocks.
 * onOpenCanvas(code, language) is called by the "Canvas" button.
 * During streaming (highlight=false) the code is not re-highlighted at every fragment.
 * The inline code spans that are file references become links (only in a chat with a project folder).
 * Every table gets a "Copy table" button (utils/table_copy.js) once its part of the answer is complete.
 * later(element, work), when given, decides when the colours are added (an older turn of a long chat: near the view).
 */
export function enhanceCodeBlocks(container, onOpenCanvas, highlight = true, later = null) {
  const blocks = [];
  container.querySelectorAll("pre > code").forEach((codeElement) => {
    const pre = codeElement.parentElement;
    const language = detectLanguage(codeElement);
    const code = codeElement.textContent;
    if (highlight) highlightCode(codeElement, language, later);   // now, or when highlight.js has been loaded

    const copyButton = el("button", { title: t("Copy the code") }, [icon(ICONS.copy), el("span", { text: t("Copy") })]);
    copyButton.addEventListener("click", async () => {
      await copyToClipboard(code);
      copyButton.replaceChildren(icon(ICONS.check), el("span", { text: t("Copied") }));
      setTimeout(() => copyButton.replaceChildren(icon(ICONS.copy), el("span", { text: t("Copy") })), 1800);
    });
    const canvasButton = el("button", { title: t("Open in the canvas"), onclick: () => onOpenCanvas(code, language) },
      [icon(ICONS.canvas), el("span", { text: t("Canvas") })]);
    const previewButton = PREVIEWABLE_LANGUAGES.has(language.toLowerCase()) && openHtmlPreviewHandler
      ? el("button", { title: t("Show the result"), onclick: () => openHtmlPreviewHandler(code, language) },
        [icon(ICONS.play), el("span", { text: t("Preview") })])
      : null;

    const wrapper = el("div.code-block", {}, [
      el("div.code-block-header", {}, [
        el("span", { text: language || t("code") }),
        el("div.code-block-actions", {}, [previewButton, canvasButton, copyButton]),
      ]),
    ]);
    pre.replaceWith(wrapper);
    wrapper.append(pre);
    blocks.push({ code, language });
  });
  if (highlight) enhanceTables(container);                   // "Copy table" (not while a table is still streaming)
  linkCodeRefs(container);
  return blocks;
}
