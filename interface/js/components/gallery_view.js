// @ts-check
/**
 * The Gallery's pure parts (UNS-12; the page is gallery_page.js): the filters, the request of a page, the periods,
 * the day headings and one tile. No request and no global state here, so the tests run them alone.
 *
 *   KINDS          the kind chips, in order ("" = everything)
 *   pageQuery      the query string of GET /api/gallery (engine/api/routes/files/gallery.py)
 *   periodRange    a period chip or two typed days as the [from, to) instants of the user's own days
 *   dayHeading     "Today", "Yesterday" or the day, for the headings between the tiles
 *   galleryTile    a tile: a lazy thumbnail (images; a video's first frame only once it is near the screen) or the
 *                  kind's icon, the name, where it comes from and its own small actions
 */

import { mark, t } from "../i18n/index.js";
import { nounOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";

export const KINDS = [
  { id: "", label: mark("Everything") }, { id: "chat", label: mark("Chats") }, { id: "image", label: mark("Images") },
  { id: "video", label: mark("Videos") }, { id: "audio", label: mark("Audio") }, { id: "file", label: mark("Files") },
  { id: "artifact", label: mark("Applices") }, { id: "document", label: mark("Documents") },
];
export const PERIODS = [
  { id: "", label: mark("Any time") }, { id: "today", label: mark("Today") }, { id: "week", label: mark("Last 7 days") },
  { id: "month", label: mark("Last 30 days") }, { id: "year", label: mark("Last 12 months") },
  { id: "custom", label: mark("Between two days") },
];
export const MEDIA = new Set(["image", "video", "audio"]);
const KIND_ICONS = { chat: "messageSquare", image: "camera", video: "video", audio: "audioLines", file: "fileText",
  artifact: "layoutGrid", document: "bookOpen" };
const DAY_MS = 86400000;

/** @param {{kind?: string, q?: string, from?: string, to?: string, cursor?: string|null, limit?: number}} view */
export function pageQuery({ kind = "", q = "", from = "", to = "", cursor = null, limit = 60 } = {}) {
  const params = new URLSearchParams();
  if (kind) params.set("kind", kind);
  if (q.trim()) params.set("q", q.trim());
  if (from) params.set("from", from);
  if (to) params.set("to", to);
  if (cursor) params.set("cursor", cursor);
  params.set("limit", String(limit));
  return `/api/gallery?${params}`;
}

/** The local midnight of a day ("2026-11-24" or a Date) as an ISO instant. */
function startOfDay(day) {
  const date = typeof day === "string" ? new Date(`${day}T00:00:00`) : new Date(day.getFullYear(), day.getMonth(), day.getDate());
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

/**
 * [from, to) of a period chip ("" = any time) or of two typed days (custom: both inclusive, either may be empty).
 * @param {string} period @param {{from?: string, to?: string}} days @param {Date} [now]
 */
export function periodRange(period, days = {}, now = new Date()) {
  if (period === "custom") {
    const after = days.to ? new Date(`${days.to}T00:00:00`) : null;
    if (after) after.setDate(after.getDate() + 1);
    return { from: days.from ? startOfDay(days.from) : "", to: after && !Number.isNaN(after.getTime()) ? after.toISOString() : "" };
  }
  const back = { today: 0, week: 6, month: 29, year: 364 }[period];
  if (back === undefined) return { from: "", to: "" };
  const first = new Date(now.getFullYear(), now.getMonth(), now.getDate() - back);
  return { from: first.toISOString(), to: "" };
}

/** @param {string} at an ISO instant @param {Date} [now] */
export function dayHeading(at, now = new Date()) {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return "";
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
    - new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()) / DAY_MS);
  if (days === 0) return t("Today");
  if (days === 1) return t("Yesterday");
  const sameYear = date.getFullYear() === now.getFullYear();
  return date.toLocaleDateString(undefined, { weekday: days < 7 ? "long" : undefined, day: "numeric", month: "long",
    year: sameYear ? undefined : "numeric" });
}

/** The line under a tile's name: where it comes from. */
export function tileSource(item) {
  if (item.kind === "chat") return item.archived ? t("Archived chat") : t("Chat");
  if (item.kind === "artifact") return nounOf(item.detail);
  if (item.kind === "document") return t("Indexed document");
  const made = item.origin === "upload" ? t("Uploaded") : item.origin === "web" ? t("From the web") : t("Made here");
  return item.chat_title ? t("{origin} · in {chat}", { origin: made, chat: item.chat_title }) : made;
}

function preview(item, client, watch) {
  if (item.thumb) {
    const image = el("img.gallery-thumb-image", { alt: "", loading: "lazy", decoding: "async", src: client.url(item.thumb) });
    image.addEventListener("error", () => image.replaceWith(icon(LUCIDE[KIND_ICONS[item.kind]])));
    return image;
  }
  if (item.kind === "video" && watch) {
    const video = el("video.gallery-thumb-video", { muted: true, preload: "none", playsInline: true, "aria-hidden": "true" });
    watch(video, () => { video.preload = "metadata"; video.src = `${client.url(item.url)}#t=0.5`; });
    return video;
  }
  return icon(LUCIDE[KIND_ICONS[item.kind]] || LUCIDE.file);
}

/**
 * @param {any} item a GalleryItem @param {any} client
 * @param {{onOpen: (item: any) => void, onChat?: (id: string) => void, onDownload?: (item: any) => void,
 *          watch?: (node: any, onNear: () => void) => void}} handlers
 */
export function galleryTile(item, client, { onOpen, onChat, onDownload, watch }) {
  const actions = [];
  if (item.chat_id && item.kind !== "chat" && onChat) {
    actions.push(el("button.gallery-tile-action", { type: "button", title: t("Open the chat"), "aria-label": t("Open the chat"),
      onclick: () => onChat(item.chat_id) }, [icon(LUCIDE.messageSquare)]));
  }
  if (item.url && onDownload) {
    actions.push(el("button.gallery-tile-action", { type: "button", title: t("Download"), "aria-label": t("Download"),
      onclick: () => onDownload(item) }, [icon(LUCIDE.download)]));
  }
  const badges = [item.pinned ? el("span.gallery-badge", { title: t("Pinned"), "aria-label": t("Pinned") }, [icon(LUCIDE.pin)]) : null,
    item.archived ? el("span.gallery-badge", { title: t("Archived"), "aria-label": t("Archived") }, [icon(LUCIDE.archive)]) : null];
  return el(`article.gallery-tile.kind-${item.kind}`, { "data-id": item.id }, [
    el("button.gallery-tile-open", { type: "button", title: item.name, onclick: () => onOpen(item) }, [
      el("span.gallery-thumb", {}, [preview(item, client, watch), ...badges]),
      el("span.gallery-tile-name", { text: item.name || t("Untitled") }),
      el("span.gallery-tile-source", { text: tileSource(item) }),
    ]),
    actions.length ? el("div.gallery-tile-actions", {}, actions) : null,
  ]);
}
