/**
 * Viewer of an artifact (docs/ARTIFACTS.md §2, §7), in the panel beside the chat (artifact_panel.js; a dialog on a
 * page without the panel):
 *
 *   header    title and kind, "‹ v2 of 3 ›", Preview | Code, Copy, Download, Share, "…", Full screen, Close
 *             (artifact_header.js)
 *   frame     <iframe> on the artifact's frame_url (a version: under the same key, v/<n>/). On the artifacts origin
 *             (docs/ARTIFACTS.md §2) its sandbox has allow-same-origin, which names THAT origin, never the interface's
 *             (artifacts_api.js frameSandbox); otherwise sandbox="allow-scripts", an opaque origin. Either way the page
 *             cannot reach the interface, its storage or the session token. The Code view (artifact_code_view.js) shows the version's source beside it; the frame
 *             stays loaded underneath, so the page keeps its state
 *   banner    viewing an older version: Back to the current one, Restore it (a new version)
 *   error bar the page threw (the runtime bridge's "error" notice): "Try fixing" puts the error in the composer
 *   side      the version history with compare (artifact_versions.js); the comments slot (ART-C)
 *
 * Live: when the assistant publishes a new version of the artifact shown (chat_events.js -> artifact_card.js), showLatest
 * moves the viewer to it with a short "Updated to v3" notice; a selection the page asks about (SELECTION_EVENT) leaves
 * full screen so the chat, where the quote went, is in view.
 * Live versions, the page changed in place and "Select an element" are artifact_push.js (createLive: its hook lines
 * here; while its "New version" chip waits, state.held is the version the page shows and the header names it);
 * "Compare visually" in the Changes bar is artifact_visual_diff.js. The frame is light or dark as the interface
 * (artifact_theme.js); the viewer beside a chat is kept for a reload of the page (artifact_restore.js, reopenArtifact).
 *
 * Every viewer that opens (and every frame it replaces) sends "carlegid:artifact-viewer" {client, artifact, frame,
 * slot, currentFrame(), setCommentsPanel, onPageError} for the page bridge (artifact_bridge.js).
 */

