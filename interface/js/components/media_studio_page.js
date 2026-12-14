// @ts-check
/**
 * The Media studio page (UNS-11; the address #/media-studio, #/media-studio/<tab> on a tab): Audio, Translate and
 * Video in one full view in place of the chat, every action a call of the chat tool that does it (engine/api/media_studio). Every signed-in account may
 * open it; the tools' own rules decide what each may do. Its module, its stylesheet (css/media_studio_page.css) and
 * its translations (i18n/pages/media_studio) load when it first opens.
 *
 *   tabs        Audio (speak, clone a voice, music, transcribe, edit, separate, convert), Translate (text, file),
 *               Video (generate, extend, soundtrack, subtitles); the last tab and action are remembered per browser;
 *               More > Media > Audio, Translation and Video open it on that tab (`tab`), or switch the open page to it
 *   form        media_studio_forms.js: the action's fields and what it needs that is missing here
 *   results     media_studio_view.js: the jobs (state, the tool's status line, what it made) and the studio's files
 *
 * Updates: one GET /api/media-studio/catalog when it opens, then the engine's stream GET /api/media-studio/stream
 * (Server-Sent Events, at most two a second, only after a change): no polling. The stream is closed while the page is
 * hidden and when it closes. A job's node is replaced only when that job changed, so a player keeps playing.
 * Temporary mode (the next chat temporary, or a temporary chat open): the studio works in a temporary chat of its
 * own, and closing the page ends it with everything it made.
 */

