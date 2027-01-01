// @ts-check
/**
 * The runtime bridge of a panel mod (RG-9, engine/assistant/interface_mods/panel.py): the AppliCE bridge itself
 * (artifact_bridge.js: the message must come from the panel's own frame, its opaque origin and the nonce of its
 * address; the interface's light / dark theme is sent to the page), answering only what a panel may do:
 *
 *   carlegid.capabilities()            {kind: "panel", name, reads, declared}
 *   carlegid.db.collections()          the collections the manifest declares ("todos")
 *   carlegid.db.list("todos")          the account's open to-do items, read only
 *                                      (GET /api/interface-mods/<name>/data/todos: the engine checks the manifest again)
 *   carlegid.db.get("todos", id)       one of them, or null
 *
 * Anything else (a write, ask, storage, files, connectors, publish, speech, kernel...) is refused with 403. Notices
 * (an error of the page, a selection) are dropped: a panel never writes into the message box.
 *
 *  new PanelBridge({frame, client, mod})   then frame.src = bridge.frameSource(url); bridge.start(); ... bridge.stop()
 */

import { t } from "../i18n/index.js";
import { ArtifactBridge } from "./artifact_bridge.js";

const READ_METHODS = ["capabilities", "db.collections", "db.list", "db.get"];

/** @param {number} status @param {string} message */
function refusal(status, message) {
  const error = /** @type {Error & {status?: number}} */ (new Error(message));
  error.status = status;
  return error;
}

export class PanelBridge extends ArtifactBridge {
  /**
   * @param {{frame: HTMLIFrameElement, client: {request: (path: string, options?: any) => Promise<any>},
   *          mod: {name: string, title?: string, reads?: string[] | null}}} options
   */
  constructor({ frame, client, mod }) {
    super({ frame, artifactId: `mod:${mod.name}`, client, origin: "null", title: mod.title || mod.name });
    this.mod = mod;
    this.reads = Array.isArray(mod.reads) ? mod.reads.filter((name) => typeof name === "string") : [];
  }

  /** @returns {Promise<any>} */
  info() {
    return Promise.resolve({ kind: "panel", name: this.mod.name, reads: [...this.reads],
      declared: this.reads.length ? ["db"] : [] });
  }

  /**
   * @param {string} method
   * @param {Record<string, any>} params
   */
  async dispatch(method, params) {
    if (!READ_METHODS.includes(method)) throw refusal(403, t("A panel only reads what its manifest declares"));
    if (method === "capabilities") return this.info();
    if (method === "db.collections") return [...this.reads];
    const collection = String(params.collection ?? "");
    if (!this.reads.includes(collection)) throw refusal(403, t("A panel only reads what its manifest declares"));
    const answer = await this.client.request(
      `/api/interface-mods/${encodeURIComponent(this.mod.name)}/data/${encodeURIComponent(collection)}`);
    if (method === "db.list") return answer;
    return (answer?.documents || []).find((/** @type {any} */ item) => item.id === String(params.id ?? "")) || null;
  }
}
