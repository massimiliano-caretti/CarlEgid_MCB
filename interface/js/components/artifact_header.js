/**
 * The header of the artifact panel (artifact_viewer.js draws it again after every change):
 *
 *   [kind icon] title                ‹ v2 of 3 ›   Chat  Select  [Preview | Code]   Copy  Download▾  Share  …  Fullscreen  Close
 *
 * Download lists the version's files and the formats its kind exports to; "…" holds Customize, Pin, Open in a new
 * tab, Version history, Comments (when the artifact declared them), the folder and copy items and, last and apart,
 * Delete. The menus are small popups of their own (artifactMenu); every label is a t() string and every icon a
 * Lucide one.
 */

import { t } from "../i18n/index.js";
import { TEXTS, kindText, titleOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, isMine, kindOf } from "./artifacts_api.js";
import { versionPosition, versionStep } from "./artifact_versions.js";
import { ownerLine } from "./artifact_rows.js";

/** Removes the open artifact menus. */
export function closeArtifactMenus() {
  document.querySelectorAll?.(".artifact-menu").forEach((menu) => closeMenu(menu));
}

/** Removes a menu; its button says it is collapsed again. @param {any} menu */
function closeMenu(menu) {
  menu.anchor?.setAttribute?.("aria-expanded", "false");
  menu.remove();
}

/**
 * The items in the order a menu shows them: the destructive ones (danger) last, after a separator, whatever the
 * order they were given in (the "…" menu joins its own items and the collaboration ones). Null items are left out.
 * @param {any[]} items
 */
export function menuOrder(items) {
  const given = items.filter(Boolean);
  const safe = given.filter((item) => !item.danger);
  const danger = given.filter((item) => item.danger);
  return danger.length && safe.length ? [...safe, { separator: true }, ...danger] : [...safe, ...danger];
}

/**
 * A popup menu under `anchor`: items are {label, icon, run, danger?, hint?} (null items are left out) or
 * {heading: label}; the danger ones come last (menuOrder). Escape or a click elsewhere closes it.
 * @param {HTMLElement} anchor
 * @param {any[]} items
 * @param {string} label
 */
export function artifactMenu(anchor, items, label) {
  closeArtifactMenus();
  const menu = el("div.context-menu.artifact-menu", { role: "menu", "aria-label": label }, menuOrder(items).map((item) => (item.separator
    ? el("div.artifact-menu-separator", { role: "separator" })
    : item.heading
    ? el("div.artifact-menu-heading", { text: item.heading })
    : el(`button.artifact-menu-item${item.danger ? ".danger" : ""}`, {
      type: "button", role: "menuitem", title: item.label, onclick: () => { closeMenu(menu); item.run(); },
    }, [icon(item.icon || LUCIDE.check), el("span.artifact-menu-text", {}, [
      el("span", { text: item.label }), item.hint ? el("span.muted", { text: item.hint }) : null])]))));
  const rect = anchor.getBoundingClientRect?.();
  if (rect) {
    menu.style.top = `${Math.min(rect.bottom + 4, Math.max(8, window.innerHeight - 320))}px`;
    menu.style.left = `${Math.max(8, Math.min(rect.right - 260, window.innerWidth - 268))}px`;
  }
  /** @type {any} */ (menu).anchor = anchor;              // Escape from the panel gives it the focus back
  anchor.setAttribute?.("aria-expanded", "true");
  document.body.append(menu);
  menu.querySelector?.("button")?.focus();
  menu.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.stopPropagation(); closeMenu(menu); anchor.focus(); return; }
    if (event.key === "Tab") { closeMenu(menu); anchor.focus(); return; }     // Tab goes on from the menu's button
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    const entries = [...menu.querySelectorAll("button")];
    if (!entries.length) return;
    event.preventDefault();
    const at = entries.indexOf(/** @type {HTMLButtonElement} */ (document.activeElement));
    const next = event.key === "Home" ? 0 : event.key === "End" ? entries.length - 1
      : (at + (event.key === "ArrowDown" ? 1 : -1) + entries.length) % entries.length;
    entries[next].focus();
  });
  setTimeout(() => document.addEventListener("click", () => closeMenu(menu), { once: true }));
  return menu;
}

/** A header button: icon, with its label as title / aria-label (and as text when `text` is set); `popup`: it opens
 *  a menu (aria-haspopup, aria-expanded kept by artifactMenu). */
function tool(label, markup, onclick, { text = false, extra = "", pressed = null, popup = false } = {}) {
  return el(`button.artifact-tool${extra}`, {
    type: "button", title: label, "aria-label": label, onclick,
    "aria-pressed": pressed === null ? null : String(pressed),
    "aria-haspopup": popup ? "menu" : null, "aria-expanded": popup ? "false" : null,
  }, [icon(markup), text ? el("span", { text: label }) : null]);
}

/**
 * The header element.
 * @param {{artifact: any, versions: any[], shown: number|null, held?: number, mode: string, docked: boolean, fullscreen: boolean,
 *          hasComments: boolean, hasChat?: boolean, chatOpen?: boolean, canPick?: boolean, picking?: boolean,
 *          canRun?: boolean}} state
 * @param {Record<string, Function>} actions view(version), mode(name), copy, download(anchor), share, menu(anchor),
 *          fullscreen, close, chat (the chat pane inside the artifact: shown / hidden), pick (select mode: on / off),
 *          run (a code artifact: artifact_run.js)
 */
