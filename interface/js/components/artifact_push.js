// @ts-check
/**
 * Live versions in the open viewer (docs/ARTIFACTS.md §7 "Live versions"): a viewer learns of a new version the moment
 * it is saved, from the assistant, the user's own edit in another tab or a member of a shared artifact, and the page
 * changes in place instead of reloading.
 *
 *   followVersions(client, id, {onVersion, onGone, signal})   reads GET /api/artifacts/{id}/live (Server-Sent Events:
 *                       hello, version, gone) and opens it again after a cut (RETRY_MS, longer each time); it stops on
 *                       404 (interface.artifact_live_push off, the artifact gone or no longer shared) and on "gone"
 *   createLive({client, id, stage, state, chat, latest, reloadFrame, render, frame})
 *                       the viewer's part (artifact_viewer.js hook lines):
 *     detail            {onBridge, onLiveNotice} for the runtime bridge (artifact_bridge.js) of every new frame
 *     apply(now, before)   true when the new version was handled here: the page morphed in place (MORPH_KINDS: the
 *                       engine says whether it may, live_pages.py; the page answers "morphed"), or a "New version"
 *                       chip shown because the user is typing in the page (its Update button morphs or reloads;
 *                       until then state.held is the version the page still shows, which the header names, and
 *                       the chip alone speaks of the newer one);
 *                       false: the viewer reloads the frame as before (react, a page with scripts, other files
 *                       changed, a failed or late morph, an older version or the Code view shown)
 *     current(version)  the frame already shows it (the stream and the chat both announce a version: one is enough)
 *     togglePick()      the "Select an element" mode (artifact_pick.js)
 *     destroy()
 *
 * Display only, so on by default (interface.artifact_live_push: false turns both the stream and the morph off).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import "../utils/sse_stream.js";
import { canEdit, kindOf } from "./artifacts_api.js";
import { PICK_KINDS, createPicker } from "./artifact_pick.js";

export const MORPH_KINDS = new Set(["page", "document", "svg"]);   // = bridge_live.py MORPH_KINDS
export const MORPH_WAIT_MS = 2500;
export const RETRY_MS = [1000, 2000, 5000, 10000, 30000];

/** The live push setting (Settings > config: interface.artifact_live_push). */
export function pushOn() {
  return appState.get("config")?.artifact_live_push !== false;
}

/**
 * @param {any} client
 * @param {string} id
 * @param {{onVersion: (version: number, event: string) => void, onGone?: (data: any) => void, signal: AbortSignal,
 *          wait?: (ms: number) => Promise<void>, fetchImpl?: typeof fetch}} options
 */
export async function followVersions(client, id, { onVersion, onGone, signal, wait, fetchImpl }) {
  // a waiting retry never keeps a process alive by itself (node runs the interface's tests: unref)
  const pause = wait || ((/** @type {number} */ ms) => new Promise((resolve) => { /** @type {any} */ (setTimeout(resolve, ms))?.unref?.(); }));
  const get = fetchImpl || ((/** @type {any} */ url, /** @type {any} */ init) => fetch(url, init));
  let failures = 0;
  while (!signal.aborted) {
    let gone = false;
    try {
      const response = await get(client.url(`/api/artifacts/${encodeURIComponent(id)}/live`),
        { headers: client.authHeaders(), signal, cache: "no-store" });
      if ([401, 403, 404].includes(response.status)) return;
      if (!response.ok || !response.body) throw new Error(String(response.status));
      await globalThis.CarlEgidSse.readStream(response.body, (/** @type {any} */ message) => {
        failures = 0;
        const data = message.data ? JSON.parse(message.data) : {};
        if (message.event === "gone") { gone = true; onGone?.(data); }
        else if (message.event === "version" || message.event === "hello") onVersion(Number(data.version) || 0, message.event);
      });
    } catch (_) {
      if (signal.aborted) return;
    }
    if (gone || signal.aborted) return;
    await pause(RETRY_MS[Math.min(failures++, RETRY_MS.length - 1)]);
  }
}

/**
 * @param {{client: any, id: string, stage: HTMLElement, state: any, chat: () => any, latest: (version: number) => any,
 *          reloadFrame: () => void, render: () => void, frame: () => HTMLIFrameElement, say?: (text: string) => void,
 *          onUpdated?: (now: number, before: number) => void}} options
 *   say: the panel's polite live region; onUpdated: the chip's Update moved the page from `before` to `now`
 */
