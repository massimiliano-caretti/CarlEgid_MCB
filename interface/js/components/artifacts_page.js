// @ts-check
/**
 * The artifacts page ("Artefatti", docs/ARTIFACTS.md §7; the address #/artifacts): a full view in the main area, in
 * place of the chat (the sidebar stays). index.html keeps its container (<section id="artifacts-page">); while it is
 * open body.artifacts-page-open hides the chat's topbar, messages and composer (css/artifacts_page.css).
 *
 *   header    the serif heading
 *   bar       the tabs All | Yours | Shared with you, and four round buttons: search, filter, list / grid, + (the
 *             menu of new things) (artifact_home_bar.js)
 *   create    large tiles: Document, Presentation, Spreadsheet, Design, Data, Whiteboard, Voice; one click makes a blank
 *             of that kind and opens it full screen (artifact_create.js); not on "Shared with you"
 *   examples  the examples CarlEgid ships, opened from "+ > From an example" or the link beside the tiles
 *             (artifact_examples.js); closing them brings the entries back
 *   entries   the grid of cards (artifact_tiles.js) or the list of rows (artifact_rows.js); a card opens the artifact
 *             full screen (artifact_viewer.js; another account's: artifact_shared.js), closing it comes back here
 *
 * The list is GET /api/artifacts?scope=everything|mine|with_me&kind=&q=&pinned= (read again when an artifact changes).
 * The owner's + menu also has "What is left in CarlEgid": TODO_LIST.md as his one list artifact, refreshed and opened
 * (POST /api/artifact-todo, engine/assistant/artifacts/todo_page.py).
 * Leaving: a chat picked in the sidebar, New chat, or an address that is not #/artifacts restores the chat.
 */

import { currentLanguage, currentLocale, t } from "../i18n/index.js";
import { TEXTS, kindText } from "./artifact_noun.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { announceChange, artifactAddress, artifactsApi, frameUrl, relativeTime } from "./artifacts_api.js";
import { artifactMenu } from "./artifact_header.js";
import { startChatWith } from "./artifact_chat_actions.js";
import { PreviewPool, arrangeArtifacts, artifactTile } from "./artifact_tiles.js";
import { filterExamples, openExample } from "./artifact_examples.js";
import { CREATE_TILES, IMPORT_ACCEPT, NEW_KINDS, createBlank, importFile } from "./artifact_create.js";
import { DEFAULT_FILTERS, TABS, homeBar, storeView, storedView } from "./artifact_home_bar.js";
import { artifactRow, ownerLine, rowsHeader } from "./artifact_rows.js";
import { collabMenuItems, folderBar } from "./artifact_collab_menu.js";

export { TABS };
export const PAGE_ID = "artifacts-page";
export const OPEN_CLASS = "artifacts-page-open";
export const SCOPES = { all: "everything", mine: "mine", shared: "with_me" };
const PAGE_HASH = /^#\/artifacts\/?$/;
const LEAVING = "#new-chat, .conversation-title, #open-team-channels";           // the sidebar's ways back to a chat
const RELOAD_DELAY_MS = 150;

let active = null;          // the page shown: {close, reload}
let watchingChats = false;

/** The request a new chat about an artifact starts with. */
export function newArtifactRequest() {
  return t("Create an AppliCE: ");
}

/** The page's container (made in the main area when the page has none). */
function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.artifacts-page#${PAGE_ID}`, { "aria-label": t("Showcase") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

/** Closes the page shown, if any (the chat comes back). */
export function closeArtifactsPage() {
  active?.close();
}

const TIP_KEY = "carlegid.artifactsTipDismissed";
/** Whether the one-time tip of the page was dismissed in this browser. */
let tipClosed = false;                 // this visit, whatever the storage keeps
export function tipDismissed() {
  try { return tipClosed || localStorage.getItem(TIP_KEY) === "1"; } catch (_) { return tipClosed; }
}
function dismissTip() {
  tipClosed = true;
  try { localStorage.setItem(TIP_KEY, "1"); } catch (_) { /* not kept: it comes back next time */ }
}

/** True for the owner of CarlEgid (an admin account, or this computer with nobody signed in). */
const isOwner = () => appState.get("config")?.access?.owner !== false;

