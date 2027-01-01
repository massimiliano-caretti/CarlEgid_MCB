// @ts-check
/**
 * PC-4.4: the admin panel (the address #/admin, More > System > Admin panel, or Settings > Users and network). The
 * owner / administrator only; a full-screen layer over the chat, with the dialogs above it.
 *
 *   the cards   people (and how many disabled / administrators), active today, groups, quota refusals today and the
 *               last administrator actions: each opens its tab (GET /api/admin/overview)
 *   the tabs    People, Groups, Quotas, Collections, Usage, Audit log: each tab's module loads the first time it is
 *               shown (admin_people.js, the FEAT-19 groups' editor user_groups_section.js as it is, admin_quotas.js,
 *               admin_collections.js, admin_usage.js, admin_audit.js); the address follows the tab (#/admin/quotas)
 *   the keys    the tabs are a real tablist (arrows, Home / End); Esc closes the panel when no dialog is over it;
 *               Tab stays inside it. Nothing moves under reduced motion (css/admin_panel.css, utils/motion.js)
 * Its strings live in the "admin" page catalog and its look in css/admin_panel.css, both fetched on first opening.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { motionReduced } from "../utils/motion.js";
import { compactNumber, timeAgo } from "./admin_table.js";
import { dialogLayer, focusableElements } from "./dialog.js";
import { showToast } from "./toast.js";

const STYLE_ID = "admin-panel-style";
const HASH = /^#\/admin(?:\/([a-z]+))?\/?$/;
const TABS = [
  { id: "people", load: () => import("./admin_people.js").then((m) => m.renderPeople) },
  { id: "groups", load: () => import("./user_groups_section.js").then((m) => m.renderUserGroups) },
  { id: "quotas", load: () => import("./admin_quotas.js").then((m) => m.renderQuotas) },
  { id: "collections", load: () => import("./admin_collections.js").then((m) => m.renderCollections) },
  { id: "usage", load: () => import("./admin_usage.js").then((m) => m.renderUsage) },
  { id: "audit", load: () => import("./admin_audit.js").then((m) => m.renderAudit) },
];
// the tab names through t() so the extractor collects them
const TAB_NAMES = { people: t("People"), groups: t("Groups"), quotas: t("Quotas"), collections: t("Collections"),
  usage: t("Usage"), audit: t("Audit log") };

/** @type {any} */
let active = null;

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return Promise.resolve();
  return new Promise((resolve) => {
    document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/admin_panel.css", onload: resolve,
      onerror: resolve }));
  });
}