export function createLive({ client, id, stage, state, chat, latest, reloadFrame, render, frame, say, onUpdated }) {
  const controller = new AbortController();
  /** @type {((event: string, data: object) => boolean)|null} */
  let command = null;
  let frameVersion = 0;                                    // the version the frame shows (0: not known yet)
  let chipVersion = 0;
  let morphed = 0;                                         // the version the page morphed to (0: none)
  /** @type {HTMLElement|null} */
  let chip = null;
  /** @type {{version: number, resolve: (answer: any) => void}|null} */
  let waiting = null;
  let connected = false;
  /** @type {{now: number, done: Promise<boolean>}|null} */
  let inflight = null;                                     // the stream and the chat both announce a version

  const picker = createPicker({ stage, ask: (text, target) => chat()?.ask?.(text, target) ?? false,
    onChange: (on) => { state.picking = on; render(); }, focusPage: () => frame()?.focus?.() });
  const pickable = () => Boolean(command && chat() && canEdit(state.artifact) && PICK_KINDS.has(kindOf(state.artifact)));

  const removeChip = () => { chip?.remove(); chip = null; };
  // the newer version no longer waits: the page shows it, or a new frame shows what the header names
  const hideChip = () => { removeChip(); chipVersion = 0; state.held = 0; };
  const showChip = (/** @type {number} */ now, /** @type {number} */ before) => {
    const again = chipVersion === now;
    removeChip();
    chipVersion = now;
    state.held = frameVersion;                             // the header keeps naming the version the page shows
    const update = el("button.button.small.primary", { type: "button", onclick: async () => {
      const focused = Boolean(chip?.contains?.(document.activeElement));
      removeChip();
      const shown = frameVersion;
      if (await morph(now, before, true)) { render(); onUpdated?.(now, shown); } else reloadFrame();
      if (focused) frame()?.focus?.();                     // back to the page the user was typing in
    } }, [icon(LUCIDE.refreshCw), el("span", { text: t("Update") })]);
    // its news is said once through the panel's live region (say): a region inserted with its text is not read
    chip = el("div.artifact-live-chip", { role: "group", "aria-label": t("New version {version}", { version: now }) }, [
      el("span.artifact-live-dot", { "aria-hidden": "true" }),
      el("span", { text: t("New version {version}", { version: now }) }),
      el("span.muted.artifact-live-chip-note", { text: t("kept until you update, so what you are typing stays") }),
      update,
      // Dismiss hides the chip only: the page still shows the older version, the header still says so and its
      // "Next version" arrow (or a later version's chip) brings the new one
      el("button.artifact-tool.compact", { type: "button", title: t("Dismiss"), "aria-label": t("Dismiss"), onclick: removeChip }, [icon(LUCIDE.x)]),
    ]);
    stage.append(chip);
    render();
    if (!again) say?.(t("New version {version}", { version: now }));
  };

  /** The page morphs to `now`: true when it did. */
  const morph = async (/** @type {number} */ now, /** @type {number} */ before, force = false) => {
    if (!command || !MORPH_KINDS.has(kindOf(state.artifact))) return false;
    let page;
    try {
      page = await client.request(`/api/artifacts/${encodeURIComponent(id)}/versions/${now}/page?against=${before}`);
    } catch (_) { return false; }
    if (!page?.morph || typeof page.html !== "string" || !command) return false;
    const answer = await new Promise((resolve) => {
      waiting?.resolve(null);
      const timer = setTimeout(() => { if (waiting?.version === now) { waiting = null; resolve(null); } }, MORPH_WAIT_MS);
      waiting = { version: now, resolve: (value) => { clearTimeout(timer); resolve(value); } };
      if (!command?.("morph", { html: page.html, scope: page.scope || "", version: now, force })) { waiting = null; clearTimeout(timer); resolve(null); }
    });
    if (answer?.ok) { frameVersion = morphed = now; hideChip(); return true; }
    if (answer?.reason === "editing" && !force) { showChip(now, before); return true; }
    return false;
  };

  // a browser page only (the fake documents of the interface's node tests have no visibilityState)
  const page = typeof document !== "undefined" && typeof document.visibilityState === "string";
  if (pushOn() && page && typeof client?.url === "function" && typeof client?.authHeaders === "function") {
    followVersions(client, id, { signal: controller.signal, onVersion: (version) => {
      connected = true;
      if (version > Number(state.artifact?.current_version || 0)) latest(version);
    } }).catch(() => {});
  }

  return {
    detail: {
      onBridge: (/** @type {(event: string, data: object) => boolean} */ next) => {
        command = next;
        frameVersion = state.shown || Number(state.artifact?.current_version || 0);
        morphed = 0;
        hideChip();
        picker.bridge(next);
        const can = pickable();
        if (Boolean(state.canPick) !== can) { state.canPick = can; render(); }
      },
      onLiveNotice: (/** @type {string} */ method, /** @type {any} */ params) => {
        if (method === "pick") picker.notice(params);
        else if (method === "morphed" && waiting && params?.version === waiting.version) {
          const done = waiting;
          waiting = null;
          done.resolve(params);
        }
      },
    },
    async apply(/** @type {number} */ now, /** @type {number} */ before) {
      if (!pushOn() || state.shown || state.mode === "code" || !command) return false;
      if (inflight?.now === now) return inflight.done;
      if (frameVersion !== before && chipVersion !== before) return false;
      const base = frameVersion;
      if (chip) { showChip(now, base); return true; }      // still typing: the chip names the newest version
      const done = morph(now, base);
      inflight = { now, done };
      return done.finally(() => { if (inflight?.now === now) inflight = null; });
    },
    current: (/** @type {number} */ version) => !state.shown && (morphed === version
      || (connected && (frameVersion === version || chipVersion === version))),
    togglePick: () => picker.toggle(),
    destroy() {
      controller.abort();
      picker.destroy();
      hideChip();
      waiting?.resolve(null);
      waiting = null;
    },
  };
}
