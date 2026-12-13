/**
 * The "Artifacts" entry of the sidebar ("Artefatti", docs/ARTIFACTS.md §7) and the addresses of the section:
 *
 *   #open-artifacts   (index.html) opens the artifacts page (artifacts_page.js, a full view in place of the chat);
 *                     #artifact-pins lists the pinned artifacts under it
 *   #/artifacts       opens the page;  #/artifacts/<id>  opens that artifact's viewer (a link pasted or shared)
 *
 * Loaded on demand by sidebar.js (main.js is at its size limit). The pinned list is GET /api/artifacts?pinned=true,
 * read again after signing in (the configuration changes) and whenever an artifact changes (pin, delete, share;
 * debounced: a history redraw announces each of its cards). It also starts the topbar's list of the open chat's
 * artifacts (artifact_chat_actions.js). An artifact opens in the panel beside the chat (artifact_viewer.js).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { KINDS, artifactsApi, kindOf } from "./artifacts_api.js";
import { startChatArtifacts } from "./artifact_chat_actions.js";
import { startRestore } from "./artifact_restore.js";

export const ARTIFACTS_HASH_PATTERN = /^#\/artifacts(?:\/([A-Za-z0-9_-]{1,80}))?\/?$/;
const MAX_PINNED_SHOWN = 8;
const REFRESH_DELAY_MS = 150;

/** What an address asks for: {gallery: true}, {id}, or null (not an artifacts address). */
export function artifactsRoute(hash) {
  const match = String(hash || "").match(ARTIFACTS_HASH_PATTERN);
  if (!match) return null;
  return match[1] ? { id: match[1] } : { gallery: true };
}

/** The address bar goes back to the open chat (or to none) once the page or the viewer closes. */
function leaveArtifactsHash() {
  if (!artifactsRoute(location.hash)) return;
  const chat = appState.get("currentConversationId");
  history.replaceState(null, "", `${location.pathname}${location.search}${chat ? `#/c/${chat}` : ""}`);
}

/** The rows of the pinned artifacts in the sidebar. */
export function pinnedRows(items, onOpen) {
  return items.slice(0, MAX_PINNED_SHOWN).map((artifact) => el("button.sidebar-link.artifact-pin-link", {
    title: artifact.title || artifact.id, onclick: () => onOpen(artifact),
  }, [icon(KINDS[kindOf(artifact)].icon), el("span", { text: artifact.title || t("Untitled artifact") })]));
}

export function startArtifactsSidebar(client, { collapseOnMobile = () => {} } = {}) {
  const entry = document.getElementById("open-artifacts");
  const list = document.getElementById("artifact-pins");
  let gallery = null;

  const openGallery = () => {
    gallery ||= import("./artifacts_page.js")             // one page at a time, also while its module loads
      .then((m) => m.openArtifactsPage(client, { onClose: () => { gallery = null; leaveArtifactsHash(); } }))
      .catch((error) => { gallery = null; throw error; });
    return gallery;
  };
  const openViewer = async (target) => (await import("./artifact_viewer.js")).openArtifactViewer(client, target);
  const refresh = async () => {
    if (!list) return;
    let items = [];
    try { items = await artifactsApi.list(client, { pinned: true }); } catch (_) { items = []; }   // a guest, an older engine
    items = items.filter((item) => item.pinned !== false);
    list.replaceChildren(...pinnedRows(items, (artifact) => { collapseOnMobile(); openViewer(artifact); }));
    list.hidden = !items.length;
  };
  const route = () => {
    const wanted = artifactsRoute(location.hash);
    if (!wanted) return;
    if (wanted.id) openViewer(wanted.id).then(() => leaveArtifactsHash());
    else openGallery();
  };

  entry?.addEventListener("click", () => {
    collapseOnMobile();
    history.replaceState(null, "", `${location.pathname}${location.search}#/artifacts`);
    openGallery();
  });
  // "/artifacts" and other modules ask for the page with this event (they do not hold the client)
  document.addEventListener("carlegid:open-artifacts", () => {
    history.replaceState(null, "", `${location.pathname}${location.search}#/artifacts`);
    openGallery();
  });
  window.addEventListener("hashchange", route);
  let timer = null;
  document.addEventListener("carlegid:artifacts-changed", () => { clearTimeout(timer); timer = setTimeout(refresh, REFRESH_DELAY_MS); });
  const chat = startChatArtifacts(client, { open: (artifact) => { collapseOnMobile(); openViewer(artifact); } });
  // after a reload, the artifact that was open beside the chat comes back (artifact_restore.js; nothing in the address)
  startRestore((entry) => import("./artifact_viewer.js").then((m) => m.reopenArtifact(client, entry)).catch(() => {}));
  // After the configuration (sign-in included): the pinned list of this user; the address once, at start-up
  let routed = false;
  const onConfig = () => {
    refresh();
    if (!routed) { routed = true; route(); }
  };
  appState.on("config", onConfig);
  if (appState.get("config")) onConfig();                 // the configuration arrived before this module
  return { refresh, openGallery, openViewer, chat };
}