import { currentLanguage, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import "../utils/sse_stream.js";
import { confirmDialog } from "./dialog.js";
import { ACTIONS, TABS, actionOf } from "./media_studio_actions.js";
import { buildForm } from "./media_studio_forms.js";
import { enginesLine, fileView, jobView } from "./media_studio_view.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "media-studio-page";
export const OPEN_CLASS = "media-studio-page-open";
export const PAGE_HASH = /^#\/media-studio(\/(audio|translate|video))?\/?$/;
const STYLE_ID = "media-studio-page-style";
const STREAM = "/api/media-studio/stream";
const REMEMBER = "carlegid.mediaStudio";
const STATUS_OP = "translate_status";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-api-monitor, #open-data-builder, #open-gallery, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";   // its own tabs' entries (#open-media-audio...) switch the tab

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/media_studio_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.media-studio-page#${PAGE_ID}`, { "aria-label": t("Media studio") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

function remembered() {
  try { return JSON.parse(localStorage.getItem(REMEMBER) || "{}") || {}; } catch { return {}; }
}

function remember(view) {
  try { localStorage.setItem(REMEMBER, JSON.stringify(view)); } catch { /* private window: not remembered */ }
}

/** Reads the engine's stream until it ends or `signal` aborts; onJobs for every event. */
export async function followStream(client, onJobs, signal) {
  const response = await fetch(client.url(STREAM), { headers: client.authHeaders(), signal, cache: "no-store" });
  if (!response.ok || !response.body) throw new Error(response.statusText || String(response.status));
  await globalThis.CarlEgidSse.readStream(response.body, (message) => {
    if (message.data) onJobs(JSON.parse(message.data).jobs || []);
  });
}

function wantsTemporary() {
  return Boolean(appState.get("temporaryChat") || appState.get("currentConversation")?.temporary);
}

export function closeMediaStudioPage() {
  active?.close();
}

/** The address of a tab, kept only while the address is the page's own. @param {string} tab */
function addressTab(tab) {
  if (PAGE_HASH.test(location.hash)) history.replaceState(null, "", `${location.pathname}${location.search}#/media-studio/${tab}`);
}

/**
 * Opens the page (or keeps the one open, switched to `tab` when one is given). follow: the stream reader (tests pass
 * their own); tab: "audio" | "translate" | "video" (else the last one used); onClose: called when it closes (each
 * opener's own).
 * @param {any} client @param {{onClose?: () => void, follow?: typeof followStream, tab?: string}} [options]
 */
export async function openMediaStudioPage(client, { onClose, follow = followStream, tab } = {}) {
  if (active) { active.join(onClose, tab); return active; }
  const root = container();
  const closers = new Set(onClose ? [onClose] : []);
  let wanted = TABS.some((known) => known.id === tab) ? tab : "";
  const page = { close: () => {}, showTab: (next) => { wanted = next; },
    join: (more, next) => { if (more) closers.add(more); if (next) page.showTab(next); } };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("media_studio")]);
  const language = (currentLanguage() || "").slice(0, 16);
  const catalogPath = () => `/api/media-studio/catalog?temporary=${wantsTemporary()}&language=${encodeURIComponent(language)}`;
  let catalog;
  try { catalog = await client.request(catalogPath()); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    closers.delete(onClose);
    for (const closed of closers) closed();          // the entries that joined while it was opening
    return null;
  }
  const chatId = catalog.chat.id;
  const temporary = Boolean(catalog.chat.temporary);
  const saved = remembered();
  const view = { tab: wanted || (TABS.some((known) => known.id === saved.tab) ? saved.tab : "audio"), action: { ...(saved.action || {}) } };
  let files = [...(catalog.files || [])];
  let jobs = [...(catalog.jobs || [])];
  let engines = "";
  let statusAsked = false;
  let reader = null;
  let shownForm = null;
  const seenDone = new Set(jobs.filter((job) => job.state === "done").map((job) => job.id));
  const jobNodes = new Map();                    // job id -> {key, node}
  const fileNodes = new Map();                   // file id -> node

  const readiness = (op) => (catalog.operations || []).find((entry) => entry.id === op) || null;
  const label = (op) => { const found = actionOf(op); return found ? t(found.action.label) : op; };

  // ---------------------------------------------------------------- engine calls
  async function run(request) {
    const answer = await client.request("/api/media-studio/run", { method: "POST",
      body: { ...request, chat_id: chatId, language } });
    if (answer?.job) { jobs = [answer.job, ...jobs.filter((job) => job.id !== answer.job.id)]; renderJobs(); }
    return answer?.job;
  }
  async function upload(file) {
    const info = await client.uploadFile(chatId, file);
    if (info?.id) { files = [info, ...files.filter((known) => known.id !== info.id)]; renderFiles(); shownForm?.refillFiles(); }
    return info;
  }
  async function stopJob(id) {
    try { await client.request(`/api/media-studio/jobs/${encodeURIComponent(id)}/stop`, { method: "POST" }); } catch (error) {
      showToast(error.message, { error: true });
    }
  }
  async function refreshCatalog() {
    try {
      const fresh = await client.request(catalogPath());
      if (fresh?.chat?.id === chatId) { catalog = { ...catalog, operations: fresh.operations, voices: fresh.voices }; renderAction(); }
    } catch { /* the old catalog stays */ }
  }
  async function allowSpeechModel() {
    const allowed = await confirmDialog(t("Download the speech recognition model?"),
      t("Download it now? Only this once: afterwards voice input works offline."), t("Download"));
    if (!allowed) return;
    try { await client.downloadSpeechModel(); } catch (error) { showToast(error.message, { error: true }); return; }
    await refreshCatalog();
  }

  // ---------------------------------------------------------------- the page
  const tabsRow = el("div.media-studio-tabs", { role: "tablist" });
  const chips = el("div.media-studio-chips", { role: "group" });
  const engineNote = el("p.media-studio-engines", { hidden: true });
  const formBox = el("div.media-studio-form-box");
  const jobsBox = el("div.media-studio-jobs");
  const noJobs = el("p.media-studio-empty", { text: t("Nothing made yet in this studio.") });
  const filesBox = el("div.media-studio-gallery");
  const noFiles = el("p.media-studio-empty", { text: t("No file yet.") });

  function renderTabs() {
    tabsRow.replaceChildren(...TABS.map((tab) => el(`button.media-studio-tab${tab.id === view.tab ? ".selected" : ""}`, {
      type: "button", role: "tab", "aria-selected": String(tab.id === view.tab), text: t(tab.label),
      onclick: () => page.showTab(tab.id) })));
  }
  function renderAction() {
    const actions = ACTIONS[view.tab];
    const chosen = actions.find((action) => action.id === view.action[view.tab]) || actions[0];
    chips.replaceChildren(...actions.map((action) => el(`button.media-studio-chip${action === chosen ? ".selected" : ""}`, {
      type: "button", text: t(action.label),
      onclick: () => { view.action[view.tab] = action.id; remember(view); renderAction(); } })));
    shownForm = buildForm(chosen, { catalog, files, readiness, owner: Boolean(catalog.owner), upload, run, allowSpeechModel });
    formBox.replaceChildren(shownForm.card);
    engineNote.hidden = view.tab !== "translate" || !engines;
    engineNote.textContent = engines ? `${t("Engines here:")} ${engines}` : "";
    if (view.tab === "translate" && !statusAsked && readiness(STATUS_OP)?.available) {
      statusAsked = true;
      run({ operation: STATUS_OP, args: {}, files: {} }).catch(() => {});
    }
  }
  function renderJobs() {
    const listed = jobs.filter((job) => job.operation !== STATUS_OP);
    const nodes = listed.map((job) => {
      const key = JSON.stringify(job.state === "running" || job.state === "waiting" ? { ...job, now: Math.floor(Date.now() / 5000) } : job);
      const known = jobNodes.get(job.id);
      if (known && known.key === key) return known.node;
      const node = jobView(job, { client, stop: stopJob, label });
      jobNodes.set(job.id, { key, node });
      return node;
    });
    jobsBox.replaceChildren(...(nodes.length ? nodes : [noJobs]));
  }
  function renderFiles() {
    const nodes = files.map((file) => {
      if (!fileNodes.has(file.id)) fileNodes.set(file.id, fileView(file, client));
      return fileNodes.get(file.id);
    });
    filesBox.replaceChildren(...(nodes.length ? nodes : [noFiles]));
  }
  function onJobs(next) {
    jobs = next;
    let voicesChanged = false;
    for (const job of next) {
      if (job.state !== "done" || seenDone.has(job.id)) continue;
      seenDone.add(job.id);
      if (job.operation === STATUS_OP) { engines = enginesLine(job.text); renderAction(); continue; }
      if (job.operation === "clone") voicesChanged = true;
      const fresh = (job.files || []).filter((file) => !files.some((known) => known.id === file.id));
      if (fresh.length) { files = [...fresh, ...files]; renderFiles(); shownForm?.refillFiles(); }
    }
    if (voicesChanged) refreshCatalog();
    renderJobs();
  }

  // ---------------------------------------------------------------- the live stream
  function start() {
    if (reader || document.hidden || active !== page || typeof fetch !== "function") return;
    const controller = new AbortController();
    reader = controller;
    follow(client, onJobs, controller.signal).catch((error) => {
      if (controller.signal.aborted || active !== page) return;
      showToast(t("The live updates stopped: {error}", { error: error.message || "" }), { error: true });
    }).finally(() => { if (reader === controller) reader = null; });
  }
  const onVisibility = () => { if (document.hidden) { reader?.abort(); reader = null; } else start(); };

  const section = (title, ...children) => el("section.media-studio-section", {}, [el("h2.media-studio-section-title", { text: title }), ...children]);
  root.replaceChildren(el("div.media-studio-inner", {}, [
    el("header.media-studio-header", {}, [
      el("button.media-studio-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.media-studio-title", { text: t("Media studio") }), tabsRow]),
    temporary ? el("p.media-studio-temporary", { text: t("Temporary: nothing made here is kept after you close the page.") }) : null,
    el("div.media-studio-columns", {}, [
      el("div.media-studio-left", {}, [chips, engineNote, formBox]),
      el("div.media-studio-right", {}, [section(t("What was made"), jobsBox), section(t("Files in this studio"), filesBox)])]),
  ]));
  page.showTab = (next) => {
    if (!TABS.some((known) => known.id === next)) return;
    addressTab(next);
    if (next === view.tab) return;
    view.tab = next;
    remember(view);
    renderTabs();
    renderAction();
  };
  renderTabs();
  renderAction();
  renderJobs();
  renderFiles();

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    reader?.abort();
    reader = null;
    document.removeEventListener("visibilitychange", onVisibility);
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    if (temporary) client.request(`/api/media-studio/temporary/${encodeURIComponent(chatId)}`, { method: "DELETE" }).catch(() => {});
    for (const closed of closers) closed();
  };
  if (!watchingChats) {
    watchingChats = true;
    appState.on("currentConversationId", () => active?.close());
  }
  document.addEventListener("visibilitychange", onVisibility);
  document.addEventListener("click", onClick, true);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  start();
  return page;
}
