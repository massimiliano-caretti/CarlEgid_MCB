// @ts-check
/**
 * DESK-05: the desktop agent's ink in the CarlEgid window, the fallback that works on every desktop (Wayland too).
 * The same virtual pointer, arrows, boxes, circles, highlights and notes the X11 overlay draws on the screen, drawn as
 * an SVG layer over the preview of the shared screen (camera_mode.js's ScreenMode panel: .screen-panel
 * .camera-video-wrap). Imported by desktop_overlay.js only (desktop_agent.overlay on).
 *   never a click     the layer has pointer-events: none: a click on the ink reaches what is under it
 *   never a frame     the frames sent to a model are drawn from the video track itself (CameraMode.captureBlob), never
 *                     from the page, so the ink cannot be in them; and while the engine grabs a frame of the screen
 *                     (state.fence) the layer is hidden before the engine is told it may grab
 *   where             drawn only when the shared surface is the whole screen ("monitor"): a window or a tab does not
 *                     share the screen's coordinates; the bar alone says where then
 */

import { t } from "../i18n/index.js";

const SVG = "http://www.w3.org/2000/svg";

/**
 * @param {string} name
 * @param {Record<string, any>} attributes
 * @param {any[]} [children]
 */
function svg(name, attributes, children = []) {
  const node = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, String(value));
  for (const child of children) node.append(child);
  return node;
}

/** A {key, params[, prefix]} text of the engine in the interface's language. */
export function spoken(/** @type {any} */ text) {
  if (!text) return "";
  if (typeof text === "string") return text;
  const inner = t(text.key, text.params || {});
  return text.prefix ? t(text.prefix, { what: inner }) : inner;
}

/**
 * The SVG nodes of one item (screen pixels: the layer's viewBox is the screen). `k` (>= 1) is how many screen pixels
 * one pixel of the preview holds: the pointer and the labels keep their size on a small preview.
 */
export function shapes(/** @type {any} */ item, k = 1) {
  const x = Number(item.x) || 0, y = Number(item.y) || 0;
  const nodes = [];
  if (item.kind === "pointer") {
    nodes.push(svg("circle", { cx: x, cy: y, r: 18 * k, class: "ink-stroke" }));
    nodes.push(svg("path", { d: `M${x} ${y}l0 ${24 * k}l${6 * k} ${-6 * k}l${5 * k} ${10 * k}l${4 * k} ${-2 * k}`
      + `l${-5 * k} ${-10 * k}l${8 * k} 0z`, class: "ink-fill" }));
  } else if (item.kind === "arrow") {
    const x2 = Number(item.x2) || x, y2 = Number(item.y2) || y, angle = Math.atan2(y2 - y, x2 - x);
    const head = [-0.45, 0.45].map((side) => `${x2 - 16 * k * Math.cos(angle + side)},${y2 - 16 * k * Math.sin(angle + side)}`);
    nodes.push(svg("path", { d: `M${x} ${y}L${x2} ${y2}M${head[0]}L${x2} ${y2}L${head[1]}`, class: "ink-stroke" }));
  } else if (item.kind === "box" || item.kind === "highlight") {
    nodes.push(svg("rect", { x, y, width: Number(item.w) || 0, height: Number(item.h) || 0,
      class: item.kind === "highlight" ? "ink-stroke ink-highlight" : "ink-stroke" }));
  } else if (item.kind === "circle") {
    nodes.push(svg("circle", { cx: x, cy: y, r: Math.max(4, Number(item.r) || 24), class: "ink-stroke" }));
  }
  const words = spoken(item.kind === "note" ? item.text : item.label);
  if (words) {
    const label = svg("text", { x: item.kind === "note" ? x : x + 24 * k, y: item.kind === "note" ? y + 16 * k : y + 40 * k,
      class: "ink-note", "font-size": 15 * k });
    label.textContent = words.slice(0, 80);
    nodes.push(label);
  }
  return nodes;
}

/** True when the screen share shows the whole screen (its coordinates are the ink's). */
export function sharesMonitor(/** @type {any} */ video) {
  const track = video?.srcObject?.getVideoTracks?.()[0];
  const surface = track?.getSettings?.().displaySurface;
  return surface === undefined ? Boolean(track) : surface === "monitor";
}

export function createInk() {
  /** @type {SVGSVGElement | null} */
  let layer = null;
  let drawn = 0;

  const host = () => {
    const wrap = document.querySelector(".screen-panel:not([hidden]) .camera-video-wrap");
    const video = wrap?.querySelector("video");
    return wrap && video && sharesMonitor(video) ? { wrap, video } : null;
  };

  return {
    /**
     * Draws the engine's state over the shared screen; returns whether ink is on view.
     * @param {any} state GET /api/system/desktop-agent/overlay
     */
    render(state) {
      const found = host();
      const items = Array.isArray(state?.items) ? state.items : [];
      if (!found || !items.length) {
        layer?.remove();
        layer = null;
        drawn = 0;
        return false;
      }
      const width = state.screen?.[0] || found.video.videoWidth || 1920;
      const height = state.screen?.[1] || found.video.videoHeight || 1080;
      if (!layer || layer.parentElement !== found.wrap) {
        layer?.remove();
        layer = /** @type {SVGSVGElement} */ (/** @type {unknown} */ (svg("svg", { class: "desktop-ink",
          "aria-hidden": "true", preserveAspectRatio: "xMidYMid meet" })));
        found.wrap.append(layer);
      }
      layer.setAttribute("viewBox", `0 0 ${width} ${height}`);
      // exactly over the video's own box (object-fit: contain = the viewBox's "meet")
      const video = found.video;
      Object.assign(layer.style, { left: `${video.offsetLeft}px`, top: `${video.offsetTop}px`,
        width: `${video.offsetWidth}px`, height: `${video.offsetHeight}px` });
      const shown = Math.min(video.offsetWidth / width, video.offsetHeight / height) || 1;
      const k = Math.max(1, 1 / shown);
      layer.replaceChildren(...items.flatMap((/** @type {any} */ item) => shapes(item, k)));
      layer.style.visibility = state.fence ? "hidden" : "";
      drawn = items.length;
      return true;
    },
    /** Hidden at once (a frame is being grabbed, the Stop): nothing of it stays on view. */
    hide() {
      if (layer) layer.style.visibility = "hidden";
    },
    remove() {
      layer?.remove();
      layer = null;
      drawn = 0;
    },
    get count() { return drawn; },
  };
}
