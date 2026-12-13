// @ts-check
/**
 * The cards of the artifacts page (artifacts_page.js): a 16:10 tile with a LIVE miniature of the page, the title and
 * one muted line under it, a pin marker, a "…" menu on hover.
 *
 *   artifactTile(item, options)   one card (a stored artifact or a shipped example)
 *   PreviewPool                   the live miniatures: a frame is made only when its tile comes into view
 *                                 (IntersectionObserver) and at most MAX_LIVE_PREVIEWS run at once; past that, a frame
 *                                 scrolled out of view is dropped for the new one (a React page loads ~3 MB of
 *                                 libraries, so nothing loads before it is seen)
 *   arrangeArtifacts(items, sort) the pinned ones first, then by the chosen sort
 *
 * A miniature is the same sandboxed frame as the panel's (sandbox="allow-scripts", never allow-same-origin, the
 * page's own address with the owner's signed key, never the session token), drawn at three times the tile's size and
 * scaled down, inert (no pointer, no focus, hidden from assistive technology). Until it loads, the kind's icon shows.
 */

import { mark, t, currentLocale } from "../i18n/index.js";
import { titleOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, kindOf, relativeTime, shortDate } from "./artifacts_api.js";
import { themedSrc } from "./artifact_theme.js";

export const MAX_LIVE_PREVIEWS = 12;
export const PREVIEW_SANDBOX = "allow-scripts";
export const SORTS = [["updated", mark("Recently updated")], ["created", mark("Recently created")], ["title", mark("Title (A-Z)")]];

const time = (iso) => { const value = Date.parse(iso || ""); return Number.isNaN(value) ? 0 : value; };

/** The records in the order of the page: the pinned ones first, then by the chosen sort. */
export function arrangeArtifacts(items, sort = "updated") {
  const compare = {
    updated: (a, b) => time(b.updated_at) - time(a.updated_at),
    created: (a, b) => time(b.created_at) - time(a.created_at),
    title: (a, b) => String(a.title || "").localeCompare(String(b.title || ""), undefined, { sensitivity: "base" }),
  }[sort] || ((a, b) => time(b.updated_at) - time(a.updated_at));
  return [...items].sort((a, b) => (Number(Boolean(b.pinned)) - Number(Boolean(a.pinned))) || compare(a, b));
}

/** The inert, scaled-down frame of a miniature (light or dark as the interface is, artifact_theme.js). */
export function previewFrame(src, onLoad = () => {}) {
  return el("iframe.artifact-thumb-frame", {
    src: themedSrc(src), sandbox: PREVIEW_SANDBOX, referrerpolicy: "no-referrer", tabindex: "-1", "aria-hidden": "true",
    loading: "lazy", scrolling: "no", title: "", onload: onLoad,
  });
}

/** The live miniatures of one grid: made when seen, at most `max` at once. */
export class PreviewPool {
  constructor(max = MAX_LIVE_PREVIEWS) {
    this.max = max;
    this.live = new Map();          // slot -> frame, the oldest first
    this.visible = new Set();
    this.sources = new Map();
    this.observer = typeof IntersectionObserver === "function"
      ? new IntersectionObserver((entries) => entries.forEach((entry) => this.seen(entry.target, entry.isIntersecting)),
        { rootMargin: "160px 0px" })
      : null;
  }

  /** Starts watching a tile's preview slot; without IntersectionObserver it counts as seen at once. */
  watch(slot, src) {
    if (!src) return;
    this.sources.set(slot, src);
    if (this.observer) this.observer.observe(slot);
    else this.seen(slot, true);
  }

  seen(slot, visible) {
    if (!this.sources.has(slot)) return;
    if (!visible) { this.visible.delete(slot); this.fill(); return; }
    this.visible.add(slot);
    this.start(slot);
  }

  /** A frame for a visible slot, when there is room (or a frame out of view to give up). */
  start(slot) {
    if (this.live.has(slot)) return;
    if (this.live.size >= this.max) {
      const spare = [...this.live.keys()].find((other) => !this.visible.has(other));
      if (!spare) return;                           // every live one is on screen: this one keeps its icon
      this.drop(spare);
    }
    const frame = previewFrame(this.sources.get(slot), () => slot.classList.add("loaded"));
    slot.append(frame);
    this.live.set(slot, frame);
  }

  /** Visible slots still waiting for a frame get one when room frees up. */
  fill() {
    for (const slot of this.visible) if (!this.live.has(slot)) this.start(slot);
  }

  drop(slot) {
    this.live.get(slot)?.remove();
    this.live.delete(slot);
    slot.classList.remove("loaded");
  }

  /** Every frame removed and nothing watched (the grid is drawn again or the page closes). */
  reset() {
    for (const slot of [...this.live.keys()]) this.drop(slot);
    this.observer?.disconnect();
    this.visible.clear();
    this.sources.clear();
  }
}

/**
 * One card.
 * @param {any} item a list row ({id, title, kind, updated_at, pinned, frame_url}) or an example ({name, ...})
 * @param {{onOpen: (item: any) => void, onMenu?: (item: any, anchor: any) => void, pool?: PreviewPool,
 *   src?: string, subtitle?: string}} options src: the miniature's address; subtitle: the muted line (default "Edited …")
 */
export function artifactTile(item, { onOpen, onMenu, pool, src = "", subtitle = "" }) {
  const kindName = kindOf(item);
  const kind = KINDS[kindName];
  const title = titleOf(item);
  const edited = relativeTime(item.updated_at, currentLocale());
  const line = subtitle || (edited ? t("Edited {when}", { when: edited }) : t(kind.label));
  const preview = el("span.artifact-thumb", { "aria-hidden": "true" }, [el("span.artifact-thumb-kind", {}, [icon(kind.icon)])]);
  const more = onMenu ? el("button.artifact-tile-more", {
    type: "button", title: t("More actions"), "aria-label": t("More actions"), "aria-haspopup": "menu",
    onclick: (event) => { event.stopPropagation(); onMenu(item, event.currentTarget || more); },
  }, [icon(LUCIDE.ellipsis)]) : null;
  const tile = el(`article.artifact-tile${item.pinned ? ".pinned" : ""}`, {
    role: "listitem", "data-artifact-id": item.id || item.name, "data-kind": kindName,
  }, [
    el("button.artifact-tile-open", { type: "button", onclick: () => onOpen(item), "aria-label": t("Open {title}", { title }) }, [preview]),
    el("div.artifact-tile-text", {}, [
      el("div.artifact-tile-heading", {}, [
        el("strong.artifact-tile-title", { text: title, title }),
        item.pinned ? el("span.artifact-tile-pinned", { title: t("Pinned"), "aria-label": t("Pinned") }, [icon(LUCIDE.pin)]) : null,
        more,
      ]),
      el("span.artifact-tile-meta", { text: line,
        title: !subtitle && item.updated_at ? t("Updated {date}", { date: shortDate(item.updated_at, currentLocale()) }) : line }),
    ]),
  ]);
  pool?.watch(preview, src);
  return tile;
}
