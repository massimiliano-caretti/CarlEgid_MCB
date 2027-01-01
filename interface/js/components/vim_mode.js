/**
 * Optional vim mode of the message box (Settings > Interface; off by default).
 *
 * Two modes: INSERT (the box works as always: the mode the box starts in) and NORMAL (Esc from INSERT). In NORMAL:
 *   motions   h l j k · w b e · 0 ^ $ · gg G (a count before them repeats: 3w)
 *   edits     x X · dd D · dw cw · cc C · yy p P · u (undo)
 *   to INSERT i a I A o O (and the c... edits)
 * Enter still sends the message, Ctrl/Cmd/Alt combinations still reach the shortcuts, the arrows still move.
 *
 * Esc: from INSERT it goes to NORMAL and goes no further; in NORMAL it is left to the page as before (stop the answer,
 * cancel the edit of a message). With a dialog open the box never takes Esc: the dialog closes as always. The "/" and
 * "@" menus of the box keep their own keys (the composer asks them first).
 *
 * vimKey() is a pure function over { value, cursor, mode, pending, count, register, undo } (tested with node);
 * VimMode applies it to the textarea.
 */

import { t } from "../i18n/index.js";

const MAX_UNDO = 100;

function lineStart(value, pos) {
  return value.lastIndexOf("\n", pos - 1) + 1;
}

function lineEnd(value, pos) {
  const end = value.indexOf("\n", pos);
  return end < 0 ? value.length : end;
}

/** Last position a NORMAL cursor may take on the line of pos (on the last character; the start of an empty line). */
function lastChar(value, pos) {
  const start = lineStart(value, pos);
  return Math.max(start, lineEnd(value, pos) - 1);
}

function charClass(ch) {
  if (ch === undefined || /\s/.test(ch)) return 0;
  return /\w/.test(ch) ? 1 : 2;
}

function nextWordStart(value, pos) {
  let i = pos;
  const start = charClass(value[i]);
  if (start) while (i < value.length && charClass(value[i]) === start) i += 1;
  while (i < value.length && charClass(value[i]) === 0) i += 1;
  return Math.min(i, value.length);
}

function previousWordStart(value, pos) {
  let i = pos - 1;
  while (i > 0 && charClass(value[i]) === 0) i -= 1;
  const cls = charClass(value[i]);
  while (i > 0 && charClass(value[i - 1]) === cls && cls !== 0) i -= 1;
  return Math.max(0, i);
}

function wordEnd(value, pos) {
  let i = pos + 1;
  while (i < value.length && charClass(value[i]) === 0) i += 1;
  const cls = charClass(value[i]);
  while (i + 1 < value.length && charClass(value[i + 1]) === cls) i += 1;
  return Math.min(i, Math.max(0, value.length - 1));
}

/** End (exclusive) of "cw": the rest of the word under the cursor (on blanks: the blanks), never the next word. */
function changeWordEnd(value, pos) {
  const cls = charClass(value[pos]);
  let i = pos;
  while (i + 1 < value.length && value[i + 1] !== "\n" && charClass(value[i + 1]) === cls) i += 1;
  return i + 1;
}

function verticalMove(value, pos, down) {
  const start = lineStart(value, pos);
  const column = pos - start;
  if (down) {
    const end = lineEnd(value, pos);
    if (end >= value.length) return pos;
    const next = end + 1;
    return Math.min(next + column, lastChar(value, next));
  }
  if (start === 0) return pos;
  const previous = lineStart(value, start - 1);
  return Math.min(previous + column, lastChar(value, previous));
}

const MOTIONS = {
  h: (v, c) => Math.max(lineStart(v, c), c - 1),
  Backspace: (v, c) => Math.max(lineStart(v, c), c - 1),
  l: (v, c) => Math.min(lastChar(v, c), c + 1),
  " ": (v, c) => Math.min(lastChar(v, c), c + 1),
  j: (v, c) => verticalMove(v, c, true),
  k: (v, c) => verticalMove(v, c, false),
  0: (v, c) => lineStart(v, c),
  "^": (v, c) => { const s = lineStart(v, c); const m = v.slice(s, lineEnd(v, c)).search(/\S/); return m < 0 ? s : s + m; },
  $: (v, c) => lastChar(v, c),
  w: (v, c) => nextWordStart(v, c),
  b: (v, c) => previousWordStart(v, c),
  e: (v, c) => wordEnd(v, c),
  G: (v) => lineStart(v, v.length),
};

