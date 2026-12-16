// @ts-check
/**
 * The interface side of an artifact's runtime (docs/ARTIFACTS.md §4): answers the postMessage calls of the page's
 * `window.carlegid` (engine/assistant/artifacts/runtime/bridge.py) by calling the engine's runtime routes
 * (engine/api/routes/files/artifact_runtime.py), where every call is checked again against the artifact's
 * declaration and the viewer's access. The page itself reaches no network.
 *
 * A message is answered only when ALL hold (acceptable()):
 *   - it comes from the viewer's own frame (event.source is that frame's window: never another frame or a popup)
 *   - from the frame's origin: exactly the artifacts origin (runtime-config artifacts_url) for a frame on it with
 *     allow-same-origin (the owner's own page, docs/ARTIFACTS.md §2), else "null" (an opaque, sandboxed page): frameOrigin
 *   - it carries the nonce this bridge put in the frame's address (frameSource): a page the frame navigated to,
 *     even another artifact, does not know it; a second load of the frame without a new frameSource stops the bridge
 *   - it names a known method of the protocol (or a notice: NOTICES), with an object of parameters
 * A notice is never answered: "error" (the page's uncaught error) goes to onNotice (the panel's error bar), at most
 * MAX_NOTICES per frameSource; "selection" (text the viewer asked about, at most MAX_SELECTION_CHARS) goes to onNotice
 * too, at most MAX_SELECTIONS per frameSource, and installArtifactRuntime turns it into SELECTION_EVENT (the composer
 * quotes it: artifact_chat_chip.js). Live artifacts (bridge_live.py): "morphed" and "pick" go, cut (artifact_live_notice.js),
 * to the viewer's onLiveNotice; command(event, data) sends the page "morph" / "pick" with the nonce (onBridge), and
 * "theme" when the user changes the interface's theme (artifact_theme.js; the frame's address carries it at first).
 * connectors.call: at its first use for a connector the owner decides (kept per artifact); the engine checks again.
 * The owner's global choice (Settings > Artifacts, RuntimeInfo.policy): "never" refuses ask / connectors at once,
 * without the question. A viewer who is NOT the owner is warned once per artifact before his first write to its
 * shared db ("what you write here is visible to the owner and to the others"; confirmShared, remembered in this
 * browser when it can be); refusing it writes nothing.
 *
 * Use (the viewer): const bridge = new ArtifactBridge({frame, artifactId, client}); frame.src = bridge.frameSource(url);
 * bridge.start(); ... bridge.stop(). Or let installArtifactRuntime() do it: the viewer dispatches the window event
 * VIEWER_EVENT with {client, artifact, frame, slot, currentFrame(), setCommentsPanel?, shareToken?, onPageError?}; the frame is
 * reopened with a nonce in its address, the previous bridge is stopped, and the comments panel goes to the viewer
 * (setCommentsPanel(renderer)) or into `slot`.
 */

import { RUNTIME } from "../config.js";
import { t } from "../i18n/index.js";
import { askConsent, ensureConsent } from "./artifact_consent.js";
import { baseFor, publishFromPage } from "./artifact_conflict.js";
import { LIVE_NOTICES, liveParams } from "./artifact_live_notice.js";
import { themedSrc, watchTheme } from "./artifact_theme.js";

export const PROTOCOL = 1;
export const NONCE_PARAMETER = "carlegid-bridge";
export const LABEL_PARAMETER = "carlegid-ask";   // the "Ask CarlEgid" button's label over a selection (bridge.py)
export const ACTIONS_PARAMETER = "carlegid-actions";   // its quick actions' labels, "|" separated (bridge.py ACTIONS)
/** The quick actions over a selection, in bridge.py ACTIONS order. */
export const SELECTION_ACTIONS = Object.freeze(["improve", "explain", "shorten", "translate", "ask"]);
const CODE_ACTIONS = ["refactor", "tests", "bugs", "fix"];   // a CodiCEBook cell's own (bridge.py CODE_ACTIONS), not the menu's
export const SHARE_HEADER = "X-CarlEgid-Share";
export const MAX_PENDING = 32;                 // calls of one page answered at once; more are refused

