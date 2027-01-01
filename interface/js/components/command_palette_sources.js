// @ts-check
/**
 * What the command palette offers (UNS-19), read from what the interface already has when the palette opens, never a
 * list kept by hand, so a new chat, page, setting, command or model appears in it by itself:
 *
 *   chats      the sidebar's history (appState conversations): open one
 *   pages      the sidebar's own rows (New chat, Chat archive, Projects, Artifacts) and every entry of More shown to
 *              this user (Training, Model Arena, Settings...), folded groups too, each with its group's title
 *              (General, Media...): the palette clicks the same button
 *   settings   the sections of Settings (its headings), learned each time Settings opens and remembered in this
 *              browser; "Search the settings for ..." finds any text in it
 *   commands   the "/" commands of the message box as they are now (only the available ones); a command with
 *              options (Model, Effort, Profile, templates...) gives one entry per option, so the models are here
 *   actions    the archive searched for the typed text, and the browser's print (Ctrl+P is the palette's key)
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { groupLabel } from "../utils/dates.js";
import { fold } from "./command_palette_match.js";
import { displayTitle } from "./sidebar.js";

const SETTINGS_KEY = "carlegid.paletteSettings";
const RECENT_KEY = "carlegid.paletteRecent";
const RECENT_KEPT = 12;
const NAV_ROWS = ["new-chat", "open-archive", "nav-projects", "nav-new-project", "open-artifacts"];
const MORE_LIST = "sidebar-more-list";
const OWN_ENTRY = "open-palette";

/** @param {string} key */
function stored(key) {
  try { return JSON.parse(localStorage.getItem(key) || "null"); } catch (_) { return null; }
}

/** @param {string} key @param {any} value */
function store(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* storage not available */ }
}

// ------------------------------------------------------------------------------------------- recent choices

/** The keys chosen lately in this browser, the latest first. */
export function recentKeys() {
  const keys = stored(RECENT_KEY);
  return Array.isArray(keys) ? keys.filter((key) => typeof key === "string") : [];
}

/** @param {string} key */
export function rememberChoice(key) {
  store(RECENT_KEY, [key, ...recentKeys().filter((item) => item !== key)].slice(0, RECENT_KEPT));
}

/** @param {any[]} entries */
function withBoost(entries) {
  const recent = recentKeys();
  return entries.map((entry) => {
    const at = recent.indexOf(entry.key);
    return at < 0 ? entry : { ...entry, boost: 1 - at / RECENT_KEPT };
  });
}

// ------------------------------------------------------------------------------------------------- chats

/** @param {{onSelect: (id: string) => void}} handlers */
export function chatEntries(handlers) {
  const current = appState.get("currentConversationId");
  return (appState.get("conversations") || []).map((chat) => ({
    key: `chat:${chat.id}`, kind: "chat", label: displayTitle(chat.title || "New chat"),
    detail: chat.id === current ? t("Open now") : chat.pinned ? t("Pinned") : groupLabel(chat.updated_at),
    run: () => handlers.onSelect(chat.id),
  }));
}

// ------------------------------------------------------------------------------------------------- pages

/** The visible text of a sidebar button (its label, else its title). @param {HTMLElement} button */
function buttonLabel(button) {
  const label = button.querySelector(".row-label") || button.querySelector("span");
  return (label?.textContent || button.getAttribute("title") || button.getAttribute("aria-label") || "").trim();
}

/** The title of the More group an entry is in ("" outside the groups). @param {HTMLElement} button */
function groupTitle(button) {
  const title = button.closest?.(".more-group")?.querySelector(".more-group-title .row-label");
  return (title?.textContent || "").trim();
}

/**
 * Every sidebar row and More entry this user can see now (a hidden one is not his: feature off, not the owner); an
 * entry More sets aside while its own setting is off (UX-1 P2, more_entries.js) is still here, and says so.
 */
export function pageEntries() {
  const more = document.getElementById(MORE_LIST);
  const buttons = [...NAV_ROWS.map((id) => document.getElementById(id)), ...(more ? more.querySelectorAll(".sidebar-link") : [])]
    .filter(Boolean).map((node) => /** @type {HTMLElement} */ (node));
  return buttons.filter((button) => button.id !== OWN_ENTRY && !button.hidden && buttonLabel(button))
    .map((button) => {
      const group = groupTitle(button);
      const detail = [group, button.dataset?.switchedOff !== undefined ? t("switched off in its setting") : ""]
        .filter(Boolean).join(" · ");
      return { key: `page:${button.id || buttonLabel(button)}`, kind: "page", label: buttonLabel(button),
        ...(detail ? { detail } : {}), ...(group ? { keywords: group } : {}), run: () => button.click() };
    });
}

