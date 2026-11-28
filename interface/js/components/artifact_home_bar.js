// @ts-check
/**
 * The bar of the artifacts page (artifacts_page.js): the tabs on the left, four round icon buttons on the right.
 *
 *   tabs     All | Yours | Shared with you
 *   search   the magnifier opens an inline field (Escape or an empty field that loses the focus closes it again)
 *   filter   a popover: the kind, pinned only, the sort; every change applies at once, a dot on the button while a
 *            filter is away from its default
 *   view     grid <-> list, remembered in this browser (localStorage, a private window simply forgets it)
 *   +        the menu of new things (buildPlusItems in artifacts_page.js): a blank of each kind, from an example,
 *            import a file, open a shared link, connect a connector
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS } from "./artifacts_api.js";
import { SORTS } from "./artifact_tiles.js";

export const TABS = [["all", mark("All")], ["mine", mark("Yours")], ["shared", mark("Shared with you")]];
export const VIEW_KEY = "carlegid.artifactsView";
export const DEFAULT_FILTERS = Object.freeze({ kind: "", pinned: false, sort: "updated" });

/** The view remembered ("grid" when nothing is, or the storage is not available). */
export function storedView() {
  try { return localStorage.getItem(VIEW_KEY) === "list" ? "list" : "grid"; } catch (_) { return "grid"; }
}

/** @param {string} view */
export function storeView(view) {
  try { localStorage.setItem(VIEW_KEY, view === "list" ? "list" : "grid"); } catch (_) { /* not kept */ }
}

/** True when a filter is away from its default. @param {{kind: string, pinned: boolean, sort: string}} state */
export function filtered(state) {
  return Boolean(state.kind) || Boolean(state.pinned) || state.sort !== DEFAULT_FILTERS.sort;
}

/** A round icon button of the bar. */
function roundButton(name, label, markup, onclick, extra = {}) {
  return el(`button.artifacts-icon-button.${name}`, { type: "button", title: label, "aria-label": label, onclick, ...extra }, [icon(markup)]);
}

/** Closes the filter popover, if open. */
export function closeFilterPopover() {
  document.querySelectorAll?.(".artifacts-popover").forEach((node) => node.remove());
}

/**
 * The filter popover under `anchor`.
 * @param {HTMLElement} anchor
 * @param {{kind: string, pinned: boolean, sort: string}} state
 * @param {(change: Record<string, any>) => void} onChange
 */
export function openFilterPopover(anchor, state, onChange) {
  closeFilterPopover();
  const option = (group, value, text, checked) => el("label.artifacts-popover-option", {}, [
    el("input", { type: "radio", name: group, value, checked: Boolean(checked),
      onchange: () => onChange({ [group]: value }) }),
    el("span", { text }),
  ]);
  const pinned = el("input", { type: "checkbox", checked: Boolean(state.pinned),
    onchange: () => onChange({ pinned: pinned.checked }) });
  const popover = el("div.artifacts-popover", { role: "dialog", "aria-label": t("Filter the artifacts") }, [
    el("div.artifacts-popover-heading", { text: t("Kind") }),
    el("div.artifacts-popover-kinds", {}, [option("kind", "", t("All kinds"), !state.kind),
      ...Object.entries(KINDS).map(([key, kind]) => option("kind", key, t(kind.label), state.kind === key))]),
    el("div.artifacts-popover-heading", { text: t("Show") }),
    el("label.artifacts-popover-option", {}, [pinned, el("span", { text: t("Pinned only") })]),
    el("div.artifacts-popover-heading", { text: t("Sort") }),
    ...SORTS.map(([key, label]) => option("sort", key, t(label), state.sort === key)),
    el("div.artifacts-popover-footer", {}, [el("button.artifacts-link", { type: "button", text: t("Reset"),
      onclick: () => { onChange({ ...DEFAULT_FILTERS }); closeFilterPopover(); } })]),
  ]);
  const rect = anchor.getBoundingClientRect?.();
  if (rect) {
    popover.style.top = `${Math.round(rect.bottom + 6)}px`;
    popover.style.left = `${Math.round(Math.max(8, Math.min(rect.right - 260, window.innerWidth - 268)))}px`;
  }
  document.body.append(popover);
  popover.querySelector?.("input")?.focus();
  const outside = (event) => {
    if (popover.contains(event.target) || anchor.contains(event.target)) return;
    closeFilterPopover();
    document.removeEventListener("pointerdown", outside, true);
  };
  popover.addEventListener("keydown", (event) => { if (event.key === "Escape") { closeFilterPopover(); anchor.focus(); } });
  setTimeout(() => document.addEventListener("pointerdown", outside, true));
  return popover;
}

/**
 * The bar: {element, render(state), search} (render again after any change of state).
 * @param {{onTab: (name: string) => void, onSearch: (q: string) => void, onFilter: (change: Record<string, any>) => void,
 *   onView: (view: string) => void, onPlus: (anchor: HTMLElement) => void}} handlers
 */
export function homeBar({ onTab, onSearch, onFilter, onView, onPlus }) {
  const tabs = el("div.artifacts-tabs", { role: "tablist", "aria-label": t("Artifacts") });
  const input = el("input.artifacts-search-input", { type: "search", placeholder: t("Search the artifacts"), "aria-label": t("Search the artifacts") });
  const field = el("label.artifacts-search", { hidden: true }, [icon(LUCIDE.search), input]);
  const searchButton = roundButton("search-toggle", t("Search"), LUCIDE.search, () => openSearch());
  const filterButton = roundButton("filter-toggle", t("Filter"), LUCIDE.listFilter, () => {
    if (document.querySelector?.(".artifacts-popover")) { closeFilterPopover(); return; }
    openFilterPopover(filterButton, current, (change) => onFilter(change));
  }, { "aria-haspopup": "dialog" });
  const viewButton = roundButton("view-toggle", t("List view"), LUCIDE.list, () => onView(current.view === "list" ? "grid" : "list"));
  const plusButton = roundButton("plus-toggle", t("New"), LUCIDE.plus, () => onPlus(plusButton), { "aria-haspopup": "menu" });
  const tools = el("div.artifacts-tools", {}, [field, searchButton, filterButton, viewButton, plusButton]);
  let current = { tab: "all", view: "grid", kind: "", pinned: false, sort: "updated", q: "" };
  let timer = null;

  const openSearch = () => {
    field.hidden = false;
    searchButton.hidden = true;
    input.focus();
  };
  const closeSearch = () => {
    if (input.value.trim()) return;
    field.hidden = true;
    searchButton.hidden = false;
  };
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => onSearch(input.value.trim()), 250); });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    input.value = "";
    onSearch("");
    closeSearch();
    searchButton.focus();
  });
  input.addEventListener("blur", () => setTimeout(closeSearch, 120));

  const render = (state) => {
    current = state;
    tabs.replaceChildren(...TABS.map(([name, label]) => el(`button.artifacts-tab${state.tab === name ? ".on" : ""}`, {
      type: "button", role: "tab", "aria-selected": state.tab === name ? "true" : "false", "data-tab": name,
      text: t(label), onclick: () => onTab(name) })));
    filterButton.classList.toggle("on", filtered(state));
    const list = state.view === "list";
    viewButton.replaceChildren(icon(list ? LUCIDE.layoutGrid : LUCIDE.list));
    const label = list ? t("Grid view") : t("List view");
    viewButton.title = label;
    viewButton.setAttribute("aria-label", label);
  };
  return { element: el("div.artifacts-bar", {}, [tabs, tools]), render, input, openSearch,
    stop: () => { clearTimeout(timer); closeFilterPopover(); } };
}