/** True for another account's artifact (Shared with you). @param {any} item */
const sharedItem = (item) => Boolean(item?.shared_with_me || item?.is_owner === false);

/**
 * Opens the page (or brings the one open to the front, on the given tab).
 * @param {any} client
 * @param {{onClose?: () => void, tab?: string}} [options]
 */
export function openArtifactsPage(client, { onClose, tab = "" } = {}) {
  if (active) { if (tab) active.setTab(tab); return active; }
  const root = container();
  const state = { tab: SCOPES[tab] ? tab : "all", q: "", ...DEFAULT_FILTERS, view: storedView(), items: null, error: null,
    examples: null, showExamples: tab === "inspiration", kinds: /** @type {Set<string>|null} */ (null),
    folder: /** @type {string|null} */ (null), folders: [] };
  const pool = new PreviewPool();
  const entries = el("div.artifacts-entries");
  const createRow = el("section.artifacts-create", { "aria-label": t("Create something new") });
  const tip = el("div.artifacts-tip", { role: "note" });
  const fileInput = el("input", { type: "file", accept: IMPORT_ACCEPT, hidden: true });
  const menuButton = el("button.artifacts-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
    onclick: () => document.getElementById("sidebar-open")?.click() }, [icon(LUCIDE.menu)]);

  // ---------------------------------------------------------------- actions
  // shared with the user's account (a role): the full viewer, within his role; opened by a link: the read-only view
  const openArtifact = (artifact) => (sharedItem(artifact) && !artifact.role
    ? import("./artifact_shared.js").then((m) => m.openSharedArtifact(client, artifact, { fullscreen: true }))
    : import("./artifact_viewer.js").then((m) => m.openArtifactViewer(client, artifact, { fullscreen: true })));
  const create = async (kind) => {
    try { const record = await createBlank(client, kind); if (record?.id) openArtifact(record); }
    catch (error) { showToast(t("It could not be created: {error}", { error: error.message }), { error: true }); }
  };
  const connect = (artifact = null) => import("./artifact_connect.js").then((m) => m.openConnectDialog(client, artifact));
  const openLink = () => import("./artifact_shared.js").then((m) => m.openSharedLinkDialog(client, {
    onOpened: (item) => { setTab("shared"); if (item) openArtifact(item); } }));
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files?.[0];
    fileInput.value = "";
    if (!file) return;
    try { const record = await importFile(client, file); if (record?.id) openArtifact(record); }
    catch (error) { showToast(error.message, { error: true }); }
  });
  const removeArtifact = async (artifact) => {
    const confirmed = await confirmDialog(kindText(artifact, TEXTS.remove),
      t("\"{title}\", all its versions and its files will be permanently deleted. Its link stops working for everyone.",
        { title: artifact.title || artifact.id }), t("Delete"), true);
    if (!confirmed) return;
    try { await artifactsApi.remove(client, artifact.id); } catch (error) { showToast(t("Deletion failed: {error}", { error: error.message }), { error: true }); return; }
    showToast(kindText(artifact, TEXTS.deleted));
    announceChange({ id: artifact.id });
  };
  const forget = async (artifact) => {
    try { await artifactsApi.forgetShared(client, artifact.id); } catch (error) { showToast(error.message, { error: true }); return; }
    showToast(t("Removed from your Showcase: the original is untouched"));
    announceChange({ id: artifact.id });
  };
  const togglePin = async (artifact) => {
    try { await artifactsApi.pin(client, artifact.id, !artifact.pinned); } catch (error) { showToast(error.message, { error: true }); return; }
    artifact.pinned = !artifact.pinned;
    renderEntries();
    announceChange({ id: artifact.id });
  };
  const whatIsLeft = async () => {
    try {
      const done = await artifactsApi.refreshTodo(client, currentLanguage());
      showToast(done?.changed ? t("The list is up to date: {count} items", { count: done.items })
        : t("Nothing changed in the list since the last time"));
      announceChange({ id: done?.artifact?.id });
      if (done?.artifact?.id) openArtifact(done.artifact);
    } catch (error) { showToast(t("The list could not be read: {error}", { error: error.message }), { error: true }); }
  };
  const linkToken = (artifact) => (artifact.role ? "" : (/\/@([A-Za-z0-9_-]{16,200})\//.exec(artifact.share_url || "") || [])[1] || "");
  const cardMenu = (artifact, anchor) => artifactMenu(anchor, sharedItem(artifact) ? [
    { label: t("Open"), icon: LUCIDE.eye, run: () => openArtifact(artifact) },
    { label: t("Open in a new tab"), icon: LUCIDE.externalLink, run: () => window.open(frameUrl(client, artifact), "_blank", "noopener,noreferrer") },
    ...collabMenuItems(client, artifact, { shareToken: linkToken(artifact) }),
    { label: t("Remove from my list"), icon: LUCIDE.trash2, danger: true, run: () => forget(artifact) },
  ] : [
    { label: t("Open"), icon: LUCIDE.eye, run: () => openArtifact(artifact) },
    { label: artifact.pinned ? t("Unpin") : t("Pin"), icon: artifact.pinned ? LUCIDE.pinOff : LUCIDE.pin, run: () => togglePin(artifact) },
    { label: t("Connect a connector"), icon: LUCIDE.plug, run: () => connect(artifact) },
    { label: t("Open in a new tab"), icon: LUCIDE.externalLink, run: () => window.open(frameUrl(client, artifact), "_blank", "noopener,noreferrer") },
    ...collabMenuItems(client, artifact, { onChanged: () => { loadFolders(); load(); } }),
    { label: t("Delete"), icon: LUCIDE.trash2, danger: true, run: () => removeArtifact(artifact) },
  ], t("More actions"));
  const showExamples = (on) => {
    state.showExamples = on;
    if (on && state.examples === null) loadExamples();
    renderEntries();
  };
  const plusMenu = (anchor, others = false) => {
    const kinds = NEW_KINDS.filter(([kind]) => !others || !CREATE_TILES.some(([tile]) => tile === kind))
      .filter(([kind]) => !state.kinds || state.kinds.has(kind));
    return artifactMenu(anchor, [
    ...(kinds.length ? [{ heading: t("New") }] : []),       // the tiles' "+": every kind already has its tile
    ...kinds.map(([kind, label, markup]) => ({ label: t(label), icon: markup, run: () => create(kind) })),
    { heading: t("Other ways") },
    { label: t("From an example"), icon: LUCIDE.lightbulb, run: () => showExamples(true) },
    { label: t("Import a file"), hint: t("Markdown, CSV, HTML, Word, Excel, PowerPoint…"), icon: LUCIDE.upload, run: () => fileInput.click() },
    { label: t("Ask CarlEgid in a chat"), icon: LUCIDE.messageSquarePlus, run: () => startChatWith(newArtifactRequest()) },
    { label: t("Open a shared link"), icon: LUCIDE.link, run: openLink },
    { label: t("Connect a connector"), hint: t("Live data for an AppliCE"), icon: LUCIDE.plug, run: () => connect() },
    isOwner() ? { label: t("What is left in CarlEgid"), hint: t("The to-do list as a page to filter"), icon: LUCIDE.listTodo, run: whatIsLeft } : null,
    ], t("New"));
  };

  // ---------------------------------------------------------------- drawing
  const bar = homeBar({
    onTab: (name) => setTab(name),
    onSearch: (q) => { state.q = q; if (state.showExamples) renderEntries(); else load(); },
    onFilter: (change) => { Object.assign(state, change); renderBar(); load(); },
    onView: (view) => { state.view = view; storeView(view); renderBar(); renderEntries(); },
    onPlus: plusMenu,
  });
  const renderBar = () => bar.render(state);
  const setTab = (name) => {
    state.tab = SCOPES[name] ? name : "all";
    state.showExamples = false;
    root.dataset.tab = state.tab;
    renderBar();
    state.items = null;
    renderEntries();
    load();
  };
  const renderCreate = () => {
    const more = el("button.artifacts-create-more", { type: "button", title: t("Other kinds and ways to start"),
      "aria-label": t("Other kinds and ways to start"), "aria-haspopup": "menu", onclick: () => plusMenu(more, true) }, [icon(LUCIDE.plus)]);
    createRow.replaceChildren(
      el("h2.artifacts-create-heading", { text: t("Create something new") }),
      el("div.artifacts-create-tiles", {}, [...CREATE_TILES.map(([kind, label, markup, badge]) => {
        const missing = Boolean(state.kinds && !state.kinds.has(kind));
        return el(`button.artifacts-create-tile${missing ? ".unavailable" : ""}`, {
          type: "button", "data-kind": kind, "aria-disabled": missing ? "true" : null,
          title: missing ? t("Not available in this version of CarlEgid yet") : t(label),
          onclick: () => { if (!missing) create(kind); },
        }, [
          el("span.artifacts-create-face", { "aria-hidden": "true" }, [icon(markup), badge ? el("span.artifacts-create-badge", { text: t(badge) }) : null]),
          el("span.artifacts-create-label", { text: t(label) }),
        ]);
      }), more]),
    );
  };
  const renderTip = () => {
    if (tipDismissed()) { tip.hidden = true; tip.replaceChildren(); return; }
    tip.hidden = false;
    tip.replaceChildren(
      el("div.artifacts-tip-text", {}, [el("strong", { text: t("Make it here, improve it together") }),
        el("span", { text: t("Create documents, sheets and presentations and work on them together with CarlEgid.") })]),
      el("button.artifacts-tip-close", { type: "button", title: t("Dismiss"), "aria-label": t("Dismiss"),
        onclick: () => { dismissTip(); renderTip(); } }, [icon(LUCIDE.x)]),
    );
  };
  const notice = (text) => el("p.artifacts-notice", { text });
  const emptyState = () => (state.tab === "shared" ? el("div.artifacts-empty", {}, [
    el("span.artifacts-empty-icon", { "aria-hidden": "true" }, [icon(LUCIDE.users)]),
    el("h2.artifacts-empty-title", { text: t("Nothing shared with you yet") }),
    el("p.artifacts-empty-text", { text: t("When someone shares an AppliCE with you, open its link here: it stays in this list while it is shared.") }),
    el("button.artifacts-new", { type: "button", onclick: openLink }, [icon(LUCIDE.link), el("span", { text: t("Open a shared link") })]),
  ]) : el("div.artifacts-empty", {}, [
    el("span.artifacts-empty-icon", { "aria-hidden": "true" }, [icon(LUCIDE.layoutGrid)]),
    el("h2.artifacts-empty-title", { text: t("The Showcase is empty") }),
    el("p.artifacts-empty-text", { text: t("Start one from the tiles above, or ask CarlEgid for a page, a document, a deck or a dashboard: it is kept here, to open, update and share.") }),
    el("div.artifacts-empty-actions", {}, [
      el("button.artifacts-new", { type: "button", onclick: () => startChatWith(newArtifactRequest()) }, [icon(LUCIDE.messageSquarePlus), el("span", { text: t("Ask in a chat") })]),
      el("button.artifacts-link", { type: "button", text: t("Browse the examples"), onclick: () => showExamples(true) })]),
  ]));
  const examplesView = () => {
    const header = el("div.artifacts-section-header", {}, [el("h2.artifacts-section-title", { text: t("Examples") }),
      el("button.artifacts-link", { type: "button", text: t("Back to the Showcase"), onclick: () => showExamples(false) })]);
    if (state.examples === null) return [header, notice(t("Loading..."))];
    const shown = filterExamples(state.examples, { q: state.q, kind: state.kind });
    return [header, el("div.artifacts-grid", { role: "list" }, shown.length ? shown.map((example) => artifactTile({ ...example, title: t(example.title || "") }, {
      pool, src: artifactAddress(client, example.frame_url), subtitle: t(example.description || ""),
      onOpen: () => openExample(client, example, { onCopied: (record) => { showExamples(false); if (record?.id) openArtifact(record); } }),
    })) : [notice(t("No example matches."))])];
  };
  const renderEntries = () => {
    pool.reset();
    if (state.showExamples) { entries.replaceChildren(...examplesView()); return; }
    if (state.error) { entries.replaceChildren(el("p.error-box", { text: t("The Showcase is not available: {error}", { error: state.error }) })); return; }
    if (state.items === null) { entries.replaceChildren(notice(t("Loading..."))); return; }
    const items = arrangeArtifacts(state.items, state.sort);
    const heading = el("div.artifacts-section-top", {}, [
      el("h2.artifacts-section-title", { text: { all: t("All AppliCE"), mine: t("Your AppliCE"), shared: t("Shared with you") }[state.tab] }),
      state.tab === "shared" ? null : folderBar(state.folders, state.folder, (folder) => { state.folder = folder; load(); })]);
    if (!items.length) { entries.replaceChildren(heading, state.q || state.kind || state.pinned || state.folder !== null ? notice(t("Nothing in the Showcase matches.")) : emptyState()); return; }
    if (state.view === "list") {
      entries.replaceChildren(heading, el("div.artifact-rows", { role: "grid", "aria-label": t("AppliCE") },
        [rowsHeader(), ...items.map((item) => artifactRow(item, { onOpen: openArtifact, onMenu: cardMenu }))]));
      return;
    }
    entries.replaceChildren(heading, el("div.artifacts-grid", { role: "list" }, items.map((artifact) => artifactTile(artifact, {
      pool, src: artifact.frame_url ? frameUrl(client, artifact) : "", onOpen: openArtifact, onMenu: cardMenu,
      subtitle: sharedItem(artifact) ? [ownerLine(artifact), relativeTime(artifact.updated_at, currentLocale())].filter(Boolean).join(" · ") : "",
    }))));
  };

  // ---------------------------------------------------------------- loading
  let seq = 0;
  const load = async () => {
    const mine = seq += 1;
    try {
      const folder = state.tab === "shared" ? null : state.folder;
      const items = await artifactsApi.list(client, { scope: SCOPES[state.tab], kind: state.kind, q: state.q, pinned: state.pinned, folder });
      if (mine !== seq) return;                         // a newer search or filter is on its way
      state.items = items;
      state.error = null;
    } catch (error) {
      if (mine !== seq) return;
      state.error = error.message;
    }
    renderEntries();
  };
  const loadExamples = async () => {
    try { state.examples = await artifactsApi.examples(client); } catch (_) { state.examples = []; }
    if (state.showExamples) renderEntries();
  };
  const loadKinds = async () => {
    try { state.kinds = new Set(await artifactsApi.kinds(client)); } catch (_) { state.kinds = null; }
    renderCreate();
  };
  const loadFolders = async () => {
    try { state.folders = await artifactsApi.folders(client); } catch (_) { state.folders = []; }
    if (state.folder && !state.folders.some((folder) => folder.name === state.folder)) state.folder = null;
    renderEntries();
  };
  let reloadTimer = null;
  const onChanged = () => { clearTimeout(reloadTimer); reloadTimer = setTimeout(() => { loadFolders(); load(); }, RELOAD_DELAY_MS); };

  // ---------------------------------------------------------------- leaving
  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  const page = {
    root, state, setTab, reload: load, showExamples,
    close: () => {
      if (active !== page) return;
      active = null;
      pool.reset();
      bar.stop();
      clearTimeout(reloadTimer);
      document.removeEventListener("click", onClick, true);
      document.removeEventListener("carlegid:artifacts-changed", onChanged);
      window.removeEventListener("hashchange", onHash);
      document.body?.classList?.remove(OPEN_CLASS);
      root.hidden = true;
      root.replaceChildren();
      onClose?.();
    },
  };
  active = page;
  if (!watchingChats) {                                   // another chat opened from anywhere (a link, a card)
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  document.addEventListener("click", onClick, true);
  document.addEventListener("carlegid:artifacts-changed", onChanged);
  window.addEventListener("hashchange", onHash);

  root.replaceChildren(el("div.artifacts-page-inner", {}, [
    el("header.artifacts-page-header", {}, [menuButton, el("h1.artifacts-page-title", { text: t("Showcase") })]),
    bar.element, tip, createRow, entries, fileInput,
  ]));
  root.hidden = false;
  root.dataset.tab = state.tab;
  document.body?.classList?.add(OPEN_CLASS);
  root.scrollTop = 0;
  renderBar();
  renderTip();
  renderCreate();
  renderEntries();
  if (state.showExamples) loadExamples();
  loadKinds();
  loadFolders();
  load();
  return page;
}
