// @ts-check
/**
 * The Model Hub page (UNS-9 / UNS-23; the address #/model-hub): models and datasets of Hugging Face, the models this
 * computer trained and the ones already in its models folder, a full view in place of the chat. Owner only. Its
 * module, stylesheet (css/model_hub_page.css) and translations (i18n/pages/model_hub) load when it first opens.
 *
 *   Search            kind, words, order, GGUF only: nothing is asked of huggingface.co before Search is pressed
 *                     (the note says so); a result opens the repository (model_hub_view.js): the quantisations with
 *                     the memory estimate for this computer and other GPUs, every file with its own Download
 *   Fine-tuned        the training runs' adapters and exports (model_hub_local.js)
 *   On this computer  the models folder, the file scan, the approvals of a model's own code
 *   Downloads         the transfers (model_hub_downloads.js): each one after the consent dialog of its file
 *
 * Updates: GET /api/model-hub/downloads when the page opens; the engine's stream (Server-Sent Events, throttled) only
 * while a transfer is queued or running and the page is visible: no polling, nothing open while idle.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import "../utils/sse_stream.js";
import { followJobs, hubApi } from "./model_hub_api.js";
import { download, jobsView } from "./model_hub_downloads.js";
import { fineTunedView, localView } from "./model_hub_local.js";
import { repoView, resultList } from "./model_hub_view.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "model-hub-page";
export const OPEN_CLASS = "model-hub-page-open";
export const PAGE_HASH = /^#\/model-hub\/?$/;
const STYLE_ID = "model-hub-page-style";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-api-monitor, #open-data-builder, #open-gallery, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/model_hub_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.model-hub-page#${PAGE_ID}`, { "aria-label": t("Model Hub") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

export function closeModelHubPage() {
  active?.close();
}

const busy = (snapshot) => Boolean(snapshot && (snapshot.running || snapshot.queued));

/**
 * Opens the page (or keeps the one open). follow: the downloads' stream reader; ask: the consent dialog (tests).
 * @param {any} client @param {{onClose?: () => void, follow?: typeof followJobs, ask?: any}} [options]
 */