// With an operator (d c y) some motions reach one further, or stop at the end of the line, as in vim:
// "dl" / "x" take the character, "dw" stays on its line, "cw" works like "ce", "d$" takes the whole rest of the line
const OPERATOR_MOTIONS = {
  l: (v, c) => Math.min(lineEnd(v, c), c + 1),
  " ": (v, c) => Math.min(lineEnd(v, c), c + 1),
  w: (v, c, op) => (op === "c" ? changeWordEnd(v, c) : Math.min(nextWordStart(v, c), lineEnd(v, c))),
  e: (v, c) => wordEnd(v, c) + 1,
  $: (v, c) => lineEnd(v, c),
};

/** A fresh state for a box: INSERT mode, cursor where the box has it. */
export function vimState(value = "", cursor = 0) {
  return { value, cursor, mode: "insert", pending: "", count: "", register: { text: "", linewise: false }, undo: [] };
}

function withUndo(state) {
  return [...state.undo, { value: state.value, cursor: state.cursor }].slice(-MAX_UNDO);
}

/**
 * One key in the current state: { state, handled }. handled = false leaves the key to the box / the page (INSERT
 * typing, Enter, the arrows, Esc in NORMAL with nothing pending).
 */
export function vimKey(previous, key) {
  const state = { ...previous };
  const { value } = state;
  const done = (patch) => ({ state: { ...state, pending: "", count: "", ...patch }, handled: true });

  if (state.mode === "insert") {
    if (key !== "Escape") return { state, handled: false };
    // Like vim: leaving INSERT puts the cursor on the character before it (not past the start of the line)
    const cursor = state.cursor > lineStart(value, state.cursor) ? state.cursor - 1 : state.cursor;
    return done({ mode: "normal", cursor });
  }

  if (key === "Escape") {
    if (state.pending || state.count) return done({});
    return { state, handled: false };
  }
  if (/^[1-9]$/.test(key) || (key === "0" && state.count)) return { state: { ...state, count: state.count + key }, handled: true };
  const count = Math.max(1, Math.min(999, Number(state.count) || 1));
  const repeat = (fn, start) => { let c = start; for (let i = 0; i < count; i += 1) c = fn(value, c); return c; };

  // Operators waiting for their motion: d c y g
  if (state.pending) {
    const op = state.pending;
    if (op === "g") return key === "g" ? done({ cursor: 0 }) : done({});
    const line = key === op;                               // dd cc yy
    if (line) {
      const start = lineStart(value, state.cursor);
      let end = state.cursor;
      for (let i = 0; i < count; i += 1) end = lineEnd(value, end) + (i < count - 1 ? 1 : 0);
      end = Math.min(end, value.length);
      const text = value.slice(start, end);
      if (op === "y") return done({ register: { text, linewise: true } });
      if (op === "c") return done({ value: value.slice(0, start) + value.slice(end), cursor: start, mode: "insert", register: { text, linewise: true }, undo: withUndo(state) });
      // dd: the lines and their line break go
      const from = end < value.length ? start : Math.max(0, start - 1);
      const to = end < value.length ? end + 1 : end;
      const rest = value.slice(0, from) + value.slice(to);
      return done({ value: rest, cursor: Math.min(from === start ? start : lineStart(rest, from), rest.length), register: { text, linewise: true }, undo: withUndo(state) });
    }
    const motion = OPERATOR_MOTIONS[key] ? (v, c) => OPERATOR_MOTIONS[key](v, c, op) : MOTIONS[key];
    if (!motion || key === "j" || key === "k" || key === "G") return done({});
    const target = repeat(motion, state.cursor);
    const from = Math.min(state.cursor, target);
    const to = Math.max(state.cursor, target);
    const text = value.slice(from, to);
    if (op === "y") return done({ register: { text, linewise: false }, cursor: from });
    const rest = value.slice(0, from) + value.slice(to);
    return done({ value: rest, cursor: op === "c" ? from : Math.min(from, lastChar(rest, from)), mode: op === "c" ? "insert" : "normal",
      register: { text, linewise: false }, undo: withUndo(state) });
  }

  if (MOTIONS[key] && key !== "G") return done({ cursor: repeat(MOTIONS[key], state.cursor) });
  switch (key) {
    case "G": return done({ cursor: MOTIONS.G(value) });
    case "d": case "c": case "y": case "g": return { state: { ...state, pending: key }, handled: true };
    case "i": return done({ mode: "insert" });
    case "a": return done({ mode: "insert", cursor: Math.min(lineEnd(value, state.cursor), state.cursor + (value[state.cursor] && value[state.cursor] !== "\n" ? 1 : 0)) });
    case "I": return done({ mode: "insert", cursor: MOTIONS["^"](value, state.cursor) });
    case "A": return done({ mode: "insert", cursor: lineEnd(value, state.cursor) });
    case "o": { const end = lineEnd(value, state.cursor); return done({ value: `${value.slice(0, end)}\n${value.slice(end)}`, cursor: end + 1, mode: "insert", undo: withUndo(state) }); }
    case "O": { const start = lineStart(value, state.cursor); return done({ value: `${value.slice(0, start)}\n${value.slice(start)}`, cursor: start, mode: "insert", undo: withUndo(state) }); }
    case "x": case "X": {
      const start = lineStart(value, state.cursor);
      const end = lineEnd(value, state.cursor);
      const from = key === "x" ? state.cursor : Math.max(start, state.cursor - count);
      const to = key === "x" ? Math.min(end, state.cursor + count) : state.cursor;
      if (from >= to) return done({});
      const rest = value.slice(0, from) + value.slice(to);
      return done({ value: rest, cursor: Math.min(from, lastChar(rest, from)), register: { text: value.slice(from, to), linewise: false }, undo: withUndo(state) });
    }
    case "D": case "C": {
      const end = lineEnd(value, state.cursor);
      const rest = value.slice(0, state.cursor) + value.slice(end);
      return done({ value: rest, cursor: key === "C" ? state.cursor : Math.min(state.cursor, lastChar(rest, state.cursor)),
        mode: key === "C" ? "insert" : "normal", register: { text: value.slice(state.cursor, end), linewise: false }, undo: withUndo(state) });
    }
    case "p": case "P": {
      const { text, linewise } = state.register;
      if (!text) return done({});
      if (linewise) {
        const at = key === "p" ? lineEnd(value, state.cursor) : lineStart(value, state.cursor);
        const insert = key === "p" ? `\n${text}` : `${text}\n`;
        return done({ value: value.slice(0, at) + insert + value.slice(at), cursor: key === "p" ? at + 1 : at, undo: withUndo(state) });
      }
      const at = key === "p" && value[state.cursor] && value[state.cursor] !== "\n" ? state.cursor + 1 : state.cursor;
      return done({ value: value.slice(0, at) + text + value.slice(at), cursor: at + text.length - 1, undo: withUndo(state) });
    }
    case "u": {
      if (!state.undo.length) return done({});
      const last = state.undo[state.undo.length - 1];
      return done({ value: last.value, cursor: Math.min(last.cursor, Math.max(0, last.value.length - 1)), undo: state.undo.slice(0, -1) });
    }
    default:
      // Any other printable key does nothing in NORMAL (it must not be typed); the others go on (Enter, arrows, Tab)
      return key.length === 1 ? done({}) : { state, handled: false };
  }
}

