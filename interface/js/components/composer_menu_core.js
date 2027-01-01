// @ts-check
/**
 * The popover menus of the message box (composer_menus.js builds them): the "+" menu, the tools menu, the voice and
 * camera menus. One menu is open at a time; it is built when it opens (no hidden DOM in the row).
 *   sections   [{title?, items}] with a line between them; an item is one of
 *                {label, svg, run, hint?, on?}             a command: role="menuitem", the menu closes, then run()
 *                {label, svg, checked, toggle, hint?}      a switch: role="menuitemcheckbox", the menu stays open and
 *                                                          the switch follows the state toggle() answers (or read())
 *                {label, node}                             an existing control (a <select>) moved in, put back on close
 *                {label, control}                          a control built for the menu
 *                {node}                                    any node (a list filled later, a note)
 *              `hidden: true` leaves an item out
 * Keyboard: the first entry gets the focus, arrows / Home / End move between the entries, Escape (or a click
 * outside) closes it and the focus goes back to the button that opened it. Under PHONE_WIDTH the menu is a sheet at
 * the bottom of the screen, full width.
 */

import { el, icon } from "../utils/dom.js";

const PHONE_WIDTH = 600;
const FOCUSABLE = "[role='menuitem'], [role='menuitemcheckbox'], select, input, .composer-menu-link";

/** @typedef {{label?: string, svg?: string, run?: Function, hint?: string, on?: boolean, hidden?: boolean,
 *   checked?: boolean, toggle?: (value: boolean) => any, read?: () => boolean, danger?: boolean,
 *   node?: HTMLElement, control?: HTMLElement, extra?: HTMLElement|null}} MenuItem */
/** @typedef {{title?: string, items: MenuItem[], className?: string}} MenuSection */

/** Closes every open composer menu (puts its moved controls back); `focus` gets the focus afterwards. */
export function closeMenus(focus = null) {
  document.querySelectorAll(".composer-menu").forEach((menu) => {
    /** @type {any} */ (menu).restore?.();
    menu.remove();
  });
  document.querySelectorAll("[data-composer-menu][aria-expanded='true']").forEach((b) => b.setAttribute("aria-expanded", "false"));
  focus?.focus();
}

/** A switch entry: its look follows `checked`; a click asks toggle() and shows the answer (or read() afterwards). */
export function switchEntry(item) {
  const track = el("span.composer-switch-track", { "aria-hidden": "true" });
  const button = el(`button.composer-menu-item.composer-menu-switch${item.danger ? ".danger" : ""}`, {
    type: "button", role: "menuitemcheckbox", title: item.hint || "",
  }, [item.svg ? icon(item.svg) : null, el("span.composer-menu-label", { text: item.label }), track]);
  const show = (on) => {
    button.setAttribute("aria-checked", String(Boolean(on)));
    button.classList.toggle("on", Boolean(on));
  };
  show(item.checked);
  button.addEventListener("click", async (event) => {
    event.stopPropagation();
    const next = button.getAttribute("aria-checked") !== "true";
    show(next);                                                   // at once; corrected by the answer below
    try {
      const answer = await item.toggle(next);
      show(typeof answer === "boolean" ? answer : item.read ? item.read() : next);
    } catch (_) {
      show(item.read ? item.read() : !next);
    }
  });
  return item.extra ? el("div.composer-menu-row", {}, [button, item.extra]) : button;
}

function commandEntry(item) {
  return el(`button.composer-menu-item${item.on ? ".on" : ""}`, {
    type: "button", role: "menuitem", title: item.hint || "", onclick: () => { closeMenus(); item.run(); },
  }, [item.svg ? icon(item.svg) : null, el("span.composer-menu-label", { text: item.label })]);
}

