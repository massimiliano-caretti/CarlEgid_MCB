/**
 * The avatar's window out of the browser (the owner, 2026-11-16: "spostarla anche al di fuori della finestra del browser").
 *
 * The companion's own node (never a copy) moves into a real OS window the user can drag anywhere on the desktop and
 * resize: a Document Picture-in-Picture window (Chrome / Edge 116+, always on top), else a small popup window
 * (window.open, e.g. Firefox). Its listeners, canvas and state travel with it; the page's stylesheets and theme
 * attributes are copied over and kept in step. When that window closes (by the user or popIn()) the node goes back
 * exactly where it was. Opening needs a user gesture: call popOut() straight from a click, before any await.
 *
 * Maximised on the screen it is on (the owner, 2026-11-16: "massimizzare la finestra anche nello schermo dove viene
 * posizionata"): Chrome keeps a Picture-in-Picture window at most half its screen each way, ignores moveTo() there
 * and refuses fullscreen (measured, Chrome 157), so maximise moves the node into a normal window opened by its own
 * window (Chrome keeps a new window on its opener's screen without the Window Management permission) that fills
 * that screen's work area; the system can maximise or fullscreen it too. Restore asks for a Picture-in-Picture window
 * of the previous size again (Chrome picks its place), else that window shrinks back to its previous size and place.
 * A popup host is simply moved and resized on its own screen.
 */

const WINDOW_NAME = "carlegid-companion";
const MIN_SIZE = { width: 240, height: 300 };
// the look of the page too (UNS-20, state/appearance.js): scheme, contrast, accent, font, text size, motion
const MIRRORED = ["data-theme", "style", "lang", "class", "dir", "data-scheme", "data-contrast", "data-accent", "data-font",
  "data-text-size", "data-motion"];

/** Which separate window this browser can give it: "pip", "popup" or "" (none). */
export function popoutKind(view = window) {
  if (view.documentPictureInPicture?.requestWindow) return "pip";
  return typeof view.open === "function" ? "popup" : "";
}

export class CompanionPopout {
  /** `onMove(win, keep)`: after each move (its window, or null back in the page; `keep`: not the user's choice, it
   *  was closed or the page left); `onResize`: its window resized. */
  constructor(node, { onMove = () => {}, onResize = () => {}, title = "" } = {}) {
    Object.assign(this, { node, onMove, onResize, title });
    this.win = null;
    this.kind = "";                                     // "pip" or "popup": the window hosting it now
    this.saved = null;                                  // the window before it was maximised
    this.page = null;
    this.anchor = null;
    this.observer = null;
    this.restore = () => this.popIn();                  // the window closed by the user
    this.leave = () => this.popIn(true);                // the page goes away
    this.resized = () => this.onResize();
  }

  get open() { return Boolean(this.win); }

  /** Moves the node into a separate window; resolves to true when it went, false when the browser refused. */
  popOut() {
    if (this.win) return Promise.resolve(true);
    this.pending = this.pending || this.moveOut().finally(() => { this.pending = null; });   // a double click: one window
    return this.pending;
  }

  async moveOut() {
    const page = this.node.ownerDocument.defaultView;
    const box = this.node.getBoundingClientRect();
    const size = { width: Math.max(MIN_SIZE.width, Math.round(box.width)),
                   height: Math.max(MIN_SIZE.height, Math.round(box.height)) };
    let kind = popoutKind(page);
    let win = null;
    try {
      win = kind === "pip"
        ? await page.documentPictureInPicture.requestWindow(size)     // first: keeps the gesture
        : this.openPopup(page, size);
    } catch (_) {
      kind = "popup";
      win = this.openPopup(page, size);                 // PiP refused (no gesture, policy): try a popup
    }
    if (!win || win.closed || !win.document) return false;
    this.page = page;
    this.anchor = page.document.createComment("companion");
    this.node.before(this.anchor);
    this.node.classList.add("popped-out");
    this.adopt(win, kind);
    page.addEventListener("pagehide", this.leave);       // the tab closes or reloads: the window too
    this.onMove(win);
    return true;
  }

  /** The node into `win` (moved, never cloned) with the page's look; the window it leaves closes. */
  adopt(win, kind) {
    const old = this.win;
    if (old) this.release(old);
    Object.assign(this, { win, kind });
    this.prepare(this.page.document, win.document);
    win.document.body.append(this.node);
    win.addEventListener("pagehide", this.restore);
    win.addEventListener("resize", this.resized);
    if (old && !old.closed) old.close();
  }

