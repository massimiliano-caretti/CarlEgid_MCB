// @ts-check
/**
 * The rendered comparison of two versions (docs/ARTIFACTS.md §7 "Compare versions"): the Code view's Changes bar gets
 * "Compare visually" for a page, a document, a picture or a dashboard; it shows the two versions as pages, with what
 * was added (green), removed (red, dashed) and changed (amber) outlined. The engine marks the blocks
 * (GET .../versions/{n}/visual-diff?against=m, engine/assistant/artifacts/visual_diff.py); this module only shows them.
 *
 *   VISUAL_KINDS                         = visual_diff.py VISUAL_KINDS
 *   framedPage(html)                     the page as a frame's srcdoc: a Content-Security-Policy that loads nothing and
 *                                        the highlight styles first (the frame has no allow-scripts: nothing of the
 *                                        page runs, and its links do not navigate)
 *   visualTool(client, state, host, now, before, back)   the "Compare visually" button of the Changes bar (null when
 *                                        the kind has no static page or there is no older version)
 *   renderVisualDiff(answer, {back})     the view: a bar (versions, counts, notes, Side by side | Overlay, previous /
 *                                        next change, back to the source changes) over the frames
 *
 * Side by side scrolls both pages together; Overlay is the new page with the removed blocks put back, faded, where
 * they were. The choice is remembered (MODE_KEY). The previous / next buttons (and Alt+arrows, J / K in the view)
 * bring each change into sight and ring it.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";

export const VISUAL_KINDS = new Set(["page", "document", "svg", "dashboard"]);
export const MODE_KEY = "carlegid.artifactVisualDiff";
const CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; media-src data: blob:";
const MARKS = "[data-carlegid-diff]";
const HIGHLIGHT = "a{pointer-events:none}"
  + "[data-carlegid-diff]{scroll-margin:40vh 0}"
  + "[data-carlegid-diff=add]{outline:2px solid rgba(22,163,74,.9)!important;outline-offset:2px;background-color:rgba(22,163,74,.10)!important}"
  + "[data-carlegid-diff=del]{outline:2px dashed rgba(220,38,38,.9)!important;outline-offset:2px;background-color:rgba(220,38,38,.08)!important}"
  + "[data-carlegid-diff=change]{outline:2px solid rgba(217,119,6,.95)!important;outline-offset:2px;background-color:rgba(217,119,6,.10)!important}"
  + "[data-carlegid-diff=del][aria-hidden]{opacity:.6;text-decoration:line-through}"
  + "svg [data-carlegid-diff=add]{filter:drop-shadow(0 0 3px rgba(22,163,74,.95))}"
  + "svg [data-carlegid-diff=del]{filter:drop-shadow(0 0 3px rgba(220,38,38,.95))}"
  + "svg [data-carlegid-diff=change]{filter:drop-shadow(0 0 3px rgba(217,119,6,.95))}"
  + ".carlegid-diff-here{box-shadow:0 0 0 6px rgba(201,100,66,.45)!important;transition:box-shadow .2s}"
  + "@media (prefers-reduced-motion:reduce){.carlegid-diff-here{transition:none}}";
const HEAD = `<meta http-equiv="Content-Security-Policy" content="${CSP}"><style>${HIGHLIGHT}</style>`;
const DOCTYPE = /^\s*<!doctype[^>]*>/i;

/** @param {string} html */
export function framedPage(html) {
  const text = String(html || "");
  const doctype = text.match(DOCTYPE);
  return doctype ? `${doctype[0]}${HEAD}${text.slice(doctype[0].length)}` : `<!doctype html>${HEAD}${text}`;
}

