// @ts-check
/**
 * The Gallery page (UNS-12; the address #/gallery): everything of the user in one place, newest first - chats, the
 * images, videos, audio and files of those chats, artifacts and indexed documents - read from where each already
 * lives (GET /api/gallery, engine/storage/gallery.py). A full view in place of the chat like the Training page; every
 * user opens their own. Its module, stylesheet (css/gallery_page.css) and translations (i18n/pages/gallery) load when
 * it first opens.
 *
 *   filters   kind chips with their counts, a name search, a period (chips or two days)
 *   tiles     day headings, lazy thumbnails, pages of 60 fetched as the end of the list nears the screen (one
 *             IntersectionObserver; "Load more" without it), each page continuing from the last one's cursor
 *   opening   a chat opens in the chat view, an artifact in its viewer, an image / video / audio in the viewer here
 *             (previous / next, Download, Open the chat), a file or a document in a new tab
 *
 * Read-only: nothing is renamed, moved or deleted here (each thing's own place keeps its controls and consents).
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, MEDIA, PERIODS, dayHeading, galleryTile, pageQuery, periodRange } from "./gallery_view.js";
import { showToast } from "./toast.js";

export const PAGE_ID = "gallery-page";
export const OPEN_CLASS = "gallery-page-open";
export const PAGE_HASH = /^#\/gallery\/?$/;
const STYLE_ID = "gallery-page-style";
const LEAVING = "#new-chat, .conversation-title, #open-artifacts, #open-training, #open-model-arena, #open-api-monitor, #open-data-builder, #open-media-studio, #open-media-audio, #open-media-translate, #open-media-video, #open-model-hub, #open-cache-cleanup, #open-team-channels, #open-metrics, #open-live-checks";
const SEARCH_DELAY_MS = 250;

let active = null;
let watchingChats = false;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/gallery_page.css", onload: resolve, onerror: resolve }));
  });
}

function container() {
  const found = document.getElementById(PAGE_ID);
  if (found) return found;
  const made = el(`section.gallery-page#${PAGE_ID}`, { "aria-label": t("Gallery") });
  (document.querySelector?.(".main") || document.body).append(made);
  return made;
}

export function closeGalleryPage() {
  active?.close();
}

/**
 * Opens the page (or keeps the one open).
 * @param {any} client @param {{onClose?: () => void, onOpenChat?: (id: string) => void, now?: () => Date}} [options]
 */