/** Method -> the capability it needs (null: every artifact). The same table as bridge.py METHODS. */
export const METHODS = Object.freeze({
  "capabilities": null,
  "viewer.get": "viewer",
  "storage.get": "storage", "storage.set": "storage", "storage.delete": "storage", "storage.keys": "storage",
  "db.get": "db", "db.list": "db", "db.query": "db", "db.set": "db", "db.update": "db", "db.delete": "db",
  "db.batch": "db", "db.collections": "db",
  "ask": "ask",
  "files.add": "files", "files.download": "files",
  "files.list": "chat_files", "files.read": "chat_files",
  "comments.list": "comments", "comments.create": "comments", "comments.reply": "comments",
  "comments.resolve": "comments",
  "publish": null,                              // the artifact's owner only (the engine checks it)
  "form.submit": null, "form.responses": null, "form.delete": null,   // a form's responses (the engine checks)
  "connectors.call": "connectors",              // reads only, each connector allowed by the owner
  // text to speech (artifact_speech_bridge.js); record, clone, delete, share: the owner only (engine checks)
  "speech.voices": "speech", "speech.speak": "speech", "speech.job": "speech", "speech.preview": "speech",
  "speech.record": "speech", "speech.clone": "speech", "speech.delete": "speech", "speech.share": "speech",
  "speech.download": "speech", "speech.samples": "speech", "speech.sample": "speech",
  "kernel.state": "kernel", "kernel.open": "kernel", "kernel.exec": "kernel", "kernel.interrupt": "kernel",   // artifact_kernel_bridge.js
  "kernel.close": "kernel", "kernel.ack": "kernel", "kernel.graph": "kernel", "kernel.save": "kernel", "kernel.environment": "kernel",
  "kernel.complete": "kernel", "kernel.network": "kernel", "kernel.folder": "kernel", "assist.complete": "kernel", "kernel.runs": "kernel", "kernel.redo": "kernel", "kernel.browser": "kernel", "kernel.comm": "kernel", "kernel.switch": "kernel",
});

/** Notices the page sends without waiting for an answer (bridge.py NOTICES). */
export const NOTICES = Object.freeze({ "error": null, "selection": null, "reload": null, "morphed": null, "pick": null });
export const MAX_NOTICES = 20;
export const MAX_SELECTIONS = 50;
export const MAX_SELECTION_CHARS = 2000;
export const SELECTION_EVENT = "carlegid:artifact-selection";
/** The page asked to be loaded again at its current version (an office editor after "Reload"). */
export const RELOAD_EVENT = "carlegid:artifact-reload";
const MAX_NOTICE_CHARS = 2000;

/** @typedef {{request: (path: string, options?: {method?: string, body?: any, headers?: Record<string, string>}) => Promise<any>}} RuntimeClient */
/** @typedef {{artifact_id: string, declared: string[], viewer: {user_id: string|null, display_name: string, is_owner: boolean}, ask_permission: string, policy?: Record<string, string>, consent?: string[], always?: string[]}} RuntimeInfo */
/** The db methods that write the artifact's shared data. */
export const DB_WRITES = Object.freeze(["db.set", "db.update", "db.delete", "db.batch"]);
export const SHARED_WARNED_KEY = "carlegid.artifactSharedWarned";
/** @type {Set<string>} */
const warnedShared = new Set();