/** A number that counts up to its value (at once under reduced motion). @param {HTMLElement} node @param {number} to */
function countUp(node, to) {
  if (motionReduced() || !to || to > 100_000) { node.textContent = compactNumber(to); return; }
  const started = performance.now(), duration = 520;
  const step = (/** @type {number} */ now) => {
    const share = Math.min(1, (now - started) / duration);
    node.textContent = compactNumber(Math.round(to * (1 - (1 - share) ** 3)));
    if (share < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

const ACTION_NAMES = { role: t("role changed"), disable: t("account disabled"), enable: t("account enabled"),
  quota: t("quota changed"), quota_settings: t("quota settings"), group_create: t("group created"),
  group_change: t("group changed"), group_delete: t("group deleted"), account_create: t("account created"),
  account_delete: t("account deleted") };

/** @param {any} overview @param {(tab: string, filter?: any) => void} show */
function cards(overview, show) {
  /** @param {string} tone @param {string} title @param {number} value @param {string} detail @param {string} tab */
  const card = (tone, title, value, detail, tab, filter = undefined) => {
    const number = el("strong.ad-card-value", { text: "0" });
    countUp(number, value);
    return el(`button.ad-card.${tone}`, { type: "button", onclick: () => show(tab, filter),
      "aria-label": `${title}: ${value}. ${detail}` }, [el("span.ad-card-title", { text: title }), number,
      el("span.ad-card-detail", { text: detail })]);
  };
  const recent = overview.recent_actions || [];
  const actions = el("button.ad-card.ad-card-wide.neutral", { type: "button",
    onclick: () => show("audit", { text: "admin:" }) }, [
    el("span.ad-card-title", { text: t("Recent admin actions") }),
    recent.length ? el("ul.ad-recent", {}, recent.slice(0, 4).map((/** @type {any} */ row) => el("li", {}, [
      el("span.ad-recent-what", { text: ACTION_NAMES[/** @type {keyof ACTION_NAMES} */ (row.action)] || row.action }),
      el("span.ad-recent-summary", { text: row.summary || "" }),
      el("time.ad-recent-when", { datetime: row.created_at, text: timeAgo(row.created_at) }),
    ]))) : el("span.ad-card-detail", { text: t("None yet: every change made here is written in the audit log.") }),
  ]);
  return el("div.ad-cards", {}, [
    card("accent", t("People"), overview.people, t("{disabled} disabled · {admins} administrators",
      { disabled: overview.disabled, admins: overview.admins }), "people"),
    card("success", t("Active today"), overview.active_today, t("since midnight"), "usage"),
    card("neutral", t("Groups"), overview.groups, t("what each may use"), "groups"),
    card(overview.quota_hits_today ? "warning" : "neutral", t("Quota refusals today"), overview.quota_hits_today,
      overview.quotas_enabled ? t("quotas are on") : t("quotas are off: nobody is limited"), "quotas"),
    actions,
  ]);
}

export function closeAdminPanel() {
  active?.close();
}

/**
 * Opens the panel (or keeps the one open), on the tab of the address.
 * @param {any} client
 * @param {{onClose?: () => void}} [options]
 */
export async function openAdminPanel(client, { onClose } = {}) {
  if (active) return active;
  const page = { close: () => {}, show: (/** @type {string} */ _tab) => {} };
  active = page;
  await Promise.all([loadStyle(), loadPageCatalog("admin")]);
  let overview;
  try { overview = await client.request("/api/admin/overview"); } catch (error) {
    active = null;
    showToast(/** @type {Error} */ (error).message, { error: true });
    return null;
  }
  const previous = /** @type {HTMLElement | null} */ (document.activeElement);
  const tabList = el("div.ad-tabs", { role: "tablist", "aria-label": t("Admin panel sections") });
  const panels = el("div.ad-panels");
  const cardBox = el("div.ad-cards-box", {}, [cards(overview, (tab, filter) => show(tab, filter))]);
  const closeButton = el("button.icon-button.ad-close", { type: "button", title: t("Close"), "aria-label": t("Close"),
    html: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>' });
  const root = el("section.admin-panel", { role: "dialog", "aria-modal": "true", "aria-labelledby": "ad-title" }, [
    el("header.ad-head", {}, [
      el("div.ad-title", {}, [el("h1#ad-title", { text: t("Admin panel") }),
        el("p.muted", {
          text: t("People, groups, quotas, shared collections, usage and the audit log, in one place.") })]),
      closeButton]),
    cardBox, tabList, panels]);
  /** @type {Map<string, {tab: HTMLElement, panel: HTMLElement, ready: Promise<any> | null, api: any}>} */
  const parts = new Map();
  for (const [index, spec] of TABS.entries()) {
    const tab = el("button.ad-tab", { type: "button", role: "tab", id: `ad-tab-${spec.id}`, "aria-selected": "false",
      "aria-controls": `ad-panel-${spec.id}`, tabindex: "-1", text: TAB_NAMES[/** @type {keyof TAB_NAMES} */ (spec.id)],
      onclick: () => show(spec.id) });
    tab.addEventListener("keydown", (event) => {
      const moves = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: TABS.length - 1 };
      const target = moves[/** @type {keyof moves} */ (event.key)];
      if (target === undefined) return;
      event.preventDefault();
      const next = TABS[(target + TABS.length) % TABS.length];
      show(next.id);
      parts.get(next.id)?.tab.focus();
    });
    const panel = el("div.ad-panel", { role: "tabpanel", id: `ad-panel-${spec.id}`, "aria-labelledby": tab.id,
      tabindex: "0", hidden: true });
    parts.set(spec.id, { tab, panel, ready: null, api: null });
    tabList.append(tab);
    panels.append(panel);
  }

  /** @param {string} id @param {any} [filter] */
  function show(id, filter = undefined) {
    const chosen = parts.has(id) ? id : "people";
    for (const [key, part] of parts) {
      const on = key === chosen;
      part.tab.setAttribute("aria-selected", String(on));
      part.tab.tabIndex = on ? 0 : -1;
      part.panel.hidden = !on;
    }
    const address = `#/admin/${chosen}`;
    if (location.hash !== address) history.replaceState(null, "", `${location.pathname}${location.search}${address}`);
    const part = /** @type {any} */ (parts.get(chosen));
    if (!part.ready) {
      part.panel.append(el("p.muted.ad-loading", { text: t("Loading...") }));
      const spec = /** @type {any} */ (TABS.find((item) => item.id === chosen));
      part.ready = spec.load().then(async (/** @type {any} */ render) => {
        const box = el("div.ad-panel-body");
        part.api = await render(box, client, { refresh: refreshCards, filter });
        part.panel.replaceChildren(box);
        return part.api;
      }).catch((/** @type {Error} */ error) => {
        part.ready = null;
        part.panel.replaceChildren(el("p.error-box", { text: error.message }));
      });
    } else if (filter) {
      part.ready.then((/** @type {any} */ api) => api?.filter?.(filter));
    }
  }

  async function refreshCards() {
    try {
      overview = await client.request("/api/admin/overview");
      cardBox.replaceChildren(cards(overview, (tab, filter) => show(tab, filter)));
    } catch (_) { /* the cards keep their last numbers */ }
  }

  const onKey = (/** @type {KeyboardEvent} */ event) => {
    if (dialogLayer()?.children.length) return;             // a dialog over the panel answers its own keys
    if (event.key === "Escape") { event.preventDefault(); close(); return; }
    if (event.key !== "Tab") return;
    const items = focusableElements(root);
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    if (event.shiftKey && (document.activeElement === first || !root.contains(document.activeElement))) {
      event.preventDefault(); last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !root.contains(document.activeElement))) {
      event.preventDefault(); first.focus();
    }
  };
  function close() {
    document.removeEventListener("keydown", onKey);
    root.remove();
    document.documentElement.classList.remove("admin-panel-open");
    active = null;
    previous?.focus?.();
    onClose?.();
  }
  closeButton.addEventListener("click", close);
  document.addEventListener("keydown", onKey);
  document.body.append(root);
  document.documentElement.classList.add("admin-panel-open");
  page.close = close;
  page.show = show;
  show(HASH.exec(location.hash)?.[1] || "people");
  parts.get(HASH.exec(location.hash)?.[1] || "people")?.tab.focus();
  return page;
}