  release(win) {
    this.observer?.disconnect();
    this.observer = null;
    try {
      win.removeEventListener("pagehide", this.restore);
      win.removeEventListener("resize", this.resized);
    } catch (_) { /* already gone */ }
  }

  /** Back in the page, where it was; the separate window closes. */
  popIn(keep = false) {
    const win = this.win;
    if (!win) return;
    this.release(win);
    Object.assign(this, { win: null, kind: "", saved: null });
    this.page?.removeEventListener("pagehide", this.leave);
    this.node.classList.remove("popped-out");
    if (this.anchor?.isConnected) this.anchor.replaceWith(this.node);
    else this.anchor?.ownerDocument.body.append(this.node);
    this.anchor = null;
    if (!win.closed) win.close();
    this.onMove(null, keep);
  }

  // ------------------------------------------------------------ maximised on its screen
  /** True while the window fills the screen it is on. */
  get maximized() { return Boolean(this.win && this.saved); }

  /** From a click in the window (a new window needs the gesture): maximised, or back to the size it had. */
  toggleMaximize() {
    if (!this.win) return Promise.resolve(false);
    return this.maximized ? this.restoreSize() : Promise.resolve(this.maximize());
  }

  maximize() {
    const win = this.win;
    const { screen } = win;                              // the screen the window is on now
    const area = { left: screen.availLeft ?? 0, top: screen.availTop ?? 0,
                   width: screen.availWidth, height: screen.availHeight };
    const before = { kind: this.kind, left: win.screenX, top: win.screenY, width: win.outerWidth,
                     height: win.outerHeight, inner: { width: win.innerWidth, height: win.innerHeight } };
    if (this.kind === "pip") {
      // its own window opens it, so it starts on its screen; the page as the opener only when that is refused
      const big = this.openPopup(win, area) || this.openPopup(this.page, area);
      if (!big) return false;
      this.adopt(big, "popup");
    }
    this.place(this.win, area);
    this.saved = before;
    this.onMove(this.win);
    return true;
  }

  async restoreSize() {
    const { saved: before, win } = this;
    this.saved = null;
    if (before.kind === "pip" && popoutKind(this.page) === "pip") {
      try {
        const pip = await this.page.documentPictureInPicture.requestWindow(before.inner);   // first: keeps the gesture
        if (this.win !== win) { pip.close(); return false; }          // the window closed meanwhile
        this.adopt(pip, "pip");
        this.onMove(pip);
        return true;
      } catch (_) { /* refused: the same window, back to its size */ }
    }
    this.place(win, before);
    this.onMove(win);
    return true;
  }

  place(win, { left, top, width, height }) {
    try {
      win.moveTo(left, top);
      win.resizeTo(width, height);
    } catch (_) { /* the system keeps it as it is */ }
  }

  /** A small window `{ width, height }` (at `{ left, top }` when given); null when the browser blocks it. */
  openPopup(opener, { left, top, width, height }) {
    const place = Number.isFinite(left) ? `,left=${left},top=${top}` : "";
    let win = null;
    try {
      win = opener.open("", WINDOW_NAME, `popup,width=${width},height=${height}${place}`);
    } catch (_) { return null; }
    if (!win) return null;                               // blocked
    const doc = win.document;
    doc.open();
    doc.write("<!doctype html><html><head><meta charset=\"utf-8\"></head><body></body></html>");
    doc.close();
    return win;
  }

  /** The stylesheets, theme and base address in the new document, kept in step with the page. */
  prepare(source, target) {
    if (!target.querySelector("base")) target.head.append(Object.assign(target.createElement("base"), { href: source.baseURI }));
    target.title = this.title || source.title;
    source.querySelectorAll('link[rel="stylesheet"], style').forEach((sheet) => target.head.append(sheet.cloneNode(true)));
    const mirror = () => {
      for (const name of MIRRORED) {
        const value = source.documentElement.getAttribute(name);
        if (value === null) target.documentElement.removeAttribute(name);
        else target.documentElement.setAttribute(name, value);
      }
      target.body.className = `${source.body.className} companion-popout-body`.trim();
      const code = source.getElementById("hljs-theme");          // the code colours follow the theme
      const copy = target.getElementById("hljs-theme");
      if (code && copy && copy.href !== code.href) copy.href = code.href;
    };
    mirror();
    this.observer = new MutationObserver(mirror);
    this.observer.observe(source.documentElement, { attributes: true, attributeFilter: MIRRORED });
    this.observer.observe(source.body, { attributes: true, attributeFilter: ["class"] });
    const code = source.getElementById("hljs-theme");
    if (code) this.observer.observe(code, { attributes: true, attributeFilter: ["href"] });
  }
}