export function renderHeader(state, actions) {
  const { artifact, versions } = state;
  const kind = KINDS[kindOf(artifact)];
  const shownNumber = state.shown || state.held || Number(artifact.current_version);   // the version the page shows
  const older = versionStep(versions, shownNumber, -1);
  const newer = versionStep(versions, shownNumber, +1);
  const { position, count } = versionPosition(versions, shownNumber);
  const switcher = count > 1 ? el("div.artifact-version-switch", { role: "group", "aria-label": t("Versions") }, [
    tool(t("Previous version"), LUCIDE.chevronLeft, () => older && actions.view(older), { extra: ".compact" }),
    el("span.artifact-version-label", { text: t("v{position} of {count}", { position, count }), title: t("Version {version}", { version: shownNumber }) }),
    tool(t("Next version"), LUCIDE.chevronRight, () => newer && actions.view(newer), { extra: ".compact" }),
  ]) : null;
  if (switcher) {
    const [back, , forward] = switcher.children;
    back.disabled = older === null;
    forward.disabled = newer === null;
  }
  const segment = (name, label, markup) => el(`button.artifact-segment${state.mode === name ? ".on" : ""}`, {
    type: "button", role: "radio", "aria-checked": String(state.mode === name), title: label, onclick: () => actions.mode(name),
  }, [icon(markup), el("span", { text: label })]);
  return el("header.artifact-header", {}, [
    el("div.artifact-heading", {}, [
      el("span.artifact-kind-icon", { title: t(kind.label), "aria-hidden": "true" }, [icon(kind.icon)]),
      el("div.artifact-heading-text", {}, [
        el("h2.artifact-title", { text: titleOf(artifact), title: artifact.title || "" }),
        el("span.artifact-subtitle", { text: isMine(artifact) ? t(kind.label) : `${t(kind.label)} · ${ownerLine(artifact)}` }),
      ]),
    ]),
    el("div.artifact-header-tools", { role: "toolbar", "aria-label": kindText(artifact, TEXTS.actions) }, [
      switcher,
      state.hasChat ? tool(state.chatOpen ? t("Hide the chat") : t("Show the chat"), LUCIDE.messageSquare, () => actions.chat(),
        { extra: `.artifact-chat-toggle${state.chatOpen ? ".on" : ""}`, pressed: Boolean(state.chatOpen) }) : null,
      state.canPick && state.mode !== "code" ? tool(t("Select an element"), LUCIDE.squareDashedMousePointer,
        () => actions.pick(), { extra: `.artifact-pick-toggle${state.picking ? ".on" : ""}`, pressed: Boolean(state.picking) }) : null,
      state.canRun ? tool(t("Run"), LUCIDE.play, () => actions.run(), { text: true, extra: ".artifact-run-toggle" }) : null,
      el("div.artifact-segmented", { role: "radiogroup", "aria-label": t("View") }, [
        segment("preview", t("Preview"), LUCIDE.eye), segment("code", t("Code"), LUCIDE.codeXml)]),
      tool(t("Copy"), LUCIDE.copy, () => actions.copy()),
      tool(t("Download"), LUCIDE.download, (event) => actions.download(event?.currentTarget || event?.target), { popup: true }),
      isMine(artifact) ? tool(t("Share"), LUCIDE.share2, () => actions.share(), { text: true, extra: ".primary" }) : null,
      tool(t("More actions"), LUCIDE.ellipsis, (event) => actions.menu(event?.currentTarget || event?.target),
        { popup: true, extra: ".artifact-more" }),
      state.docked ? tool(state.fullscreen ? t("Leave full screen") : t("Full screen"), state.fullscreen ? LUCIDE.minimize2 : LUCIDE.maximize2,
        () => actions.fullscreen(), { pressed: state.fullscreen }) : null,
      tool(t("Close"), LUCIDE.x, () => actions.close()),
    ]),
  ]);
}

/**
 * The items of the "…" menu.
 * @param {{artifact: any, hasComments: boolean}} state
 * @param {Record<string, Function>} actions
 */
export function moreItems(state, actions) {
  const { artifact } = state;
  const mine = isMine(artifact);
  return [
    { label: t("Customize"), hint: t("Change it in a new chat"), icon: LUCIDE.wandSparkles, run: actions.customize },
    { label: artifact.pinned ? t("Unpin") : t("Pin"), icon: artifact.pinned ? LUCIDE.pinOff : LUCIDE.pin, run: actions.pin },
    { label: t("Open in a new tab"), icon: LUCIDE.externalLink, run: actions.newTab },
    { label: t("Version history"), icon: LUCIDE.history, run: actions.history },
    state.hasComments ? { label: t("Comments"), icon: LUCIDE.messageSquare, run: actions.comments } : null,
    mine ? { label: t("Delete"), icon: LUCIDE.trash2, run: actions.remove, danger: true } : null,
  ];
}