// ---------------------------------------------------------------------------------------------- settings

/** The headings of an open Settings dialog: [{title, level}]. @param {HTMLElement} dialog */
export function settingsHeadings(dialog) {
  const body = dialog.querySelector(".dialog-body");
  return [...(body ? body.querySelectorAll("h3, h4") : [])]
    .map((node) => ({ title: (node.textContent || "").trim(), level: node.tagName.toLowerCase() === "h4" ? 4 : 3 }))
    .filter((heading) => heading.title);
}

/** Remembers the sections of Settings in the interface's language (each time it opens). @param {HTMLElement} dialog */
export function learnSettings(dialog, language) {
  const headings = settingsHeadings(dialog);
  if (headings.length) store(SETTINGS_KEY, { language, headings });
}

/** @param {string} language @param {(title: string) => void} openAt */
export function settingsEntries(language, openAt) {
  const known = stored(SETTINGS_KEY);
  if (!known || known.language !== language || !Array.isArray(known.headings)) return [];
  let section = "";
  return known.headings.filter((heading) => typeof heading?.title === "string").map((heading) => {
    if (heading.level === 3) section = heading.title;
    const detail = heading.level === 4 && section ? `${t("Settings")} › ${section}` : t("Settings");
    return { key: `setting:${heading.title}`, kind: "setting", label: heading.title, detail, run: () => openAt(heading.title) };
  });
}

/** The first heading, label or row of an open Settings dialog whose text contains `text`. @param {HTMLElement} dialog */
export function findInSettings(dialog, text) {
  const wanted = fold(text).trim();
  if (!wanted) return null;
  const body = dialog.querySelector(".dialog-body");
  const candidates = [...(body ? body.querySelectorAll("h3, h4, label, p") : [])];
  const exact = candidates.find((node) => /^h[34]$/i.test(node.tagName) && fold(node.textContent).trim() === wanted);
  return exact || candidates.find((node) => fold(node.textContent).includes(wanted)) || null;
}

// ---------------------------------------------------------------------------------------------- commands

/**
 * The available "/" commands: one entry each, or one per option.
 * @param {any[]} commands @param {(text: string) => void} writeCommand
 */
export function commandEntries(commands, writeCommand) {
  const entries = [];
  for (const command of commands || []) {
    if (command.available && !command.available()) continue;
    const name = `/${command.id}`;
    const describe = () => t(command.description, command.descriptionParams ? command.descriptionParams() : undefined);
    if (command.options) {
      let options = [];
      try { options = command.options() || []; } catch (_) { options = []; }
      for (const option of options) {
        entries.push({ key: `option:${command.id}:${option.value}`, kind: command.id === "model" ? "model" : "option",
          label: `${t(command.label)}: ${t(option.label)}`, detail: option.detail || name,
          keywords: `${command.id} ${option.value}`, run: () => command.run(option.value) });
      }
      continue;
    }
    entries.push({ key: `command:${command.id}`, kind: "command", label: t(command.label), detail: `${name} · ${describe()}`,
      keywords: command.id, run: command.argument ? () => writeCommand(`${name} `) : () => command.run() });
  }
  return entries;
}

// ----------------------------------------------------------------------------------------------- actions

/** The entries that act on the typed text, shown after the matches. @param {string} query */
export function typedEntries(query, { searchArchive, searchSettings }) {
  const text = String(query || "").trim();
  if (!text || text.startsWith("/")) return [];
  return [
    { key: "action:archive", kind: "action", label: t("Search all chats for “{text}”", { text }), run: () => searchArchive(text) },
    { key: "action:settings", kind: "action", label: t("Search the settings for “{text}”", { text }), run: () => searchSettings(text) },
  ];
}

/** The browser's print, which Ctrl+P no longer opens while it is the palette's key. */
export function printEntry() {
  return { key: "action:print", kind: "action", label: t("Print this page"), detail: t("The browser's print"),
    keywords: "print", run: () => window.print() };
}

/** Every entry of the palette now, the recent choices lifted. */
export function allEntries({ handlers, language, openSettingsAt, writeCommand }) {
  let commands = [];
  try { commands = handlers.commands ? handlers.commands() : []; } catch (_) { commands = []; }
  return withBoost([
    ...chatEntries(handlers), ...pageEntries(), ...settingsEntries(language, openSettingsAt),
    ...commandEntries(commands, writeCommand), printEntry(),
  ]);
}