export async function openModelHubPage(client, { onClose, follow = followJobs, ask } = {}) {
  if (active) return active;
  const root = container();
  const page = { close: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("model_hub")]);
  let overview, jobs;
  try { [overview, jobs] = await Promise.all([hubApi.overview(client), hubApi.jobs(client)]); } catch (error) {
    active = null;
    showToast(error.message, { error: true });
    return null;
  }
  const state = { kind: "model", results: [], next: "", query: null, repo: null, view: null, selected: "", tab: "search" };
  let reader = null;

  // ---------------------------------------------------------------- downloads
  const jobsBox = el("div.model-hub-jobs-box");
  const renderJobs = () => jobsBox.replaceChildren(jobsView(jobs, async (job) => {
    try { await hubApi.stop(client, job.id); } catch (error) { showToast(error.message, { error: true }); }
  }));
  function followStop() { reader?.abort(); reader = null; }
  function followStart() {
    if (reader || document.hidden || active !== page || typeof fetch !== "function") return;
    const controller = new AbortController();
    reader = controller;
    follow(client, (next) => {
      jobs = next; renderJobs();
      if (!busy(next)) followStop();
    }, controller.signal).catch((error) => {
      if (!controller.signal.aborted && active === page) showToast(t("Download updates stopped: {error}", { error: error.message || "" }), { error: true });
    }).finally(() => { if (reader === controller) reader = null; });
  }
  const onVisibility = () => { if (document.hidden) followStop(); else if (busy(jobs)) followStart(); };
  const fetchFile = async (file) => {
    const job = await download(client, state.repo, state.kind, file, ask);
    if (job) { jobs = { ...jobs, jobs: [job, ...(jobs.jobs || [])], queued: (jobs.queued || 0) + 1 }; renderJobs(); followStart(); }
  };

  // ---------------------------------------------------------------- search and a repository
  const body = el("div.model-hub-body");
  const query = el("input.model-hub-input", { type: "search", placeholder: t("Search models or datasets"), "aria-label": t("Search words") });
  const kind = el("select.model-hub-select", { "aria-label": t("Kind") }, [el("option", { value: "model", text: t("Models") }), el("option", { value: "dataset", text: t("Datasets") })]);
  const sort = el("select.model-hub-select", { "aria-label": t("Order") }, [["trending", t("Trending")], ["downloads", t("Most downloaded")],
    ["likes", t("Most liked")], ["recent", t("Recently updated")]].map(([value, text]) => el("option", { value, text })));
  const ggufOnly = el("input", { type: "checkbox" });
  const showRepo = () => {
    body.replaceChildren(el("button.button.small", { type: "button", text: t("Back to the results"), onclick: showResults }),
      repoView(state.view, state.selected, {
        hubToken: Boolean(overview.token),                 // UNS-D1: on and a token stored (off: false)
        onSelect: (label) => { state.selected = label; showRepo(); },
        onDownload: fetchFile,
        onHeader: async (file) => {
          try { state.view = await hubApi.header(client, state.repo, file); showRepo(); } catch (error) { showToast(error.message, { error: true }); }
        },
        onReadme: async () => {
          try {
            const { text } = await hubApi.readme(client, state.repo, state.kind);
            body.append(el("pre.model-hub-readme", { text: text || t("This repository has no model card.") }));
          } catch (error) { showToast(error.message, { error: true }); }
        },
      }));
  };
  const openRepo = async (row) => {
    state.repo = row.id; state.kind = row.kind || "model"; state.selected = "";
    body.replaceChildren(el("p.model-hub-empty", { text: t("Asking huggingface.co about {repo}…", { repo: row.id }) }));
    try { state.view = await hubApi.repo(client, row.id, state.kind); showRepo(); } catch (error) {
      showToast(error.message, { error: true }); showResults();
    }
  };
  function showResults() {
    if (state.query === null) {
      body.replaceChildren(el("p.model-hub-empty", { text: t("Type words and press Search, or open a repository by its id (owner/name).") }));
      return;
    }
    body.replaceChildren(resultList(state.results, openRepo),
      state.next ? el("button.button", { type: "button", text: t("More results"), onclick: () => runSearch(true) }) : "");
  }
  async function runSearch(more = false) {
    const words = query.value.trim();
    state.kind = kind.value;
    try {
      const answer = await hubApi.search(client, { query: words, kind: kind.value, sort: sort.value, gguf_only: Boolean(ggufOnly.checked),
        cursor: more ? state.next : "" });
      state.query = words;
      state.results = more ? [...state.results, ...answer.results] : answer.results;
      state.next = answer.next || "";
      showResults();
    } catch (error) { showToast(error.message, { error: true }); }
  }
  const searchForm = el("form.model-hub-row", { onsubmit: (event) => {
    event.preventDefault();
    const words = query.value.trim();
    if (/^[\w.-]+\/[\w.-]+$/.test(words)) openRepo({ id: words, kind: kind.value }); else runSearch(false);
  } }, [kind, query, sort, el("label.model-hub-check", {}, [ggufOnly, t("GGUF only")]), el("button.button.primary", { type: "submit", text: t("Search") })]);

  // ---------------------------------------------------------------- the tabs
  const panels = {
    search: el("div.model-hub-panel", {}, [
      el("p.model-hub-note", { text: t("Search asks huggingface.co and sends the words you type. Nothing is asked before you press Search, and no token is sent.") }),
      overview.network_blocked ? el("p.model-hub-warning", { text: t("The red WEB button blocks the Internet: searches and downloads are refused until you press it again.") }) : "",
      searchForm, body]),
    finetuned: el("div.model-hub-panel"),
    local: el("div.model-hub-panel"),
    downloads: el("div.model-hub-panel", {}, [el("p.model-hub-note", { text: t("Downloads go to {folder}, one folder per model; datasets to {datasets}.", {
      folder: overview.models_dir, datasets: overview.datasets_dir }) }), jobsBox]),
  };
  const labels = { search: t("Search"), finetuned: t("Fine-tuned"), local: t("On this computer"), downloads: t("Downloads") };
  const tabs = Object.keys(panels).map((name) => el(`button.model-hub-tab${name === "search" ? ".selected" : ""}`, { type: "button", role: "tab",
    "aria-selected": String(name === "search"), text: labels[name], onclick: () => choose(name) }));
  function choose(name) {
    state.tab = name;
    tabs.forEach((tab, index) => { const on = Object.keys(panels)[index] === name; tab.classList.toggle("selected", on); tab.setAttribute("aria-selected", String(on)); });
    for (const [key, panel] of Object.entries(panels)) panel.hidden = key !== name;
    if (name === "finetuned") panels.finetuned.replaceChildren(fineTunedView(client));
    if (name === "local") panels.local.replaceChildren(localView(client));
  }
  root.replaceChildren(el("div.model-hub-inner", {}, [
    el("header.model-hub-header", {}, [
      el("button.model-hub-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("h1.model-hub-title", { text: t("Model Hub") })]),
    el("div.model-hub-tabs", { role: "tablist" }, tabs), ...Object.values(panels)]));
  choose("search");
  showResults();
  renderJobs();

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  page.close = () => {
    if (active !== page) return;
    active = null;
    followStop();
    document.removeEventListener("visibilitychange", onVisibility);
    document.removeEventListener("click", onClick, true);
    window.removeEventListener("hashchange", onHash);
    document.body.classList.remove(OPEN_CLASS);
    root.hidden = true;
    root.replaceChildren();
    onClose?.();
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
  if (busy(jobs)) followStart();
  /** @type {any} */ (page).search = runSearch;
  return page;
}