/** A random token for the frame's address (base64url, 32 characters). */
export function newNonce() {
  const bytes = new Uint8Array(24);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/**
 * The frame's address with the nonce in its fragment (never sent to a server); an earlier fragment is kept after it.
 * label: the selection button's label, in the interface's language (the page cannot know it); actions: the labels
 * of its quick actions (SELECTION_ACTIONS order).
 * @param {string} src
 * @param {string} nonce
 * @param {string} [label]
 * @param {string[]} [actions]
 */
export function withNonce(src, nonce, label = "", actions = []) {
  const [address, fragment = ""] = String(src).split("#", 2);
  const ours = (/** @type {string} */ part) => [NONCE_PARAMETER, LABEL_PARAMETER, ACTIONS_PARAMETER].some((name) => part.startsWith(`${name}=`));
  const kept = fragment.split("&").filter((part) => part && !ours(part));
  const named = label ? [`${LABEL_PARAMETER}=${encodeURIComponent(label.slice(0, 60))}`] : [];
  const acts = actions.length === SELECTION_ACTIONS.length
    ? [`${ACTIONS_PARAMETER}=${encodeURIComponent(actions.map((item) => String(item).replace(/\|/g, " ").slice(0, 40)).join("|"))}`] : [];
  return `${address}#${[`${NONCE_PARAMETER}=${nonce}`, ...named, ...acts, ...kept].join("&")}`;
}

/** The quick actions' labels, in the interface's language. */
export function actionLabels() {
  return [t("Improve"), t("Explain"), t("Shorten"), t("Translate"), t("Ask…")];
}

/**
 * Same length and characters, compared without stopping at the first difference.
 * @param {string} a
 * @param {string} b
 */
function sameToken(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || !b || a.length !== b.length) return false;
  let difference = 0;
  for (let index = 0; index < a.length; index += 1) difference |= a.charCodeAt(index) ^ b.charCodeAt(index);
  return difference === 0;
}

/**
 * Whether a message may be answered (see the module doc).
 * @param {MessageEvent} event
 * @param {Window|null} frameWindow the viewer's frame's window
 * @param {string} origin the frame's origin ("null" for the sandboxed page)
 * @param {string} nonce
 */
export function acceptable(event, frameWindow, origin, nonce) {
  if (!frameWindow || event.source !== frameWindow || event.origin !== origin) return false;
  const data = event.data;
  if (!data || typeof data !== "object" || data.carlegid !== PROTOCOL || !sameToken(data.nonce, nonce)) return false;
  if (!Number.isInteger(data.id) || data.id <= 0) return false;
  const known = (/** @type {object} */ table) => Object.prototype.hasOwnProperty.call(table, data.method);
  if (typeof data.method !== "string" || !(known(METHODS) || known(NOTICES))) return false;
  return data.params === undefined || (typeof data.params === "object" && data.params !== null && !Array.isArray(data.params));
}

/**
 * An error carried back to the page.
 * @param {number} status
 * @param {string} message
 */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

/** @param {any} value */
function text(value) {
  return value === undefined || value === null ? "" : String(value);
}

/**
 * The page's content as a Blob (a text, a Blob, an ArrayBuffer or a typed array).
 * @param {any} content
 * @param {string} type
 */
export function contentBlob(content, type) {
  if (content instanceof Blob) return content;
  if (content instanceof ArrayBuffer || ArrayBuffer.isView(content)) return new Blob([/** @type {BlobPart} */ (content)], { type });
  if (typeof content === "string") return new Blob([content], { type: type || "text/plain" });
  throw refusal(400, t("Nothing to download"));
}

export class ArtifactBridge {
  /**
   * @param {{frame: HTMLIFrameElement, artifactId: string, client: RuntimeClient, shareToken?: string,
   *          origin?: string, title?: string, confirmAsk?: (title: string) => Promise<boolean>,
   *          save?: (blob: Blob, name: string) => void,
   *          confirmConnector?: (title: string, label: string) => Promise<boolean>,
   *          confirmShared?: (title: string) => Promise<boolean>,
   *          confirmConsent?: (title: string, capability: string) => Promise<string>,
   *          onNotice?: (method: string, params: any) => void}} options
   */
  constructor({ frame, artifactId, client, shareToken = "", origin = "null", title = "", confirmAsk, confirmConnector, confirmShared,
    confirmConsent, save, onNotice }) {
    this.frame = frame;
    this.artifactId = artifactId;
    this.client = client;
    this.shareToken = shareToken;
    this.origin = origin;
    this.title = title;
    this.confirmAsk = confirmAsk || askOwner;
    this.confirmConnector = confirmConnector || askOwnerConnector;
    this.confirmShared = confirmShared || warnShared;
    this.confirmConsent = confirmConsent || askConsent;     // "Allow / Always allow" (artifact_consent.js)
    /** @type {Set<string>} */
    this.consented = new Set();
    this.selections = 0;
    /** @type {Promise<any>|null} */
    this.grantsPromise = null;
    this.save = save || saveBlob;
    this.onNotice = onNotice || null;
    /** @type {number|null} the version the page was loaded with (artifact_conflict.js) */
    this.baseVersion = null;
    this.notices = 0;
    this.nonce = "";
    this.loads = 0;
    this.pending = 0;
    /** @type {(() => void)|null} */
    this.stopTheme = null;
    /** @type {Promise<RuntimeInfo>|null} */
    this.infoPromise = null;
    this.onMessage = (/** @type {MessageEvent} */ event) => { this.handle(event); };
    this.onLoad = () => {
      this.loads += 1;
      if (this.loads > 1) this.nonce = "";          // the frame navigated: its new page gets no answer
    };
  }