/** The entries of one section; the moved controls are recorded in `homes` (node, parent, next sibling). */
function sectionNode(section, homes) {
  const items = section.items.filter((item) => item && !item.hidden);
  if (!items.length) return null;
  const node = el(`div.composer-menu-section${section.className ? `.${section.className}` : ""}`, { role: "group",
    "aria-label": section.title || null });
  if (section.title) node.append(el("div.composer-menu-title", { text: section.title, "aria-hidden": "true" }));
  for (const item of items) {
    if (item.toggle) node.append(switchEntry(item));
    else if (item.run) node.append(commandEntry(item));
    else if (item.node && item.label) {
      homes.push([item.node, item.node.parentNode, item.node.nextSibling]);
      node.append(el("label.composer-menu-choice", {}, [item.label, item.node]));
    } else if (item.control) node.append(el("label.composer-menu-choice", {}, [item.label, item.control]));
    else if (item.node) node.append(item.node);
  }
  return node;
}

/** Arrows, Home and End move between the entries; Escape closes and gives the focus back to `anchor`. */
function keyboard(menu, anchor) {
  menu.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); closeMenus(anchor); return; }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    if (event.target instanceof HTMLSelectElement && ["ArrowDown", "ArrowUp"].includes(event.key) && !event.altKey) return;
    const entries = /** @type {HTMLElement[]} */ ([...menu.querySelectorAll(FOCUSABLE)]).filter((node) => !node.closest("[hidden]"));
    if (!entries.length) return;
    event.preventDefault();
    const index = entries.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    const next = event.key === "Home" ? 0 : event.key === "End" ? entries.length - 1
      : (index + (event.key === "ArrowDown" ? 1 : -1) + entries.length) % entries.length;
    entries[next].focus();
  });
}

/**
 * Opens a menu above `anchor` (below it with placement "below": the top bar's menus), a sheet on a phone.
 * Returns the menu element.
 */
export function openMenu(anchor, label, sections, { className = "", placement = "above" } = {}) {
  closeMenus();
  const menu = el(`div.composer-menu${className ? `.${className}` : ""}`, { role: "menu", "aria-label": label });
  const homes = [];
  for (const section of sections) {
    const node = sectionNode(section, homes);
    if (node) menu.append(node);
  }
  /** @type {any} */ (menu).restore = () => homes.forEach(([node, parent, next]) => parent?.insertBefore(node, next));
  document.body.append(menu);
  if (window.innerWidth <= PHONE_WIDTH) menu.classList.add("sheet");
  else {
    const rect = anchor.getBoundingClientRect();
    const left = anchor.dataset.menuAlign === "end" ? rect.right - menu.offsetWidth : rect.left;
    menu.style.left = `${Math.max(8, Math.min(Math.round(left), window.innerWidth - menu.offsetWidth - 8))}px`;
    if (placement === "below") {
      menu.style.top = `${Math.round(rect.bottom + 6)}px`;
      menu.style.maxHeight = `${Math.max(160, Math.round(window.innerHeight - rect.bottom - 16))}px`;
    } else {
      menu.style.bottom = `${Math.round(window.innerHeight - rect.top + 8)}px`;
      menu.style.maxHeight = `${Math.max(160, Math.round(rect.top - 16))}px`;
    }
  }
  anchor.setAttribute("aria-expanded", "true");
  /** @type {HTMLElement|null} */ (menu.querySelector(FOCUSABLE))?.focus();
  keyboard(menu, anchor);
  menu.addEventListener("click", (event) => event.stopPropagation());
  setTimeout(() => document.addEventListener("click", () => closeMenus(), { once: true }));
  return menu;
}

/** A button of the row that opens a menu (`open(button)` builds and opens it; a second click closes it). */
export function menuButton(className, title, svg, open) {
  const button = el(`button.icon-button.${className}`, {
    type: "button", title, "aria-label": title, "aria-haspopup": "menu", "aria-expanded": "false", "data-composer-menu": "",
  }, [icon(svg)]);
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (button.getAttribute("aria-expanded") === "true") closeMenus(button);
    else open(button);
  });
  return button;
}
