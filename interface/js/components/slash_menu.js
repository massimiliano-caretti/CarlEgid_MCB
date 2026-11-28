/**
 * "/" command menu of the message box (like the slash commands of Claude Code in VS Code).
 *
 * Typing "/" at the start of an empty box opens a list of commands above the box; what follows the "/" filters it
 * (prefix matches first). Arrows move, Enter or Tab choose, Escape closes it (the same text then goes as a normal
 * message, so a path such as "/home/me/notes.txt" is never swallowed: with no matching command the menu is not shown).
 *
 * A command runs at once ("/memory"), lists its options as a second level ("/effort" -> fast, normal, ...) or takes
 * free text ("/new Budget 2026"). The commands themselves are defined in slash_commands.js; this file is the menu
 * and the parsing (pure functions, tested in node), with no reference to the rest of the interface.
 */

import { t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";

// "/", "/pl", "/effort de", "/new Budget 2026", "/frontend:test unit": a single line, a name of letters, digits, "-",
// "_" and ":" (the namespace of a file command), an optional argument. "/home/me/file" (a second "/"), "hello" and a
// multi-line text are not commands.
const SLASH_INPUT = /^\/([a-z0-9_:-]*)(?:[ \t]+(.*))?$/i;

/** The translated description of a command; descriptionParams() fills its placeholders (e.g. the user's own keys). */
export function describeCommand(command) {
  return t(command.description, command.descriptionParams ? command.descriptionParams() : undefined);
}

/** {name, argument} of a box text that may be a command, else null. argument is null until a space is typed. */
export function parseSlashInput(value) {
  const match = SLASH_INPUT.exec(value || "");
  if (!match) return null;
  return { name: match[1].toLowerCase(), argument: match[2] === undefined ? null : match[2].trim() };
}

// "@", "@rev": the name of a custom agent being typed at the start of the box (one word, nothing after it yet)
const MENTION_INPUT = /^@([a-z0-9_-]*)$/i;

/** {name, argument: null} while an "@agent" is typed at the start of the box, else null (the agent menu). */
export function parseMentionInput(value) {
  const match = MENTION_INPUT.exec(value || "");
  return match ? { name: match[1].toLowerCase(), argument: null } : null;
}

/** The commands matching a typed name: the ones whose id starts with it first, then the ones containing it. */
export function matchCommands(commands, name) {
  const query = (name || "").toLowerCase();
  const usable = commands.filter((command) => !command.available || command.available());
  if (!query) return usable;
  const starts = usable.filter((command) => command.id.startsWith(query));
  const contains = usable.filter((command) => !command.id.startsWith(query)
    && (command.id.includes(query) || t(command.label).toLowerCase().includes(query)));
  return [...starts, ...contains];
}

/** The options of a command matching the typed argument (by value, then by label), all when nothing is typed. */
export function matchOptions(options, argument) {
  const query = (argument || "").toLowerCase();
  if (!query) return options;
  const starts = options.filter((option) => String(option.value).toLowerCase().startsWith(query));
  const contains = options.filter((option) => !starts.includes(option)
    && (String(option.value).toLowerCase().includes(query) || t(option.label).toLowerCase().includes(query)));
  return [...starts, ...contains];
}

export class SlashMenu {
  /**
   * @param {{ textarea: HTMLTextAreaElement, container: HTMLElement, commands: () => object[],
   *           onRun?: () => void, prefix?: string, parse?: Function, label?: string }} options
   *   commands: the command descriptors ({ id, label, description, run(argument), options?(), argument?, available?,
   *             initialArgument?() — the free text the box starts with when the command is chosen })
   *   onRun: called after a command ran (the box is emptied by the menu before)
   *   prefix / parse / label: the same menu for "@agent" mentions (prefix "@", parseMentionInput)
   */
  constructor({ textarea, container, commands, onRun = null, prefix = "/", parse = parseSlashInput, label = "Commands" }) {
    this.textarea = textarea;
    this.commands = commands;
    this.onRun = onRun;
    this.prefix = prefix;
    this.parse = parse;
    this.root = el("div.slash-menu", { role: "listbox", "aria-label": t(label), hidden: true });
    this.items = [];                // { node, command?, option? } in the order shown
    this.active = -1;
    this.command = null;            // the command whose options (or free text) are being chosen
    this.dismissedFor = null;       // the box text for which Escape closed the menu (it reopens when the text changes)
    container.append(this.root);
    textarea.setAttribute("aria-haspopup", "listbox");
    textarea.setAttribute("aria-expanded", "false");
    // The pointer must not take the focus away from the box (the click would close the menu first)
    this.root.addEventListener("mousedown", (event) => event.preventDefault());
  }

  get open() {
    return !this.root.hidden;
  }

  /** Reads the box again: opens, filters or closes the menu according to its text. */
  refresh() {
    const value = this.textarea.value;
    const parsed = this.parse(value);
    if (!parsed || value === this.dismissedFor) return this.close();
    const commands = this.commands() || [];
    this.command = null;
    let rows = [];
    if (parsed.argument !== null) {
      const command = commands.find((item) => item.id === parsed.name && (!item.available || item.available()));
      if (!command) return this.close();
      this.command = command;
      if (command.options) {
        rows = matchOptions(command.options(), parsed.argument).map((option) => ({ option }));
      } else if (command.argument) {
        rows = [{ hint: t("{argument}: type it and press Enter", { argument: t(command.argument) }) }];
      } else {
        return this.close();            // "/memory something": not a command any more
      }
    } else {
      rows = matchCommands(commands, parsed.name).map((command) => ({ command }));
    }
    if (!rows.length) return this.close();
    this.render(rows);
  }

  render(rows) {
    clear(this.root);
    this.items = [];
    if (this.command) {
      this.root.append(el("div.slash-heading", { text: `${this.prefix}${this.command.id} · ${describeCommand(this.command)}` }));
    }
    rows.forEach((row, index) => {
      if (row.hint) {
        this.root.append(el("div.slash-hint", { text: row.hint }));
        return;
      }
      const node = row.command
        ? el("button.slash-item", { type: "button", role: "option", id: `slash-item-${index}` }, [
          el("span.slash-name", { text: `${this.prefix}${row.command.id}` }),
          el("span.slash-description", { text: describeCommand(row.command) }),
        ])
        : el("button.slash-item", { type: "button", role: "option", id: `slash-item-${index}`, title: row.option.title ? t(row.option.title) : null }, [
          el("span.slash-name", { text: t(row.option.label) }),
          row.option.detail ? el("span.slash-description", { text: row.option.detail }) : null,
        ]);
      const item = { node, command: row.command, option: row.option };
      node.addEventListener("click", () => this.choose(item));
      node.addEventListener("mousemove", () => this.setActive(this.items.indexOf(item)));
      this.items.push(item);
      this.root.append(node);
    });
    this.root.hidden = false;
    this.textarea.setAttribute("aria-expanded", "true");
    this.setActive(this.items.length ? 0 : -1);
  }

  setActive(index) {
    this.active = index;
    this.items.forEach((item, position) => {
      const on = position === index;
      item.node.setAttribute("aria-selected", String(on));
      item.node.classList.toggle("active", on);
      if (on) item.node.scrollIntoView?.({ block: "nearest" });
    });
    if (index >= 0) this.textarea.setAttribute("aria-activedescendant", this.items[index].node.id);
    else this.textarea.removeAttribute?.("aria-activedescendant");
  }

  close() {
    if (!this.root.hidden) {
      this.root.hidden = true;
      this.textarea.setAttribute("aria-expanded", "false");
      this.textarea.removeAttribute?.("aria-activedescendant");
    }
    this.items = [];
    this.active = -1;
    this.command = null;
  }

  /** Escape: closed for this text; it opens again as soon as the text changes. */
  dismiss() {
    this.dismissedFor = this.textarea.value;
    this.close();
  }

  /**
   * Keys of the box while the menu is open: arrows move, Enter/Tab choose, Escape closes.
   * True when the key was used by the menu (the box must not act on it).
   */
  handleKeydown(event) {
    if (!this.open || event.isComposing) return false;
    const { key } = event;
    if (key === "ArrowDown" || key === "ArrowUp") {
      if (!this.items.length) return false;
      event.preventDefault();
      const step = key === "ArrowDown" ? 1 : -1;
      this.setActive((this.active + step + this.items.length) % this.items.length);
      return true;
    }
    if (key === "Escape") {
      event.preventDefault();
      this.dismiss();
      return true;
    }
    if ((key === "Enter" && !event.shiftKey) || key === "Tab") {
      if (this.active >= 0 && this.items[this.active]) {
        event.preventDefault();
        this.choose(this.items[this.active]);
        return true;
      }
      if (key === "Enter" && this.command?.argument) {              // "/new Budget 2026" + Enter
        event.preventDefault();
        this.run(this.command, this.parse(this.textarea.value)?.argument || "");
        return true;
      }
    }
    return false;
  }

  /** A command of the list or an option of the second level. */
  choose(item) {
    if (item.option) return this.run(this.command, item.option.value);
    const command = item.command;
    if (command.options || command.argument) {
      // Second level: the box shows "/name " and the menu lists the options (or waits for the free text); a command
      // may start the free text with a value to edit ("/rename" -> the current name of the chat)
      const initial = command.argument && command.initialArgument ? String(command.initialArgument() || "") : "";
      this.setBoxText(`${this.prefix}${command.id} ${initial}`);
      this.refresh();
      return;
    }
    this.run(command, null);
  }

  run(command, argument) {
    this.dismissedFor = null;
    this.close();
    this.setBoxText("");
    command.run(argument);
    if (this.onRun) this.onRun();
  }

  setBoxText(text) {
    this.textarea.value = text;
    this.textarea.setSelectionRange?.(text.length, text.length);
    this.textarea.dispatchEvent?.(new Event("input", { bubbles: true }));
  }
}