  /** The address to open the page with: a new nonce each time. @param {string} src */
  frameSource(src) {
    this.nonce = newNonce();
    this.loads = 0;
    this.notices = 0;
    this.selections = 0;
    this.infoPromise = null;
    this.grantsPromise = null;
    return themedSrc(withNonce(src, this.nonce, t("Ask CarlEgid"), actionLabels()));      // with the theme now
  }

  start() {
    window.addEventListener("message", this.onMessage);
    this.frame.addEventListener("load", this.onLoad);
    this.stopTheme = watchTheme((theme) => this.command("theme", { theme }));     // the user changed the theme
  }

  /** A live command to the page (bridge_live.py: morph, pick), with the nonce; false when the page cannot get it. @param {string} event @param {object} data */
  command(event, data = {}) {
    const page = this.frame.contentWindow;
    if (!page || !this.nonce) return false;
    page.postMessage({ ...data, carlegid: PROTOCOL, nonce: this.nonce, event }, this.origin === "null" ? "*" : this.origin);
    return true;
  }

  stop() {
    window.removeEventListener("message", this.onMessage);
    this.frame.removeEventListener("load", this.onLoad);
    this.stopTheme?.();
    this.nonce = "";
  }

  /** @param {MessageEvent} event */
  async handle(event) {
    if (!acceptable(event, this.frame.contentWindow, this.origin, this.nonce)) return;
    const source = /** @type {Window} */ (event.source);
    const { id, method } = event.data;
    if (Object.prototype.hasOwnProperty.call(NOTICES, method)) { this.notice(method, event.data.params || {}); return; }
    const target = this.origin === "null" ? "*" : this.origin;   // an opaque origin can only be addressed as "*"
    if (this.pending >= MAX_PENDING) {
      source.postMessage({ carlegid: PROTOCOL, id, ok: false, error: { status: 429, message: t("Too many calls at once") } }, target);
      return;
    }
    this.pending += 1;
    try {
      const result = await this.dispatch(method, event.data.params || {});
      source.postMessage({ carlegid: PROTOCOL, id, ok: true, result: result === undefined ? null : result }, target);
    } catch (error) {
      const failure = /** @type {Error & {status?: number}} */ (error);
      source.postMessage({ carlegid: PROTOCOL, id, ok: false,
                           error: { status: failure.status || 500, message: String(failure.message || failure) } }, target);
    } finally {
      this.pending -= 1;
    }
  }

  /**
   * A notice of the page: its text only (never markup), cut, at most MAX_NOTICES per load.
   * @param {string} method
   * @param {Record<string, any>} params
   */
  notice(method, params) {
    if (method === "selection") { this.selection(params); return; }
    if (method === "reload") { this.onNotice?.("reload", {}); return; }
    if (LIVE_NOTICES.includes(method)) { this.onNotice?.(method, liveParams(method, params)); return; }   // bridge_live.py
    if (!this.onNotice || this.notices >= MAX_NOTICES) return;
    this.notices += 1;
    this.onNotice(method, { message: text(params.message).slice(0, MAX_NOTICE_CHARS) || t("Error"),
                            where: text(params.where).slice(0, 300) });
  }