/** The vim layer of the message box: on when the "vimMode" preference is on. */
export class VimMode {
  /** @param {HTMLTextAreaElement} textarea  @param {{ onChange: Function, dialogOpen: Function }} hooks */
  constructor(textarea, { onChange, dialogOpen }) {
    this.textarea = textarea;
    this.onChange = onChange;
    this.dialogOpen = dialogOpen;
    this.enabled = false;
    this.state = vimState();
    this.indicator = document.createElement("span");
    this.indicator.className = "vim-indicator";
    this.indicator.hidden = true;
  }

  setEnabled(on) {
    this.enabled = Boolean(on);
    this.state = vimState(this.textarea.value, this.textarea.selectionStart || 0);
    this.render();
  }

  render() {
    this.indicator.hidden = !this.enabled;
    this.indicator.textContent = this.state.mode === "normal" ? t("NORMAL") : t("INSERT");
    this.textarea.classList.toggle("vim-normal", this.enabled && this.state.mode === "normal");
  }

  /** The composer's keydown: true when vim used the key (the composer then does nothing else with it). */
  handleKeydown(event) {
    if (!this.enabled || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return false;
    if (event.key === "Escape" && this.dialogOpen()) return false;            // the dialog closes, as always
    // The box may have changed meanwhile (typing in INSERT, a template, a click): the state follows it
    const current = { ...this.state, value: this.textarea.value, cursor: this.textarea.selectionStart || 0 };
    const { state, handled } = vimKey(current, event.key);
    if (!handled) return false;
    event.preventDefault();
    event.stopPropagation();                                                   // Esc to NORMAL does not stop the answer
    const changed = state.value !== this.textarea.value;
    this.state = state;
    if (changed) this.textarea.value = state.value;
    this.textarea.setSelectionRange(state.cursor, state.cursor);
    this.render();
    if (changed) this.onChange();
    return true;
  }

  /** After a message is sent (or the box is emptied from outside): back to INSERT, like a new box. */
  reset() {
    if (!this.enabled) return;
    this.state = vimState(this.textarea.value, this.textarea.selectionStart || 0);
    this.render();
  }
}