export async function openGalleryPage(client, { onClose, onOpenChat, now = () => new Date() } = {}) {
  if (active) return active;
  if (document.body.classList.contains("artifacts-page-open")) {      // its module is loaded already: no new request
    await import("./artifacts_page.js").then((m) => m.closeArtifactsPage()).catch(() => {});
  }
  const root = container();
  const page = { close: () => {}, reload: () => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("gallery")]);
  if (active !== page) return null;

  const view = { kind: "", q: "", period: "", days: { from: "", to: "" } };
  const list = { items: [], next: null, loading: false, generation: 0, lastDay: "" };
  const grid = el("div.gallery-grid", { role: "list" });
  const status = el("p.gallery-status", { role: "status" });
  const more = el("button.button.gallery-more", { type: "button", text: t("Load more"), hidden: true, onclick: () => load(false) });
  const sentinel = el("div.gallery-sentinel", { "aria-hidden": "true" });

  // ---------------------------------------------------------------- lazy work near the screen (one observer)
  const near = new Map();
  const observer = typeof IntersectionObserver === "function" ? new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const run = near.get(entry.target);
      if (entry.target !== sentinel) { near.delete(entry.target); observer?.unobserve(entry.target); }
      run?.();
    }
  }, { rootMargin: "800px 0px" }) : null;
  const watch = observer ? (node, onNear) => { near.set(node, onNear); observer.observe(node); } : null;
  if (watch) watch(sentinel, () => { if (list.next && !list.loading) load(false); });

  // ---------------------------------------------------------------- opening a thing
  const viewer = mediaViewer(client, { onChat: (id) => openChat(id), onDownload: (item) => download(item) });
  function openChat(id) {
    page.close();
    onOpenChat?.(id);
  }
  function download(item) { window.open(client.url(`${item.url}?download=true`), "_blank", "noopener"); }
  function open(item) {
    if (item.kind === "chat") return openChat(item.id);
    if (MEDIA.has(item.kind)) return viewer.show(list.items.filter((one) => MEDIA.has(one.kind)), item);
    if (item.kind === "artifact") {
      return import("./artifact_viewer.js").then((m) => m.openArtifactViewer(client, item.id, { fullscreen: true }))
        .catch((error) => showToast(error.message, { error: true }));
    }
    if (item.kind === "document") {
      return window.open(client.withToken(client.url(`/api/knowledge/open?path=${encodeURIComponent(item.path || "")}`)), "_blank", "noopener");
    }
    return window.open(client.url(item.url), "_blank", "noopener");
  }

  // ---------------------------------------------------------------- the pages of the list
  const chips = new Map();
  function showCounts(counts) {
    if (!counts) return;
    const total = Object.values(counts).reduce((sum, n) => sum + (Number(n) || 0), 0);
    for (const [id, chip] of chips) {
      const n = id ? Number(counts[id] || 0) : total;
      chip.querySelector?.(".gallery-chip-count")?.replaceChildren(document.createTextNode(String(n)));
    }
  }
  function append(items) {
    for (const item of items) {
      const day = dayHeading(item.at, now());
      if (day && day !== list.lastDay) {
        grid.append(el("h2.gallery-day", { text: day, role: "presentation" }));
        list.lastDay = day;
      }
      grid.append(galleryTile(item, client, { onOpen: open, onChat: openChat, onDownload: download, watch: watch || undefined }));
    }
  }
  async function load(fresh) {
    if (fresh) {
      list.generation += 1;
      Object.assign(list, { items: [], next: null, lastDay: "", loading: false });
      grid.replaceChildren();
    }
    if (list.loading || (!fresh && !list.next)) return;
    const generation = list.generation;
    list.loading = true;
    status.textContent = t("Loading...");
    more.hidden = true;
    const range = periodRange(view.period, view.days, now());
    try {
      const answer = await client.request(pageQuery({ kind: view.kind, q: view.q, ...range, cursor: fresh ? null : list.next }));
      if (generation !== list.generation || active !== page) return;
      list.items.push(...(answer.items || []));
      list.next = answer.next || null;
      append(answer.items || []);
      showCounts(answer.counts);
      status.textContent = list.items.length ? "" : (view.q || view.kind || view.period
        ? t("Nothing matches these filters.") : t("Nothing here yet: your chats, pictures and files will appear here."));
    } catch (error) {
      if (generation !== list.generation) return;
      status.replaceChildren(document.createTextNode(t("The gallery could not be read: {error}", { error: error.message || "" })),
        el("button.button.gallery-retry", { type: "button", text: t("Retry"), onclick: () => load(!list.items.length) }));
    } finally {
      if (generation === list.generation) list.loading = false;
    }
    more.hidden = !list.next;
    if (observer && list.next) { observer.unobserve(sentinel); observer.observe(sentinel); }   // still near: fires again
  }
  page.reload = () => load(true);

  // ---------------------------------------------------------------- filters
  for (const kind of KINDS) {
    const chip = el("button.gallery-chip", { type: "button", "aria-pressed": String(kind.id === view.kind), onclick: () => {
      view.kind = kind.id;
      for (const [id, other] of chips) other.setAttribute("aria-pressed", String(id === view.kind));
      load(true);
    } }, [el("span", { text: t(kind.label) }), el("span.gallery-chip-count")]);
    chips.set(kind.id, chip);
  }
  let typing = null;
  const search = el("input.gallery-search-input", { type: "search", placeholder: t("Search by name"), "aria-label": t("Search by name"),
    oninput: () => { clearTimeout(typing); typing = setTimeout(() => { view.q = search.value; load(true); }, SEARCH_DELAY_MS); } });
  const fromDay = el("input.gallery-day-input", { type: "date", "aria-label": t("From"), onchange: () => { view.days.from = fromDay.value; load(true); } });
  const toDay = el("input.gallery-day-input", { type: "date", "aria-label": t("To"), onchange: () => { view.days.to = toDay.value; load(true); } });
  const custom = el("span.gallery-days", { hidden: true }, [fromDay, el("span", { text: "–", "aria-hidden": "true" }), toDay]);
  const period = el("select.gallery-period", { "aria-label": t("Period"), onchange: () => {
    view.period = period.value;
    custom.hidden = view.period !== "custom";
    load(true);
  } }, PERIODS.map((one) => el("option", { value: one.id, text: t(one.label) })));

  root.replaceChildren(el("div.gallery-inner", {}, [
    el("header.gallery-header", {}, [
      el("button.gallery-sidebar-button", { type: "button", title: t("Open sidebar"), "aria-label": t("Open sidebar"),
        onclick: () => document.getElementById("sidebar-open")?.click(), text: "≡" }),
      el("div.gallery-heading", {}, [el("h1.gallery-title", { text: t("Gallery") }),
        el("p.gallery-subtitle", { text: t("Your chats, pictures, videos, sounds and files in one place, newest first.") })]),
    ]),
    el("div.gallery-tools", {}, [
      el("label.gallery-search", {}, [icon(LUCIDE.search), search]), period, custom]),
    el("div.gallery-chips", { role: "group", "aria-label": t("Kind") }, [...chips.values()]),
    grid, status, more, sentinel,
    viewer.node,
  ]));

  const onClick = (event) => { if (event.target?.closest?.(LEAVING)) page.close(); };
  const onHash = () => { if (!PAGE_HASH.test(location.hash)) page.close(); };
  const onKey = (event) => viewer.key(event);
  page.close = () => {
    if (active !== page) return;
    active = null;
    list.generation += 1;
    clearTimeout(typing);
    observer?.disconnect();
    near.clear();
    document.removeEventListener("click", onClick, true);
    document.removeEventListener("keydown", onKey);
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
  document.addEventListener("click", onClick, true);
  document.addEventListener("keydown", onKey);
  window.addEventListener("hashchange", onHash);
  root.hidden = false;
  document.body.classList.add(OPEN_CLASS);
  await load(true);
  return page;
}