  /**
   * A selection notice: its text cut (never markup), the anchor's selector and offset only, at most MAX_SELECTIONS.
   * @param {Record<string, any>} params
   */
  selection(params) {
    const quoted = text(params.text).trim().slice(0, MAX_SELECTION_CHARS);
    if (!this.onNotice || !quoted || this.selections >= MAX_SELECTIONS) return;
    this.selections += 1;
    const given = params.anchor && typeof params.anchor === "object" ? params.anchor : {};
    const anchor = {};
    if (typeof given.selector === "string" && given.selector) anchor.selector = given.selector.slice(0, 300);
    if (Number.isFinite(given.offset) && given.offset >= 0) anchor.offset = Math.floor(given.offset);
    const action = [...SELECTION_ACTIONS, ...CODE_ACTIONS].includes(params.action) ? params.action : "ask";
    this.onNotice("selection", { text: quoted, anchor, action });
  }

  /**
   * One engine call with the share token of the link the artifact was opened with.
   * @param {string} path
   * @param {{method?: string, body?: any}} [options]
   */
  call(path, options = {}) {
    const headers = this.shareToken ? { [SHARE_HEADER]: this.shareToken } : {};
    return this.client.request(path, { ...options, headers });
  }

  /** @returns {Promise<RuntimeInfo>} */
  info() {
    if (!this.infoPromise) {
      const a = encodeURIComponent(this.artifactId);
      this.infoPromise = this.call(`/api/artifacts/${a}/runtime/capabilities`);
      this.infoPromise.catch(() => { this.infoPromise = null; });
    }
    return this.infoPromise;
  }

  /**
   * The answer to one method (a capability the artifact did not declare is refused here too; the engine decides).
   * @param {string} method
   * @param {Record<string, any>} params
   */
  async dispatch(method, params) {
    const needed = METHODS[method];
    if (method === "capabilities") return this.info();
    const info = await this.info();
    if (needed && !info.declared.includes(needed)) {
      throw refusal(403, t("This AppliCE did not declare the capability {capability}", { capability: needed }));
    }
    await ensureConsent(this, info, needed);
    if (DB_WRITES.includes(method) && !info.viewer.is_owner) await this.sharedWrite();
    const a = encodeURIComponent(this.artifactId);
    const c = encodeURIComponent(text(params.collection));
    const d = encodeURIComponent(text(params.id));
    const ifVersion = Number.isInteger(params.if_version) ? params.if_version : null;
    switch (method) {
      case "viewer.get": return this.call(`/api/artifacts/${a}/runtime/viewer`);
      case "storage.keys": return (await this.call(`/api/artifacts/${a}/runtime/storage`)).keys;
      case "storage.get": {
        const item = await this.call(`/api/artifacts/${a}/runtime/storage/item?key=${encodeURIComponent(text(params.key))}`);
        return item.found ? item.value : null;
      }
      case "storage.set":
        await this.call(`/api/artifacts/${a}/runtime/storage/item`, { method: "PUT", body: { key: text(params.key), value: params.value ?? null } });
        return true;
      case "storage.delete":
        return (await this.call(`/api/artifacts/${a}/runtime/storage/item?key=${encodeURIComponent(text(params.key))}`, { method: "DELETE" })).deleted;
      case "db.collections": return this.call(`/api/artifacts/${a}/runtime/db`);
      case "db.get": {
        const found = await this.call(`/api/artifacts/${a}/runtime/db/${c}/${d}`);
        return found.found ? found.document : null;
      }
      case "db.list": {
        const query = new URLSearchParams();
        if (params.after) query.set("after", text(params.after));
        if (params.limit) query.set("limit", text(params.limit));
        return this.call(`/api/artifacts/${a}/runtime/db/${c}?${query}`);
      }
      case "db.query":
        return this.call(`/api/artifacts/${a}/runtime/db/${c}/query`, { method: "POST", body: {
          filters: params.filters || [], order_by: params.order_by || null, descending: !!params.descending,
          limit: params.limit || null, offset: params.offset || 0 } });
      case "db.set":
        return this.call(`/api/artifacts/${a}/runtime/db/${c}/${d}`, { method: "PUT", body: { data: params.data, if_version: ifVersion } });
      case "db.update":
        return this.call(`/api/artifacts/${a}/runtime/db/${c}/${d}`, { method: "PATCH", body: { data: params.data, if_version: ifVersion } });
      case "db.delete": {
        const condition = ifVersion === null ? "" : `?if_version=${ifVersion}`;
        return (await this.call(`/api/artifacts/${a}/runtime/db/${c}/${d}${condition}`, { method: "DELETE" })).deleted;
      }
      case "db.batch":
        return (await this.call(`/api/artifacts/${a}/runtime/db/batch`, { method: "POST", body: { operations: params.operations || [] } })).results;
      case "ask": return this.ask(info, text(params.question));
      case "publish": return publishFromPage(this, params);     // base_version, merge, conflict (artifact_conflict.js)
      case "connectors.call": return this.connector(info, text(params.connector), text(params.operation), params.args);
      case "files.add": return this.addFile(params.file);
      case "form.submit": return this.submitForm(params.answers, params.files);
      case "form.responses": {
        const query = new URLSearchParams();
        if (params.after) query.set("after", text(params.after));
        if (params.limit) query.set("limit", text(params.limit));
        return this.call(`/api/artifacts/${a}/runtime/form/responses?${query}`);
      }
      case "form.delete":
        return (await this.call(`/api/artifacts/${a}/runtime/form/responses/${d}`, { method: "DELETE" })).deleted;
      case "speech.voices": case "speech.speak": case "speech.job": case "speech.preview": case "speech.record":
      case "speech.clone": case "speech.delete": case "speech.share": case "speech.download": case "speech.samples":
      case "speech.sample": {
        const { speechCall } = await import("./artifact_speech_bridge.js");
        return speechCall(this, method, params);
      }
      case "files.download": return this.download(params);
      case "files.list": return (await this.call(`/api/artifacts/${a}/runtime/chat-files`)).files;
      case "files.read":
        return this.call(`/api/artifacts/${a}/runtime/chat-files/read?name=${encodeURIComponent(text(params.name))}`);
      case "comments.list":
        return this.call(`/api/artifacts/${a}/runtime/comments?include_resolved=${params.include_resolved === false ? "false" : "true"}`);
      case "comments.create":
        return this.call(`/api/artifacts/${a}/runtime/comments`, { method: "POST", body: {
          body: text(params.body), anchor: params.anchor || null, to_assistant: !!params.to_assistant } });
      case "comments.reply":
        return this.call(`/api/artifacts/${a}/runtime/comments/${encodeURIComponent(text(params.thread_id))}/replies`, {
          method: "POST", body: { body: text(params.body), to_assistant: !!params.to_assistant } });
      case "comments.resolve":
        return this.call(`/api/artifacts/${a}/runtime/comments/${encodeURIComponent(text(params.thread_id))}/resolve`, {
          method: "POST", body: { resolved: params.resolved !== false } });
      default:
        if (/^(kernel|assist)\./.test(method)) return (await import("./artifact_kernel_bridge.js")).kernelCall(this, info, method, params);
        throw refusal(400, t("Unknown call"));
    }
  }

