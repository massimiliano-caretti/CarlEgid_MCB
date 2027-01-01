/**
 * Diagram view of the right panel (preview_kind "diagram": create_diagram and inspect_file on draw.io / Mermaid /
 * PlantUML / Graphviz files, engine/tools/media/diagrams.py).
 *
 *  - the SVG of the chat file is fetched and placed inline after sanitising it (no scripts, event handlers, links,
 *    external images, foreignObject or CSS urls; a <use> of the drawing's own #id and images embedded as PNG / JPEG /
 *    GIF / WebP data are kept: create_svg / inspect_file show user SVGs here too): CarlEgid's own drawing then follows the panel's light / dark
 *    theme through its CSS variables (css/canvas.css), a drawing of a real renderer (Graphviz...) keeps its colours
 *  - zoom out / in / fit, downloads of the SVG, the PNG and the written sources (.mmd, .puml, .dot, .drawio)
 *  - when the SVG cannot be shown, the PNG preview
 * renderDiagramText() draws a code block of the canvas ("Preview" of a mermaid / dot / plantuml block) through
 * POST /api/diagrams/render.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const REMOVED_ELEMENTS = "script, foreignObject, iframe, object, embed, animate, set, animateMotion, animateTransform, audio, video";
// References kept: a <use> of an element of the same drawing (#id), an <image> embedded as PNG / JPEG / GIF / WebP data
const SAFE_REFERENCE = { use: /^#[\w.:-]+$/, image: /^data:image\/(png|jpe?g|gif|webp);base64,[\w+/=\s]+$/i };
const ZOOM_STEP = 1.25;

/** A safe inline copy of an SVG text (null when it is not an SVG). */
export function safeSvg(text) {
  const parsed = new DOMParser().parseFromString(String(text || ""), "image/svg+xml");
  const svg = parsed.documentElement;
  if (!svg || svg.nodeName.toLowerCase() !== "svg" || parsed.getElementsByTagName("parsererror").length) return null;
  svg.querySelectorAll(REMOVED_ELEMENTS).forEach((node) => node.remove());
  svg.querySelectorAll("a").forEach((link) => link.replaceWith(...link.childNodes));     // links unwrapped
  svg.querySelectorAll("style").forEach((style) => {
    if (/@import|url\s*\(|expression\s*\(/i.test(style.textContent)) style.remove();
  });
  [svg, ...svg.querySelectorAll("*")].forEach((node) => {
    [...node.attributes].forEach((attribute) => {
      const name = attribute.name.toLowerCase();
      const value = attribute.value || "";
      const isReference = name === "href" || name.endsWith(":href");
      const allowed = isReference && SAFE_REFERENCE[node.nodeName.toLowerCase()]?.test(value.trim());
      if (name.startsWith("on") || (isReference && !allowed)
        || (!allowed && /url\s*\(|javascript:/i.test(value) && !/^url\(#[\w-]+\)$/.test(value.trim()))) {
        node.removeAttribute(attribute.name);
      }
    });
  });
  return document.importNode(svg, true);
}

/** Natural size of an SVG (viewBox, else width / height). */
function naturalSize(svg) {
  const box = (svg.getAttribute("viewBox") || "").split(/[\s,]+/).map(Number);
  if (box.length === 4 && box[2] > 0 && box[3] > 0) return { width: box[2], height: box[3] };
  return { width: parseFloat(svg.getAttribute("width")) || 600, height: parseFloat(svg.getAttribute("height")) || 400 };
}

class ZoomableSvg {
  constructor(stage) {
    this.stage = stage;
    this.zoom = 0;            // 0 = fit the panel width
    this.svg = null;
  }

  show(svg) {
    this.svg = svg;
    this.size = naturalSize(svg);
    svg.removeAttribute("width");
    svg.removeAttribute("height");
    if (!svg.getAttribute("viewBox")) svg.setAttribute("viewBox", `0 0 ${this.size.width} ${this.size.height}`);
    this.stage.replaceChildren(svg);
    this.apply();
  }

  apply() {
    if (!this.svg) return;
    if (this.zoom === 0) {
      this.svg.style.width = "100%";
      this.svg.style.maxWidth = `${Math.max(this.size.width, 320)}px`;
    } else {
      this.svg.style.maxWidth = "none";
      this.svg.style.width = `${Math.round(this.size.width * this.zoom)}px`;
    }
    this.svg.style.height = "auto";
  }

  step(factor) {
    const current = this.zoom || (this.svg ? this.svg.getBoundingClientRect().width / this.size.width : 1) || 1;
    this.zoom = Math.min(8, Math.max(0.1, current * factor));
    this.apply();
  }

  fit() {
    this.zoom = 0;
    this.apply();
  }

  controls() {
    return [
      el("button.canvas-action", { onclick: () => this.step(1 / ZOOM_STEP), title: t("Zoom out") }, ["−"]),
      el("button.canvas-action", { onclick: () => this.step(ZOOM_STEP), title: t("Zoom in") }, ["+"]),
      el("button.canvas-action", { onclick: () => this.fit(), title: t("Fit to the panel") }, [t("Fit")]),
    ];
  }
}

export class DiagramView {
  /** @param {{svg_id: string, png_id?: string, title: string, files?: {id: string, name: string, format: string}[]}} preview */
  constructor(preview, client) {
    this.preview = preview;
    this.client = client;
    this.status = el("span.diagram-status.muted", { text: t("Loading the diagram...") });
    this.stage = el("div.diagram-stage.diagram-view");
    this.zoomer = new ZoomableSvg(this.stage);
    this.root = el("div.diagram-viewer", {}, [this.renderToolbar(), this.stage]);
    this.load();
  }

  download(id, label, name = "") {
    return el("a.canvas-action", { href: this.client.fileUrl({ url: `/api/files/${id}` }, true), download: name }, [label]);
  }

  renderToolbar() {
    const files = (this.preview.files || []).map((file) => this.download(file.id, file.name, file.name));
    return el("div.diagram-toolbar", {}, [
      ...this.zoomer.controls(),
      this.download(this.preview.svg_id, "SVG"),
      this.preview.png_id ? this.download(this.preview.png_id, "PNG") : null,
      ...files,
      this.status,
    ]);
  }

  async load() {
    try {
      const response = await this.client.request(`/api/files/${this.preview.svg_id}`);
      const svg = safeSvg(await response.text());
      if (!svg) throw new Error(t("not an SVG image"));
      this.zoomer.show(svg);
      this.status.textContent = "";
    } catch (error) {
      this.status.textContent = t("The diagram cannot be shown: {error}", { error: error.message });
      if (this.preview.png_id) {
        this.stage.replaceChildren(el("img.diagram-fallback", { src: this.client.fileUrl({ url: `/api/files/${this.preview.png_id}` }), alt: this.preview.title || "" }));
      }
    }
  }
}

/** Languages of a code block that the canvas can draw as a diagram -> the syntax sent to the engine. */
export const DIAGRAM_LANGUAGES = { mermaid: "mermaid", mmd: "mermaid", dot: "dot", graphviz: "dot", gv: "dot", plantuml: "plantuml", puml: "plantuml" };

/** The drawing of a code block (CarlEgid's layout), as an element for the canvas editor area. */
export function renderDiagramText(client, code, language) {
  const stage = el("div.diagram-stage.diagram-view");
  const zoomer = new ZoomableSvg(stage);
  const status = el("span.diagram-status.muted", { text: t("Drawing the diagram...") });
  const root = el("div.diagram-viewer", {}, [el("div.diagram-toolbar", {}, [...zoomer.controls(), status]), stage]);
  client.request("/api/diagrams/render", { method: "POST", body: { text: code, format: DIAGRAM_LANGUAGES[(language || "").toLowerCase()] || null } })
    .then((result) => {                     // request() already parsed the JSON
      const svg = safeSvg(result.svg);
      if (!svg) throw new Error(t("not an SVG image"));
      zoomer.show(svg);
      status.textContent = (result.warnings || []).length ? t("Some lines were not understood and were skipped") : "";
    })
    .catch((error) => { status.textContent = t("The diagram cannot be shown: {error}", { error: error.message }); });
  return root;
}
