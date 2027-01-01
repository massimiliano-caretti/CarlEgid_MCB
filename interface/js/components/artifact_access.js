// @ts-check
/**
 * Keyboard and screen-reader care of the artifact panel (docs/ARTIFACTS.md §10, the audit of 2026-12-13). The
 * viewer (artifact_viewer.js) draws its header again after every change and opens its side panes by toggling
 * `hidden`; these helpers keep the keyboard where the user is:
 *
 *   refreshHeader(slot, render)   the header drawn again with the focus kept on the same control (by its name, else
 *                                 by its place; a control that became disabled gives it to its neighbour), the
 *                                 radio groups (Preview | Code) one Tab stop that the arrows move and choose, and the
 *                                 version shown announced when it changes
 *   watchPanes(stage, header)     the version history and the comments are named regions: opening one moves the
 *                                 focus into it, closing it gives the focus back to "More actions"
 *   radioKeys(event)              the arrows on a radio of a radiogroup choose the next / previous one (also the
 *                                 visual comparison's layout switch, through the stage)
 *   announce(near, text)          the panel's polite live region (one, kept beside the header)
 *   keepFocus(container, redraw)  any part drawn again (the share dialog after a choice) keeps the focus the same way
 *
 * Every call is safe on a minimal DOM (the node tests' fake one): a missing method means "nothing to do".
 */

import { t } from "../i18n/index.js";

const CONTROLS = "button, a[href], input, select, textarea, [tabindex]";
const ARROWS = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
const STATUS_CLASS = "artifact-access-status";

/** @param {any} root @returns {HTMLElement[]} */
function controls(root) {
  return root?.querySelectorAll ? [...root.querySelectorAll(CONTROLS)] : [];
}

/** @param {any} node */
function usable(node) {
  return Boolean(node) && !node.disabled && node.getAttribute?.("tabindex") !== "-1" && !node.closest?.("[hidden]");
}

/** @param {any} node */
function nameOf(node) {
  const field = node?.name ? `${node.name}=${node.value ?? ""}` : "";
  return String(node?.getAttribute?.("aria-label") || node?.getAttribute?.("title") || field || node?.textContent || "").trim();
}

/**
 * Runs redraw() (which replaces controls inside `container`) and puts the focus back on the control of the same name,
 * else on the one at the same place (a disabled one passes it to its neighbour). Nothing when the focus was elsewhere.
 * @param {any} container
 * @param {() => any} redraw
 */
export function keepFocus(container, redraw) {
  const active = typeof document !== "undefined" ? /** @type {any} */ (document.activeElement) : null;
  const inside = Boolean(active) && Boolean(container?.contains?.(active)) && active !== container;
  const before = inside ? { name: nameOf(active), at: controls(container).indexOf(active) } : null;
  const result = redraw();
  if (before && !container.contains?.(document.activeElement)) {
    const all = controls(container);
    const named = all.find((node) => usable(node) && nameOf(node) === before.name);
    const near = all.slice(Math.max(0, before.at)).find(usable) || all.slice(0, Math.max(0, before.at)).reverse().find(usable);
    (named || near)?.focus?.({ preventScroll: true });
  }
  return result;
}

/**
 * The polite live region beside `near` (made once), which says `text`.
 * @param {any} near the element the region sits after (the header's slot)
 * @param {string} text
 */
export function announce(near, text) {
  const parent = near?.parentElement;
  if (!parent?.querySelector || !text) return null;
  let region = parent.querySelector(`:scope > .${STATUS_CLASS}`);
  if (!region) {
    region = document.createElement("div");
    region.className = `${STATUS_CLASS} visually-hidden`;
    region.setAttribute("role", "status");
    region.setAttribute("aria-live", "polite");
    near.after?.(region);
  }
  region.textContent = "";
  setTimeout(() => { region.textContent = text; }, 30);          // a change after the insertion is what is read
  return region;
}