  /**
   * ask: at the first use the owner decides (kept for the artifact); then one model call.
   * @param {RuntimeInfo} info
   * @param {string} question
   */
  async ask(info, question) {
    const a = encodeURIComponent(this.artifactId);
    if (info.policy?.ask === "never") throw refusal(403, t("AppliCE asking CarlEgid are turned off in Settings > AppliCE"));
    if (info.ask_permission === "unset" && info.viewer.is_owner) {
      const allowed = await this.confirmAsk(this.title);
      const decided = await this.call(`/api/artifacts/${a}/runtime/permissions/ask`, { method: "PUT", body: { allowed } });
      this.infoPromise = Promise.resolve({ ...info, ask_permission: decided.state });
    }
    return (await this.call(`/api/artifacts/${a}/runtime/ask`, { method: "POST", body: { question } })).answer;
  }

  /**
   * connectors.call: at the first use of a connector its owner decides (kept for the artifact); then the engine's
   * read, its answer given to the page as data ({data, untrusted, truncated}).
   * @param {RuntimeInfo} info
   * @param {string} name
   * @param {string} operation
   * @param {any} args
   */
  async connector(info, name, operation, args) {
    const a = encodeURIComponent(this.artifactId);
    const wanted = name.trim().toLowerCase();
    if (info.policy?.connectors === "never") throw refusal(403, t("AppliCE reading connectors are turned off in Settings > AppliCE"));
    if (info.viewer.is_owner) {
      if (!this.grantsPromise) {
        this.grantsPromise = this.call(`/api/artifacts/${a}/runtime/connectors`);
        this.grantsPromise.catch(() => { this.grantsPromise = null; });
      }
      const grant = ((await this.grantsPromise)?.connectors || []).find((/** @type {any} */ row) => row.name === wanted);
      if (grant && grant.allowed === "unset") {
        const allowed = await this.confirmConnector(this.title, grant.label || wanted);
        await this.call(`/api/artifacts/${a}/runtime/permissions/connectors/${encodeURIComponent(wanted)}`, { method: "PUT", body: { allowed } });
        this.grantsPromise = null;
      }
    }
    const body = { connector: wanted, operation, args: args && typeof args === "object" && !Array.isArray(args) ? args : {} };
    return this.call(`/api/artifacts/${a}/runtime/connectors/call`, { method: "POST", body });
  }

