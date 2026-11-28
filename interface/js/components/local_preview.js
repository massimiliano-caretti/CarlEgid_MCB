// @ts-check
/**
 * Preview of a local development server in the right panel (the "Preview" button of the terminal panel, T41).
 *
 *   - only http(s)://localhost, 127.0.0.1 or [::1] (utils/ansi_text.js isLocalUrl), never another host, never
 *     CarlEgid's own ports: a page served by the person's dev server is not CarlEgid's origin, so it cannot reach
 *     the interface or the engine; the frame is sandboxed (scripts and forms of the page itself, no popups, no
 *     top-level navigation) and sends no referrer
 *   - annotations: "Annotate" lays a transparent layer over the page; a click drops a pin at that point and asks
 *     for a note, which is added to the message being written as
 *     "[Annotation on http://localhost:5173/ at x=120,y=340 of 1024x768]: the button is cut off"
 *     (the page is another origin: its elements cannot be read from here, so the pin is a position in the page)
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { isLocalUrl } from "../utils/ansi_text.js";

const FRAME_SANDBOX = "allow-scripts allow-forms allow-same-origin";

/**
 * Why an address cannot be previewed ("" = it can): another host, or a port of CarlEgid itself.
 * @param {string} url
 * @param {string[]} ownPorts ports of the interface and the engine
 */
export function previewRefusal(url, ownPorts) {
  if (!isLocalUrl(url)) return t("Only addresses of this computer (localhost) can be previewed.");
  const parsed = new URL(url);
  const port = parsed.port || (parsed.protocol === "https:" ? "443" : "80");
  if (ownPorts.includes(port)) return t("This address is CarlEgid itself: it is not previewed.");
  return "";
}

/**
 * The text of one annotation, as it goes into the message.
 * @param {string} url
 * @param {{x: number, y: number, width: number, height: number}} where
 * @param {string} note
 */
export function annotationText(url, where, note) {
  const point = `x=${Math.round(where.x)},y=${Math.round(where.y)} of ${Math.round(where.width)}x${Math.round(where.height)}`;
  return `[Annotation on ${url} at ${point}]: ${note.trim()}`;
}

export class LocalPreview {
  /**
   * @param {string} url
   * @param {{onAnnotate: (text: string) => void}} options
   */
  constructor(url, { onAnnotate }) {
    this.url = url;
    this.onAnnotate = onAnnotate;
    this.annotating = false;
    /** @type {{x: number, y: number, note: string}[]} */
    this.pins = [];
    this.frame = /** @type {HTMLIFrameElement} */ (el("iframe.local-preview-frame", {
      src: url, sandbox: FRAME_SANDBOX, referrerpolicy: "no-referrer", title: t("Preview of {url}", { url }),
    }));
    this.layer = el("div.local-preview-layer", { hidden: true, onclick: (event) => this.place(event) });
    this.toggle = el("button.button.small", { text: t("Annotate"), "aria-pressed": "false", onclick: () => this.setAnnotating(!this.annotating) });
    this.stage = el("div.local-preview-stage", {}, [this.frame, this.layer]);
    this.root = el("div.local-preview", {}, [
      el("div.local-preview-bar", {}, [
        el("code.local-preview-url", { text: url }),
        el("button.button.small", { text: t("Reload"), onclick: () => { this.frame.src = this.url; } }),
        this.toggle,
      ]),
      this.stage,
    ]);
  }

  /** The root, with its frame back in place (closing the panel removes every frame: it stops the page). */
  attach() {
    if (!this.frame.parentNode) this.stage.replaceChildren(this.frame, this.layer);
    return this.root;
  }

  /** @param {boolean} on */
  setAnnotating(on) {
    this.annotating = on;
    this.layer.hidden = !on;
    this.toggle.setAttribute("aria-pressed", String(on));
    this.toggle.textContent = on ? t("Done annotating") : t("Annotate");
  }

  /**
   * A click on the layer: a pin and a small form for its note.
   * @param {MouseEvent} event
   */
  place(event) {
    if (/** @type {HTMLElement} */ (event.target)?.closest?.(".local-preview-note")) return;   // a click in the form
    const box = this.layer.getBoundingClientRect();
    const where = { x: event.clientX - box.left, y: event.clientY - box.top, width: box.width, height: box.height };
    const input = /** @type {HTMLInputElement} */ (el("input", { placeholder: t("Your note on this point"), "aria-label": t("Note") }));
    const form = el("div.local-preview-note", {}, [input]);
    const pin = el("div.local-preview-pin", { title: "" }, [form]);
    pin.style.left = `${where.x}px`;
    pin.style.top = `${where.y}px`;
    const add = () => {
      const note = input.value.trim();
      if (!note) { pin.remove(); return; }
      this.pins.push({ x: where.x, y: where.y, note });
      form.remove();
      pin.title = note;
      pin.append(el("span.local-preview-pin-number", { text: String(this.pins.length) }));
      this.onAnnotate(annotationText(this.url, where, note));
    };
    input.addEventListener("keydown", (key) => {
      if (key.key === "Enter") { key.preventDefault(); add(); }
      if (key.key === "Escape") pin.remove();
    });
    form.append(el("button.button.small.primary", { text: t("Add the note"), onclick: add }));
    this.layer.append(pin);
    input.focus();
  }
}