/**
 * The viewer of the images, videos and sounds: one at a time over the page, previous / next among those listed,
 * Download and Open the chat; Escape closes it, the arrows move.
 * @param {any} client @param {{onChat: (id: string) => void, onDownload: (item: any) => void}} handlers
 */
function mediaViewer(client, { onChat, onDownload }) {
  let items = [];
  let index = -1;
  const stage = el("div.gallery-viewer-stage");
  const name = el("p.gallery-viewer-name");
  const chat = el("button.button", { type: "button", text: t("Open the chat"), onclick: () => { const item = items[index]; hide(); if (item?.chat_id) onChat(item.chat_id); } });
  const node = el("div.gallery-viewer", { role: "dialog", "aria-modal": "true", "aria-label": t("Viewer"), hidden: true }, [
    el("div.gallery-viewer-bar", {}, [name,
      el("button.button", { type: "button", text: t("Download"), onclick: () => items[index] && onDownload(items[index]) }), chat,
      el("button.gallery-viewer-close", { type: "button", title: t("Close"), "aria-label": t("Close"), onclick: () => hide() }, [icon(LUCIDE.x)])]),
    el("button.gallery-viewer-step.previous", { type: "button", title: t("Previous"), "aria-label": t("Previous"), onclick: () => step(-1) }, [icon(LUCIDE.chevronLeft)]),
    stage,
    el("button.gallery-viewer-step.next", { type: "button", title: t("Next"), "aria-label": t("Next"), onclick: () => step(1) }, [icon(LUCIDE.chevronRight)]),
  ]);
  function render() {
    const item = items[index];
    if (!item) return hide();
    const source = client.url(item.kind === "image" ? item.thumb || item.url : item.url);
    stage.replaceChildren(item.kind === "image" ? el("img.gallery-viewer-image", { src: source, alt: item.name })
      // no autoplay (UI audit 27/11): a sound or a video starts when asked, with its own controls
      : el(item.kind === "video" ? "video.gallery-viewer-video" : "audio.gallery-viewer-audio", { src: source, controls: true }));
    name.textContent = item.name;
    chat.hidden = !item.chat_id;
  }
  function step(delta) {
    if (!items.length) return;
    index = (index + delta + items.length) % items.length;
    render();
  }
  let opener = null;                              // the focus goes back where it was when the viewer closes
  function hide() {
    if (node.hidden) return;
    node.hidden = true;
    stage.replaceChildren();                      // a playing video or sound stops
    index = -1;
    if (opener?.isConnected) opener.focus();
    opener = null;
  }
  return {
    node,
    show(list, item) {
      if (node.hidden) opener = document.activeElement;
      items = list; index = Math.max(0, list.indexOf(item)); node.hidden = false; render();
      node.querySelector(".gallery-viewer-close")?.focus();          // the focus inside the modal viewer
    },
    key(event) {
      if (node.hidden) return;
      if (event.key === "Tab") {                                     // Tab stays inside the viewer
        const stops = [...node.querySelectorAll("button:not([hidden]), video, audio")];
        const at = stops.indexOf(document.activeElement);
        event.preventDefault();
        stops[(at + (event.shiftKey ? -1 : 1) + stops.length) % stops.length]?.focus();
      } else if (event.key === "Escape") { event.preventDefault(); hide(); }
      else if (event.key === "ArrowLeft") step(-1);
      else if (event.key === "ArrowRight") step(1);
    },
  };
}