  /** A viewer who is not the owner, before his first write to the shared db: warned once per artifact. */
  async sharedWrite() {
    const key = this.artifactId;
    if (warnedShared.has(key) || storedWarned().includes(key)) return;
    if (!(await this.confirmShared(this.title))) throw refusal(403, t("Not written: what you write here would be shared"));
    warnedShared.add(key);
    try { localStorage.setItem(SHARED_WARNED_KEY, JSON.stringify([key, ...storedWarned()].slice(0, 500))); }
    catch (_) { /* a private window: asked again next time */ }
  }

  /** files.add: the viewer's file (a File or Blob the page got from its file picker). @param {any} file */
  async addFile(file) {
    if (!(file instanceof Blob)) throw refusal(400, t("Choose a file to add"));
    const form = new FormData();
    form.append("file", file, file instanceof File && file.name ? file.name : "file");
    return this.call(`/api/artifacts/${encodeURIComponent(this.artifactId)}/runtime/files`, { method: "POST", body: form });
  }

  /**
   * form.submit: the respondent's answers (JSON) and files ({field id: File}) in one multipart request.
   * @param {any} answers
   * @param {any} files
   */
  async submitForm(answers, files) {
    const form = new FormData();
    form.append("answers", JSON.stringify(answers && typeof answers === "object" && !Array.isArray(answers) ? answers : {}));
    for (const [name, file] of Object.entries(files && typeof files === "object" ? files : {})) {
      if (file instanceof Blob) form.append(`file.${name}`, file, file instanceof File && file.name ? file.name : "file");
    }
    return this.call(`/api/artifacts/${encodeURIComponent(this.artifactId)}/runtime/form/responses`, { method: "POST", body: form });
  }

  /** files.download: checked by the engine (name, size, type), then saved by the interface. @param {Record<string, any>} params */
  async download(params) {
    const blob = contentBlob(params.content, text(params.type));
    const checked = await this.call(`/api/artifacts/${encodeURIComponent(this.artifactId)}/runtime/files/download`, {
      method: "POST", body: { name: text(params.name), type: blob.type || text(params.type), size: blob.size } });
    this.save(new Blob([blob], { type: checked.type }), checked.name);
    return { name: checked.name, size: checked.size };
  }
}

/** The owner's decision on ask, at its first use (the dialog is loaded only then). @param {string} title */
async function askOwner(title) {
  const { confirmDialog } = await import("./dialog.js");
  return confirmDialog(t("Let this AppliCE ask CarlEgid?"),
    t("The page \"{title}\" wants to ask CarlEgid questions. Each question is one model call without tools, and its text comes from the page. You can change this later.", { title: title || t("AppliCE") }),
    t("Allow"));
}

/** The owner's decision on a connector, at its first use. @param {string} title @param {string} label */
async function askOwnerConnector(title, label) {
  const { confirmDialog } = await import("./dialog.js");
  return confirmDialog(t("Let this AppliCE read {connector}?"),
    t("The page \"{title}\" wants to read data through the connector {connector} with your account. It can only read, never change anything. You can change this later.", { title: title || t("AppliCE"), connector: label }),
    t("Allow"));
}