/**
 * Arrow keys on a radio of a radiogroup: the next / previous radio is focused and chosen (WAI-ARIA radio group).
 * @param {KeyboardEvent} event
 */
export function radioKeys(event) {
  const step = ARROWS[/** @type {keyof typeof ARROWS} */ (event.key)];
  const target = /** @type {any} */ (event.target);
  if (!step || target?.getAttribute?.("role") !== "radio") return;
  const group = target.closest?.('[role="radiogroup"]');
  const radios = group ? [...group.querySelectorAll('[role="radio"]')].filter((node) => !node.disabled) : [];
  const at = radios.indexOf(target);
  if (at < 0 || radios.length < 2) return;
  event.preventDefault();
  const next = radios[(at + step + radios.length) % radios.length];
  next.focus();
  next.click();
}

/** One Tab stop per radio group: the chosen radio (else the first). @param {any} root */
function rovingRadios(root) {
  for (const group of root?.querySelectorAll ? root.querySelectorAll('[role="radiogroup"]') : []) {
    const radios = [...group.querySelectorAll('[role="radio"]')];
    const chosen = radios.find((node) => node.getAttribute("aria-checked") === "true") || radios[0];
    radios.forEach((node) => node.setAttribute("tabindex", node === chosen ? "0" : "-1"));
  }
}

/**
 * Draws the header again (render() gives the new header) keeping the keyboard focus and announcing a new version.
 * @param {any} slot the header's container (kept; its children are replaced)
 * @param {() => any} render
 */
export function refreshHeader(slot, render) {
  const label = slot?.querySelector?.(".artifact-version-label");
  const version = label ? String(label.getAttribute("title") || label.textContent || "") : "";
  keepFocus(slot, () => {
    slot.replaceChildren(render());
    rovingRadios(slot);
  });
  if (slot?.addEventListener && slot.dataset && !slot.dataset.radioKeys) {
    slot.dataset.radioKeys = "1";
    slot.addEventListener("keydown", radioKeys);
  }
  const now = slot?.querySelector?.(".artifact-version-label");
  const shown = now ? String(now.getAttribute("title") || now.textContent || "") : "";
  if (version && shown && shown !== version) announce(slot, shown);
}

/**
 * The side panes of the stage (version history, comments): named regions; the focus goes in when one opens and back
 * to "More actions" when it closes with the focus inside.
 * @param {any} stage
 * @param {any} header the header's slot ("More actions" is found there when a pane closes)
 */
export function watchPanes(stage, header) {
  stage?.addEventListener?.("keydown", radioKeys);
  if (!stage?.querySelector || typeof MutationObserver !== "function") return null;
  const panes = [[stage.querySelector(".artifact-side"), t("Version history")],
    [stage.querySelector(".artifact-comments-slot"), t("Comments")]].filter(([pane]) => pane);
  const hadFocus = new Set();
  const observer = new MutationObserver((records) => {
    for (const { target } of records) {
      const pane = /** @type {any} */ (target);
      if (!pane.hidden) {
        setTimeout(() => {                   // its content is drawn by then (the comments' first page may follow)
          if (pane.hidden || pane.contains(document.activeElement)) return;
          (controls(pane).find(usable) || pane).focus({ preventScroll: true });
        }, 0);
      } else if (hadFocus.has(pane)) {
        hadFocus.delete(pane);
        const active = document.activeElement;
        if (!active || active === document.body || pane.contains(active)) {
          header?.querySelector?.(".artifact-more")?.focus({ preventScroll: true });
        }
      }
    }
  });
  for (const [pane, label] of panes) {
    pane.setAttribute("role", "region");
    pane.setAttribute("aria-label", label);
    pane.setAttribute("tabindex", "-1");
    pane.addEventListener("focusin", () => hadFocus.add(pane));
    observer.observe(pane, { attributes: true, attributeFilter: ["hidden"] });
  }
  return observer;
}
