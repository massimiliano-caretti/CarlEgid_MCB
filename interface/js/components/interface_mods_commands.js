// @ts-check
/**
 * The command mods (RG-9, engine/assistant/interface_mods/command.py) in the list of the "/" menu (slash_commands.js):
 * "/name text" sends the mod's prompt template, its placeholders filled in, as the user's message. Only the menu's
 * list gains entries: the message box keeps its look and behaviour. A built-in command's name always wins (the engine
 * refuses it already; reservedIds is the second guard).
 *
 *  setModCommands(mods)                          the enabled command mods of the view: appState.modCommands becomes
 *                                                (reservedIds, send) => their entries (null without one), so the menu
 *                                                (slash_commands.js) never loads this module itself
 *  modCommandEntries(items, reservedIds, send)   the menu's descriptors
 *  expandTemplate(template, values)              {selection}, {date}, {language} filled in, nothing else touched
 *  placeholderValues(argument)                   the values now: the text after the command (else the text selected
 *                                                on the page), today as YYYY-MM-DD, the interface's language
 */

import { currentLanguage, LANGUAGES, mark } from "../i18n/index.js";
import { appState } from "../state/app_state.js";

const PLACEHOLDER = /\{(selection|date|language)\}/g;
const NAME = /^[a-z][a-z0-9-]{0,29}$/;

/** @param {any[]} mods */
export function setModCommands(mods) {
  const commands = (mods || []).filter((mod) => mod && mod.kind === "command" && mod.enabled && NAME.test(mod.command || ""))
    .map((mod) => ({ name: mod.name, command: mod.command, title: String(mod.title || mod.command),
      description: String(mod.description || ""), template: String(mod.template || "") }));
  appState.set({ modCommands: commands.length
    ? (/** @type {string[]} */ reservedIds, /** @type {(text: string) => void} */ send) => modCommandEntries(commands, reservedIds, send)
    : null });
}

/** @param {string} template @param {Record<string, string>} values */
export function expandTemplate(template, values) {
  return String(template || "").replace(PLACEHOLDER, (_, name) => String(values[name] ?? ""));
}

/** @param {string | null | undefined} argument */
export function placeholderValues(argument) {
  const now = new Date();
  const pad = (/** @type {number} */ value) => String(value).padStart(2, "0");
  const selected = typeof window !== "undefined" ? String(window.getSelection?.() || "").trim() : "";
  const code = currentLanguage();
  return {
    selection: String(argument || "").trim() || selected,
    date: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`,
    language: LANGUAGES.find((language) => language.code === code)?.name || code,
  };
}

/**
 * @param {any[] | null | undefined} items the enabled command mods (setModCommands)
 * @param {string[]} reservedIds the commands already in the menu (built-in ones first)
 * @param {(text: string) => void} send
 */
export function modCommandEntries(items, reservedIds, send) {
  const reserved = new Set(reservedIds);
  return (items || []).filter((item) => item && NAME.test(item.command || "") && !reserved.has(item.command))
    .map((item) => ({
      id: item.command,
      label: item.title || item.command,
      description: item.description || mark("Command of an interface mod"),
      argument: mark("Text for the template (optional)"),
      available: () => !appState.get("busy"),
      run: (/** @type {string | undefined} */ argument) => {
        const text = expandTemplate(item.template, placeholderValues(argument)).trim();
        if (text) send(text);
      },
    }));
}