/** The artifacts whose shared-storage warning this browser already showed. @returns {string[]} */
function storedWarned() {
  try {
    const value = JSON.parse(localStorage.getItem(SHARED_WARNED_KEY) || "[]");
    return Array.isArray(value) ? value.map(String) : [];
  } catch (_) { return []; }
}

/** The warning before a non-owner's first write to an artifact's shared data. @param {string} title */
async function warnShared(title) {
  const { confirmDialog } = await import("./dialog.js");
  return confirmDialog(t("Write to a shared AppliCE?"),
    t("What you write here is visible to the owner and to the others who open \"{title}\".", { title: title || t("AppliCE") }),
    t("Continue"));
}

/** Saves a file through a temporary link. @param {Blob} blob @param {string} name */
function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.rel = "noopener";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const VIEWER_EVENT = "carlegid:artifact-viewer";

/**
 * The origin the frame's messages must carry: the artifacts origin when the frame is on it AND may keep it
 * (allow-same-origin), otherwise "null". A frame with allow-same-origin anywhere else (never made by the interface)
 * gets "null" too, so its real origin is refused.
 * @param {HTMLIFrameElement} frame
 * @param {string} artifactsUrl runtime-config artifacts_url ("" = off)
 */
export function frameOrigin(frame, artifactsUrl) {
  try {
    const expected = artifactsUrl ? new URL(artifactsUrl).origin : "";
    if (!expected || !frame?.sandbox?.contains?.("allow-same-origin")) return "null";
    return new URL(frame.src, location.href).origin === expected ? expected : "null";
  } catch (_) { return "null"; }
}

/**
 * Bridges every artifact the viewer opens (see the module doc); returns a function that stops listening.
 * @param {EventTarget} [target]
 */
export function installArtifactRuntime(target = window) {
  /** @type {ArtifactBridge|null} */
  let current = null;
  const onViewer = (/** @type {Event} */ event) => {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    const frame = /** @type {HTMLIFrameElement|null} */ (
      typeof detail.currentFrame === "function" ? detail.currentFrame() : detail.frame);
    const artifact = detail.artifact || {};
    if (current) current.stop();
    current = null;
    if (!frame || !artifact.id || !detail.client) return;
    const shareToken = text(detail.shareToken || "");
    const onPageError = typeof detail.onPageError === "function" ? detail.onPageError : null;
    const origin = frameOrigin(frame, text(detail.client.artifactsUrl ?? RUNTIME.artifacts_url));
    current = new ArtifactBridge({ frame, artifactId: String(artifact.id), client: detail.client, shareToken, origin,
                                   title: text(artifact.title),
                                   onNotice: (method, params) => {
                                     if (method === "error") onPageError?.(params);
                                     else if (method === "selection") target.dispatchEvent(new CustomEvent(SELECTION_EVENT, { detail: { artifact, ...params } }));
                                     else if (method === "reload") target.dispatchEvent(new CustomEvent(RELOAD_EVENT, { detail: { artifact } }));
                                     else if (typeof detail.onLiveNotice === "function") detail.onLiveNotice(method, params);
                                   } });
    current.baseVersion = baseFor(artifact);          // the version the page's own Save is based on
    current.start();
    const bridge = current;
    if (typeof detail.onBridge === "function") detail.onBridge((/** @type {string} */ event, /** @type {object} */ data) => bridge.command(event, data));
    if (frame.src) frame.src = current.frameSource(frame.src);
    const renderer = async (/** @type {HTMLElement} */ slot) => {
      const { mountCommentsPanel } = await import("./artifact_comments_panel.js");
      return mountCommentsPanel(slot, { client: detail.client, artifactId: String(artifact.id), shareToken });
    };
    if (typeof detail.setCommentsPanel === "function") detail.setCommentsPanel(renderer);
    else if (detail.slot) renderer(detail.slot);
  };
  target.addEventListener(VIEWER_EVENT, onViewer);
  return () => {
    target.removeEventListener(VIEWER_EVENT, onViewer);
    if (current) current.stop();
  };
}

if (typeof window !== "undefined" && typeof window.addEventListener === "function" && !window["carlegidArtifactRuntime"]) {
  window["carlegidArtifactRuntime"] = installArtifactRuntime(window);
}