import { t } from "../i18n/index.js";
import { TEXTS, kindText, nounOf } from "./artifact_noun.js";
import { appState } from "../state/app_state.js";
import { copyToClipboard, downloadBlob, el, formatBytes, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { announceChange, artifactsApi, canEdit, exportBlob, frameSandbox, frameUrl, isMine, markDownloads, pagePath } from "./artifacts_api.js";
import { artifactMenu, moreItems, renderHeader } from "./artifact_header.js";
import { renderVersionsSide, versionStep } from "./artifact_versions.js";
import { renderCode } from "./artifact_code_view.js";
import { askToFix, customize } from "./artifact_chat_actions.js";
import { isPhone, openArtifactHost } from "./artifact_panel.js";
import { changeCount, changeText, lineDiff, renderChanges, showChangeNote } from "./artifact_changes.js";
import { collabMenuItems } from "./artifact_collab_menu.js";
import { installMenuItem } from "./artifact_install.js";
import { mountChatPane } from "./artifact_chat_pane.js";
import { mountAutoFix } from "./artifact_autofix.js";
import { createLive } from "./artifact_push.js";
import { visualTool } from "./artifact_visual_diff.js";
import { announce, refreshHeader, watchPanes } from "./artifact_access.js";
import { mountRunner } from "./artifact_run.js";
import { themedSrc } from "./artifact_theme.js";
import { forget, remember } from "./artifact_restore.js";

export { diffRows } from "./artifact_versions.js";

/** The sandbox of a frame off the artifacts origin: the page's own scripts only (no same origin, popups, forms, top navigation). */
export const FRAME_SANDBOX = "allow-scripts";
const VIEWER_EVENT = "carlegid:artifact-viewer";
const SELECTION_EVENT = "carlegid:artifact-selection";      // = artifact_bridge.js SELECTION_EVENT
const RELOAD_EVENT = "carlegid:artifact-reload";            // = artifact_bridge.js RELOAD_EVENT
const EDITABLE_KINDS = new Set(["document", "spreadsheet", "whiteboard", "design", "slides", "voice", "notebook"]);   // they ask before reloading

/** The viewer shown: {id, latest(version)} (null: none). */
let shown = null;

/**
 * The artifact the assistant just published: the viewer showing it moves to the new version; otherwise it opens.
 * @param {any} client
 * @param {string} id
 * @param {number|null} [version]
 * @param {{open?: boolean}} [options] open: false = only a viewer already showing it is refreshed
 */
export async function showLatest(client, id, version = null, { open = true } = {}) {
  if (shown && shown.id === String(id)) return shown.latest(version);
  return open ? openArtifactViewer(client, id) : null;
}

/**
 * After a reload: the artifact that was open beside this chat, in the same view (artifact_restore.js). Gone, no
 * longer open to this account, or the user already in another chat: nothing is shown and the entry goes.
 * @param {any} client
 * @param {{chat: string, id: string, mode: string, version: number|null, fullscreen: boolean}} entry
 */
export async function reopenArtifact(client, entry) {
  let loaded;
  try { loaded = await artifactsApi.get(client, entry.id); } catch (_) { forget(entry.id); return null; }
  if (String(appState.get("currentConversationId") || "") !== entry.chat || shown) return null;   // the user went on
  const viewer = await openArtifactViewer(client, entry.id, { mode: entry.mode, loaded });
  if (entry.version && loaded.versions?.some((row) => Number(row.version) === entry.version)) viewer.showVersion?.(entry.version);
  if (entry.fullscreen && !isPhone() && !viewer.state?.fullscreen) viewer.actions?.fullscreen();
  return viewer;
}

let commentsRenderer = null;
/** ART-C: the comments panel. renderer({client, artifact, slot, frame}) draws into slot when the user opens it. */
export function setCommentsPanel(renderer) { commentsRenderer = typeof renderer === "function" ? renderer : null; }

/** The sandboxed frame of a version of the page (null = the current one); another account's page (shared with this
 * one) always opaque: the engine sandboxes a member's key too. */
export function artifactFrame(client, artifact, version = null) {
  const themed = themedSrc(frameUrl(client, artifact, version));    // light or dark as the interface (artifact_theme.js)
  const sandbox = isMine(artifact) ? frameSandbox(client, themed, FRAME_SANDBOX) : FRAME_SANDBOX;
  return el("iframe.artifact-frame", {
    src: markDownloads(themed, sandbox), sandbox, referrerpolicy: "no-referrer",
    title: kindText(artifact, TEXTS.titled, { title: artifact.title || artifact.id }),
  });
}

/** A file of a version as a Blob (the owner's own request, from the interface: the session header goes with it). */
async function fileBlob(client, artifact, version, file) {
  const path = typeof file.url === "string" && file.url.startsWith("/") ? file.url : pagePath(artifact.id, version, file.path);
  const response = await fetch(client.url(path), { headers: client.authHeaders() });   // the engine's own address (a fetch: served there)
  if (!response.ok) throw new Error(t("Download failed ({status})", { status: response.status }));
  return response.blob();
}

/**
 * Opens the viewer.
 * @param {any} client
 * @param {string | {id: string}} target the id, or a record of the list
 * @param {{onChanged?: () => void, mode?: string, fullscreen?: boolean, loaded?: {artifact: any, versions: any[]}}} [options]
 *   fullscreen: over the whole window at once (the artifacts page opens an artifact this way, like a full view; such
 *   a full view is not brought back after a reload); loaded: the record already read (reopenArtifact)
 */
export async function openArtifactViewer(client, target, { onChanged, mode = "preview", fullscreen = false, loaded = undefined } = {}) {
  const id = typeof target === "string" ? target : target.id;
  const stopBridge = () => window.dispatchEvent?.(new CustomEvent(VIEWER_EVENT, { detail: { artifact: {} } }));
  let chat = null;                                          // the chat inside the artifact (artifact_chat_pane.js)
  let live = null;                                          // live versions and select mode (artifact_push.js)
  let runner = null;                                        // "Run" of a code artifact (artifact_run.js)
  let alive = true;
  const host = openArtifactHost({ onClose: () => { alive = false; stopBridge(); chat?.destroy(); live?.destroy(); runner?.destroy(); if (shown?.host === host) shown = null; window.removeEventListener?.(SELECTION_EVENT, onSelection); window.removeEventListener?.(RELOAD_EVENT, onReload); forget(id); } });
  const onSelection = () => { if (host.isFullscreen() && !chat?.isOpen()) actions.fullscreen(); };
  const onReload = (event) => { if (String(event?.detail?.artifact?.id) === String(id)) showVersion(Number(event.detail.version) || null); };   // a version: a comment answer's "Show"
  const { body } = host;
  const changed = () => { onChanged?.(); announceChange({ id }); };
  // shown: an older version the user picked (null: the current one); held: the version the page still shows while a
  // newer one waits for the "New version" chip's Update (artifact_push.js; 0: none)
  const state = { artifact: null, versions: [], shown: null, held: 0, mode: mode === "code" ? "code" : "preview", fullscreen: false, changes: false,
    docked: host.docked, hasComments: Boolean(commentsRenderer), error: null, hasChat: false, chatOpen: false };
  try {
    ({ artifact: state.artifact, versions: state.versions } = loaded || await artifactsApi.get(client, id));
  } catch (error) {
    body.append(el("div.artifact-header", {}, [el("span.artifact-toolbar-spacer"), el("button.artifact-tool",
      { title: t("Close"), "aria-label": t("Close"), onclick: () => host.close() }, [icon(LUCIDE.x)])]),
    el("p.error-box", { text: error.status === 404 ? t("This AppliCE does not exist or is not shared with you.") : error.message }));
    return { close: host.close };
  }
  const header = el("div.artifact-header-slot");
  const banner = el("div.artifact-version-banner", { hidden: true });
  const errorBar = el("div.artifact-error-bar", { hidden: true, role: "alert" });
  const code = el("div.artifact-code-host", { hidden: true });
  const side = el("aside.artifact-side", { hidden: true });
  const slot = el("aside.artifact-comments-slot", { hidden: true, "data-slot": "comments" });
  let frame = artifactFrame(client, state.artifact);
  const stage = el("div.artifact-stage", {}, [frame, code, side, slot]);
  watchPanes(stage, header);                      // named panes, the focus in and back (artifact_access.js)
  if (canEdit(state.artifact)) {
    chat = mountChatPane({ client, artifact: state.artifact, docked: host.docked && !fullscreen,
      onPublished: (version) => latest(version), onToggle: (on) => { state.chatOpen = on; renderAll(); } });
    state.hasChat = true;
    state.chatOpen = chat.isOpen();
  }
  live = createLive({ client, id, stage, state, chat: () => chat, latest: (version) => latest(version),
    reloadFrame: () => showVersion(null), render: () => renderAll(), frame: () => frame,
    say: (text) => announce(header, text), onUpdated: (now, before) => noteUpdate(now, before) });
  body.append(header, banner, errorBar, el("div.artifact-workspace", {}, [chat?.element || null, stage].filter(Boolean)));
  const fixer = mountAutoFix({ client, anchor: errorBar, artifact: () => state.artifact, latest: (v) => latest(v), onError: (e) => showError(e) });
  const sources = new Map();                                // version -> the source answer, read once

  const setTitle = () => {
    const title = host.element?.querySelector?.(".dialog-header h2");
    if (title) title.textContent = state.artifact.title || nounOf(state.artifact);
  };
  const reload = async () => {
    ({ artifact: state.artifact, versions: state.versions } = await artifactsApi.get(client, id));
    sources.clear();
    chat?.setArtifact(state.artifact);
    setTitle();
  };
  const announceFrame = () => {
    const declared = state.artifact.capabilities || {};
    const setPanel = (renderer) => {
      commentsRenderer = declared.comments && typeof renderer === "function" ? (options) => renderer(options.slot) : null;
      state.hasComments = Boolean(commentsRenderer);
      renderAll();
    };
    import("./artifact_bridge.js").then(() => window.dispatchEvent(new CustomEvent(VIEWER_EVENT, { detail: {
      client, artifact: state.artifact, frame, slot, currentFrame: () => frame, setCommentsPanel: setPanel,
      onPageError: (error) => showError(error), ...live.detail } })))
      .catch((error) => showToast(error.message, { error: true }));
  };

  // ---------------------------------------------------------------- source (Code view, Copy)
  const sourceOf = (version) => {
    const key = version || 0;
    if (!sources.has(key)) sources.set(key, artifactsApi.source(client, id, version || null).catch((error) => { sources.delete(key); throw error; }));
    return sources.get(key);
  };
  const source = () => sourceOf(state.shown || state.held);          // what the page shows
  const shownNumber = () => state.shown || state.held || Number(state.artifact.current_version);
  const previous = () => versionStep(state.versions, shownNumber(), -1);
  const changesBar = () => {
    const before = previous();
    return before === null ? null : el("div.artifact-code-tools", {}, [
      el(`button.artifact-changes-toggle${state.changes ? ".on" : ""}`, { type: "button", "aria-pressed": String(state.changes),
        title: t("Show what changed since version {version}", { version: before }),
        onclick: () => { state.changes = !state.changes; renderCodeView(); } }, [icon(LUCIDE.history), el("span", { text: t("Changes") })]),
      visualTool(client, state, code, shownNumber(), before, () => renderCodeView()),
    ]);
  };
  const renderCodeView = async () => {
    code.replaceChildren(el("p.muted.artifact-code-loading", { text: t("Loading...") }));
    try {
      const answer = await source();
      const before = state.changes ? previous() : null;
      const older = before !== null ? await sourceOf(before) : null;
      if (state.mode !== "code") return;
      const text = typeof answer?.content === "string";
      const view = !text ? el("p.muted", { text: t("This file is not text: download it to open it.") })
        : older && typeof older.content === "string"
          ? renderChanges(older.content, answer.content, answer.path || "", { versions: `v${before} → v${shownNumber()}` })
          : renderCode(answer.content, answer.path || "", { truncated: Boolean(answer.truncated) });
      code.replaceChildren(...[text ? changesBar() : null, view].filter(Boolean));
    } catch (error) { code.replaceChildren(el("p.error-box", { text: error.message })); }
  };
  const compareWithPrevious = () => { state.changes = true; setMode("code"); };
  const noteChanges = async (now, before) => {
    try {
      const [older, newer] = await Promise.all([sourceOf(before), sourceOf(now)]);
      if (typeof older?.content !== "string" || typeof newer?.content !== "string") return false;
      const count = changeCount(lineDiff(older.content, newer.content));
      showChangeNote(`${t("Updated to v{version}", { version: now })} · ${changeText(count)}`, t("Compare with the previous"), compareWithPrevious);
      return true;
    } catch (_) { return false; }
  };
  const noteUpdate = async (now, before) => {               // "Updated to v4 · 3 lines changed", else a toast
    if (!(now !== before && before >= 1 && await noteChanges(now, before))) showToast(t("Updated to v{version}", { version: now }));
  };
  const setMode = (name) => {
    state.mode = name === "code" ? "code" : "preview";
    code.hidden = state.mode !== "code";
    frame.hidden = state.mode === "code";
    if (state.mode === "code") renderCodeView();
    renderAll();
  };
  const copy = async () => {
    try {
      const answer = await source();
      if (typeof answer?.content !== "string") { showToast(t("This file is not text: download it to open it."), { error: true }); return; }
      await copyToClipboard(answer.content);
      showToast(t("Copied"));
    } catch (error) { showToast(error.message, { error: true }); }
  };

  // ---------------------------------------------------------------- versions
  const showVersion = (version) => {
    state.shown = version && Number(version) !== Number(state.artifact.current_version) ? Number(version) : null;
    state.held = 0;                                         // the new frame shows what the header names
    const next = artifactFrame(client, state.artifact, state.shown);
    next.hidden = state.mode === "code";
    frame.replaceWith(next);
    frame = next;
    hideError();
    if (state.mode === "code") renderCodeView();
    renderAll();
    announceFrame();
  };
  const restore = async (version) => {
    try {
      await artifactsApi.restore(client, id, version);
      await reload();
    } catch (error) { showToast(error.message, { error: true }); return; }
    showToast(t("Version {version} restored as version {current}", { version, current: state.artifact.current_version }));
    showVersion(null);
    if (!side.hidden) renderHistory();
    changed();
  };
  const renderBanner = () => {
    banner.hidden = !state.shown;
    if (!state.shown) { banner.replaceChildren(); return; }
    banner.replaceChildren(...[
      icon(LUCIDE.history),
      el("span", { text: t("You are looking at version {version}; the current one is {current}.", { version: state.shown, current: state.artifact.current_version }) }),
      el("button.button.small", { text: t("Back to the current version"), onclick: () => showVersion(null) }),
      canEdit(state.artifact) ? el("button.button.small.primary", { text: t("Restore this version"), onclick: () => restore(state.shown) }) : null,
    ].filter(Boolean));
  };
  const renderHistory = () => renderVersionsSide(side, { client, artifact: state.artifact, versions: state.versions,
    onView: (version) => showVersion(version), onRestore: (version) => restore(version) });

  // ---------------------------------------------------------------- the page's error
  const hideError = () => { state.error = null; errorBar.hidden = true; errorBar.replaceChildren(); };
  const showError = (error) => {
    if (fixer.observe(error)) return;                     // a running Fix watches the page (artifact_autofix.js)
    state.error = error;
    const details = el("pre.artifact-error-text", { text: String(error?.message || ""), hidden: true });
    errorBar.replaceChildren(
      el("div.artifact-error-row", {}, [
        icon(LUCIDE.triangleAlert),
        el("span.artifact-error-title", { text: kindText(state.artifact, TEXTS.error) }),
        el("button.button.small", { text: t("Details"), "aria-expanded": "false",
          onclick: (event) => { details.hidden = !details.hidden; event?.currentTarget?.setAttribute?.("aria-expanded", String(!details.hidden)); } }),
        fixer.button(error),
        el("button.button.small.primary", { text: t("Try fixing"), onclick: () => {
          askToFix(state.artifact, state.error);
          showToast(t("The error is in the message box: send it and CarlEgid fixes it"));
          if (isPhone()) host.close();
        } }),
        el("button.artifact-tool.compact", { title: t("Dismiss"), "aria-label": t("Dismiss"), onclick: hideError }, [icon(LUCIDE.x)]),
      ]),
      details,
    );
    errorBar.hidden = false;
  };

  // ---------------------------------------------------------------- download and the "…" menu
  const download = async (anchor) => {
    let files = [];
    let formats = [];
    try {
      [files, formats] = await Promise.all([artifactsApi.files(client, id, state.shown),
        artifactsApi.exportAs(client, id, "", state.shown).then((answer) => answer?.formats || []).catch(() => [])]);
    } catch (error) { showToast(error.message, { error: true }); return; }
    const save = async (file) => {
      try { downloadBlob(await fileBlob(client, state.artifact, state.shown, file), file.path.split("/").pop() || "file"); }
      catch (error) { showToast(error.message, { error: true }); }
    };
    const exportAs = async (format) => {
      try {
        const answer = await artifactsApi.exportAs(client, id, format, state.shown);
        if (!answer?.ok) { showToast(answer?.message || t("Export failed"), { error: true }); return; }
        downloadBlob(exportBlob(answer), answer.filename || `artifact.${format}`);
      } catch (error) { showToast(error.message, { error: true }); }
    };
    artifactMenu(anchor, [
      { heading: state.shown ? t("The files of version {version}.", { version: state.shown }) : t("The files of the current version.") },
      ...(files.length ? files.map((file) => ({ label: file.path, hint: formatBytes(file.size), icon: LUCIDE.fileCode, run: () => save(file) }))
        : [{ heading: t("This version has no files.") }]),
      files.length > 1 ? { label: t("Download all"), icon: LUCIDE.download, run: async () => { for (const file of files) await save(file); } } : null,
      formats.length ? { heading: t("Export as") } : null,
      ...formats.map((format) => ({ label: format.toUpperCase(), icon: LUCIDE.download, run: () => exportAs(format) })),
    ], t("Download"));
  };
  const actions = {
    view: (version) => showVersion(version),
    mode: (name) => setMode(name),
    copy,
    download,
    share: () => import("./artifact_share.js").then((m) => m.openArtifactShareDialog(client, state.artifact, () => changed(), { version: state.shown })),
    menu: (anchor) => artifactMenu(anchor, [...moreItems(state, menuActions), installMenuItem(client, state.artifact), ...collabMenuItems(client, state.artifact, {
      shareToken: "", onCompare: previous() !== null ? compareWithPrevious : null, onChanged: async () => { await reload(); renderAll(); changed(); } })],
    t("More actions")),
    fullscreen: () => { state.fullscreen = host.setFullscreen(!host.isFullscreen()); renderAll(); },
    chat: () => chat?.toggle(),
    pick: () => live.togglePick(),
    run: () => runner?.run(),
    close: () => host.close(),
  };
  const menuActions = {
    customize: () => { customize(state.artifact); if (isPhone()) host.close(); },
    pin: async () => {
      try { await artifactsApi.pin(client, id, !state.artifact.pinned); } catch (error) { showToast(error.message, { error: true }); return; }
      state.artifact.pinned = !state.artifact.pinned;
      showToast(kindText(state.artifact, state.artifact.pinned ? TEXTS.pinned : TEXTS.unpinned));
      renderAll();
      changed();
    },
    newTab: () => window.open(frameUrl(client, state.artifact, state.shown), "_blank", "noopener,noreferrer"),
    history: () => { side.hidden = !side.hidden; if (!side.hidden) renderHistory(); },
    comments: () => {
      slot.hidden = !slot.hidden;
      if (!slot.hidden && !slot.dataset.filled && commentsRenderer) {
        slot.dataset.filled = "1";
        commentsRenderer({ client, artifact: state.artifact, slot, frame });
      }
    },
    remove: async () => {
      const confirmed = await confirmDialog(kindText(state.artifact, TEXTS.remove),
        t("\"{title}\", all its versions and its files will be permanently deleted. Its link stops working for everyone.",
          { title: state.artifact.title || id }), t("Delete"), true);
      if (!confirmed) return;
      try { await artifactsApi.remove(client, id); } catch (error) { showToast(t("Deletion failed: {error}", { error: error.message }), { error: true }); return; }
      showToast(kindText(state.artifact, TEXTS.deleted));
      host.close();
      changed();
    },
  };
  const renderAll = () => {
    refreshHeader(header, () => renderHeader(state, actions));     // the focus kept (artifact_access.js)
    renderBanner();
    const beside = appState.get("currentConversationId");          // the panel beside a chat comes back after a reload
    if (alive && host.docked && !fullscreen && beside) {           // (artifact_restore.js: this tab only, no key)
      remember({ chat: beside, id, mode: state.mode, version: state.shown, fullscreen: host.isFullscreen() });
    }
  };

  const latest = async (version) => {
    const before = Number(state.artifact.current_version);
    try { await reload(); } catch (error) { showToast(error.message, { error: true }); return; }
    const now = Number(state.artifact.current_version);
    if (now === before && live.current(now)) return;       // the live stream was first: the page shows it already
    // an editor page may hold unsaved edits: it is told, and asks before loading the new version (RELOAD_EVENT)
    if (now !== before && !state.shown && EDITABLE_KINDS.has(state.artifact.kind) && frame.contentWindow) {
      frame.contentWindow.postMessage({ carlegid: 1, event: "version", version: now }, "*");
      renderAll();
    } else if (now === before || !(await live.apply(now, before))) showVersion(null);
    else renderAll();                                       // changed in place (or the "New version" chip)
    if (!side.hidden) renderHistory();
    if (state.held) return;              // the page still shows an older version: the chip alone speaks of this one
    if (now !== before || (version && Number(version) === now)) await noteUpdate(now, before);
  };
  runner = mountRunner({ client, stage, state, source: () => source(), render: () => renderAll(), chat: () => chat });
  shown = { id: String(id), host, latest };
  window.addEventListener?.(SELECTION_EVENT, onSelection);
  window.addEventListener?.(RELOAD_EVENT, onReload);
  if (fullscreen) state.fullscreen = host.setFullscreen(true);
  setTitle();
  setMode(state.mode);
  announceFrame();
  return { close: host.close, showVersion, restore, setMode, showError, latest, state, actions: { ...actions, ...menuActions } };
}