function storedMode() {
  try { return localStorage.getItem(MODE_KEY) === "overlay" ? "overlay" : "side"; } catch (_) { return "side"; }
}
function storeMode(/** @type {string} */ mode) { try { localStorage.setItem(MODE_KEY, mode); } catch (_) { /* private window */ } }
const smooth = () => (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth");

/**
 * @param {any} client
 * @param {{artifact: any}} state
 * @param {HTMLElement} host the Code view's host
 * @param {number} now
 * @param {number|null} before
 * @param {() => void} back draws the source view again
 */
export function visualTool(client, state, host, now, before, back) {
  if (before === null || !VISUAL_KINDS.has(String(state.artifact?.kind || ""))) return null;
  const id = String(state.artifact.id);
  return el("button.artifact-changes-toggle.artifact-visual-toggle", { type: "button",
    title: t("Show what changed on the page itself, version {before} against {now}", { before, now }),
    onclick: async () => {
      host.replaceChildren(el("p.muted.artifact-code-loading", { text: t("Comparing the pages...") }));
      try {
        const answer = await client.request(`/api/artifacts/${encodeURIComponent(id)}/versions/${now}/visual-diff?against=${before}`);
        host.replaceChildren(renderVisualDiff(answer, { back }));
      } catch (error) {
        host.replaceChildren(el("p.error-box", { text: /** @type {Error} */ (error).message }));
      }
    } }, [icon(LUCIDE.columns2), el("span", { text: t("Compare visually") })]);
}

const REASONS = {
  kind: "This kind is drawn by its scripts: compare its source instead.",
  version: "There is no older version to compare with.",
  page: "One of the versions has no page to compare.",
  size: "These pages are too large to compare visually: compare their source instead.",
};

/**
 * @param {any} answer the engine's ArtifactVisualDiff
 * @param {{back: () => void}} options
 */
export function renderVisualDiff(answer, { back }) {
  const backButton = el("button.button.small", { type: "button", onclick: back }, [icon(LUCIDE.codeXml), el("span", { text: t("Source changes") })]);
  if (!answer?.supported) {
    return el("div.artifact-visual-diff.empty", {}, [
      el("p.muted", { text: t(REASONS[/** @type {keyof typeof REASONS} */ (answer?.reason)] || REASONS.page) }), backButton]);
  }
  const counts = answer.counts || { added: 0, removed: 0, changed: 0 };
  let mode = storedMode();
  let at = -1;
  const position = el("span.artifact-vdiff-position", { "aria-live": "polite" });
  const stage = el("div.artifact-vdiff-stage");
  /** @type {HTMLIFrameElement[]} */
  let frames = [];

  const frame = (/** @type {string} */ html, /** @type {string} */ label) => /** @type {HTMLIFrameElement} */ (el("iframe.artifact-vdiff-frame", {
    sandbox: "allow-same-origin", referrerpolicy: "no-referrer", title: label, srcdoc: framedPage(html) }));
  /** Every change as [frame, element]: Overlay in its one page; Side by side the new page's, then what went from the old. */
  const changes = () => {
    if (mode === "overlay") return [...(frames[0]?.contentDocument?.querySelectorAll(MARKS) || [])].map((node) => [frames[0], node]);
    const [older, newer] = frames;
    return [...[...(newer?.contentDocument?.querySelectorAll(MARKS) || [])].map((node) => [newer, node]),
      ...[...(older?.contentDocument?.querySelectorAll("[data-carlegid-diff=del]") || [])].map((node) => [older, node])];
  };
  const total = () => counts.added + counts.removed + counts.changed;
  /** A change brought to the middle of its own page only: scrollIntoView in these same-origin frames also scrolled
   *  every scrolling box of the interface around them (live 2026-12-13: the panel's header went off the screen). */
  const centre = (/** @type {HTMLIFrameElement} */ owner, /** @type {Element} */ node) => {
    const scroller = owner?.contentDocument?.scrollingElement;
    if (!scroller || typeof node.getBoundingClientRect !== "function") return;
    const box = node.getBoundingClientRect();
    const top = Math.max(0, scroller.scrollTop + box.top - Math.max(0, scroller.clientHeight - box.height) / 2);
    if (typeof scroller.scrollTo === "function") scroller.scrollTo({ top, behavior: smooth() });
    else scroller.scrollTop = top;
  };
  const showPosition = () => { position.textContent = at >= 0 ? t("{at} of {count}", { at: at + 1, count: total() }) : t("{count} changes", { count: total() }); };
  const go = (/** @type {number} */ step) => {
    const all = changes();
    if (!all.length) return;
    for (const [, node] of all) node.classList?.remove("carlegid-diff-here");
    at = (at + step + all.length) % all.length;
    const [owner, node] = /** @type {[HTMLIFrameElement, Element]} */ (all[at]);
    node.classList?.add("carlegid-diff-here");
    centre(owner, node);
    position.textContent = t("{at} of {count}", { at: at + 1, count: all.length });
  };
  /** @type {HTMLIFrameElement|null} */
  let leader = null;                                      // the page being scrolled by the user (the other follows)
  let release = 0;
  const linkScroll = (/** @type {HTMLIFrameElement} */ one, /** @type {HTMLIFrameElement} */ other) => {
    one.addEventListener("load", () => one.contentWindow?.addEventListener("scroll", () => {
      if (leader && leader !== one) return;              // the scroll this page was given
      const from = one.contentDocument?.scrollingElement, to = other.contentDocument?.scrollingElement;
      if (!from || !to) return;
      leader = one;
      to.scrollTop = (from.scrollTop / Math.max(1, from.scrollHeight - from.clientHeight)) * Math.max(0, to.scrollHeight - to.clientHeight);
      clearTimeout(release);
      release = Number(setTimeout(() => { leader = null; }, 120));
    }, { passive: true }));
  };
  const draw = () => {
    at = -1;
    stage.className = `artifact-vdiff-stage ${mode}`;
    if (mode === "overlay") {
      frames = [frame(answer.overlay || answer.after, t("Version {version} with what changed", { version: answer.version }))];
      stage.replaceChildren(el("div.artifact-vdiff-pane", {}, [frames[0]]));
    } else {
      frames = [frame(answer.before, t("Version {version}", { version: answer.against })),
        frame(answer.after, t("Version {version}", { version: answer.version }))];
      linkScroll(frames[0], frames[1]);
      linkScroll(frames[1], frames[0]);
      stage.replaceChildren(
        el("div.artifact-vdiff-pane", {}, [el("span.artifact-vdiff-label", { text: `v${answer.against}` }), frames[0]]),
        el("div.artifact-vdiff-pane", {}, [el("span.artifact-vdiff-label", { text: `v${answer.version}` }), frames[1]]));
    }
    showPosition();
  };
  const segment = (/** @type {string} */ name, /** @type {string} */ label, /** @type {string} */ markup) => el(`button.artifact-segment${mode === name ? ".on" : ""}`, {
    type: "button", role: "radio", "aria-checked": String(mode === name), "data-mode": name, onclick: () => {
      mode = name;
      storeMode(name);
      for (const button of switcher.querySelectorAll("button")) {
        const on = button.getAttribute("data-mode") === name;
        button.classList.toggle("on", on);
        button.setAttribute("aria-checked", String(on));
      }
      draw();
    } }, [icon(markup), el("span", { text: label })]);
  const switcher = el("div.artifact-segmented", { role: "radiogroup", "aria-label": t("Comparison layout") }, [
    segment("side", t("Side by side"), LUCIDE.columns2), segment("overlay", t("Overlay"), LUCIDE.layers)]);
  const legend = el("div.artifact-vdiff-legend", {}, [
    el("span.artifact-vdiff-count.add", { text: t("{count} added", { count: counts.added }) }),
    el("span.artifact-vdiff-count.del", { text: t("{count} removed", { count: counts.removed }) }),
    el("span.artifact-vdiff-count.change", { text: t("{count} changed", { count: counts.changed }) }),
  ]);
  const notes = [
    answer.styles_changed ? t("The styles changed too: the whole page may look different.") : null,
    answer.scripted ? t("This page runs scripts: the comparison shows what it holds before they run.") : null,
  ].filter(Boolean).map((text) => el("p.artifact-vdiff-note.muted", { text: String(text) }));
  const bar = el("div.artifact-vdiff-bar", { role: "toolbar", "aria-label": t("Visual comparison") }, [
    el("span.artifact-vdiff-versions", { text: `v${answer.against} → v${answer.version}` }),
    legend, el("span.artifact-toolbar-spacer"), switcher,
    el("button.artifact-tool.compact", { type: "button", title: t("Previous change"), "aria-label": t("Previous change"), onclick: () => go(-1) }, [icon(LUCIDE.chevronLeft)]),
    position,
    el("button.artifact-tool.compact", { type: "button", title: t("Next change"), "aria-label": t("Next change"), onclick: () => go(1) }, [icon(LUCIDE.chevronRight)]),
    backButton,
  ]);
  const view = el("div.artifact-visual-diff", { tabindex: "-1" }, [bar, ...notes, stage]);
  view.addEventListener("keydown", (event) => {
    if (event.target instanceof HTMLElement && /^(INPUT|TEXTAREA)$/.test(event.target.tagName)) return;
    if ((event.altKey && event.key === "ArrowDown") || event.key === "j") { event.preventDefault(); go(1); }
    else if ((event.altKey && event.key === "ArrowUp") || event.key === "k") { event.preventDefault(); go(-1); }
  });
  draw();
  return view;
}
