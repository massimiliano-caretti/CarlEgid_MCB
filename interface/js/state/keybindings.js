// @ts-check
/**
 * Keyboard shortcuts of the interface, rebindable by the user.
 *
 * Every rebindable action has a default combination (the shortcuts the interface always had); the user's own
 * combinations are an override map { actionId: "Ctrl+Shift+N" } kept in the preferences ("keybindings", saved in the
 * browser like the other interface preferences). An empty map = today's shortcuts exactly.
 *
 * A combination is written "Ctrl+Alt+Shift+Key" (modifiers in this order, the key last): "Ctrl" means Ctrl or Cmd
 * (Mac), as the interface always did. A combination without Ctrl or Alt only acts when the focus is on the page
 * itself (not while writing in a box): this is how "/" has always worked, and it keeps a plain letter from stealing
 * the typing.
 *
 * Esc, ↑ (edit the last message) and Shift+Enter are fixed: they belong to the message box and the dialogs.
 *
 * No DOM dependency: matching and conflict detection are tested with node.
 */

import { mark } from "../i18n/index.js";

// Rebindable actions: main.js maps each id to what it does
export const ACTIONS = [
  { id: "newChat", keys: "Ctrl+Shift+O", description: mark("New chat") },
  { id: "archive", keys: "Ctrl+K", description: mark("Chat archive") },
  { id: "search", keys: "Ctrl+F", description: mark("Search in this chat") },
  { id: "copyLast", keys: "Ctrl+Shift+C", description: mark("Copy the last answer") },
  { id: "captureWindow", keys: "Ctrl+Alt+S", description: mark("Capture a window into the message (the browser asks which)") },
  { id: "focusComposer", keys: "/", description: mark("Write (from the page), then the commands of this list") },
  // UNS-19: the browser's own print stays in its menu, in the palette ("Print this page") and back on Ctrl+P if rebound
  { id: "palette", keys: "Ctrl+P", description: mark("Command palette: go to a chat, a page, a setting, a command or a model") },
];

// Actions whose code loads on demand (the command palette): the module that owns one registers it once it is loaded,
// so main.js does not grow; an action not registered yet does nothing (the browser keeps the key)
const LAZY_ACTIONS = new Map();

/** Registers what a rebindable action does (its id is in ACTIONS); run() returns true when it handled the key. */
export function registerAction(id, run) {
  LAZY_ACTIONS.set(id, run);
}

/** What a registered action does, or a no-op that leaves the key to the browser. */
export function lazyAction(id) {
  return LAZY_ACTIONS.get(id) || (() => false);
}

// Fixed keys, listed in "/help" after the rebindable ones
export const FIXED_SHORTCUTS = [
  { keys: "Ctrl+Shift+A", description: mark("Show or hide the artifact panel") },
  { keys: "Ctrl+.", description: mark("Artifact panel: switch between Preview and Code") },
  { keys: "Esc", description: mark("In the artifact panel: close its menu, leave full screen, then close the panel") },
  { keys: "Esc", description: mark("Stop the answer, or cancel the edit of a message") },
  { keys: "↑", description: mark("In an empty box: edit your last message") },
  { keys: "Shift+Enter", description: mark("New line in the message") },
];

// Keys that can never be bound: they are the fixed ones above, or the browser / screen reader needs them
const RESERVED_KEYS = new Set(["Escape", "Esc", "Tab", "Enter", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"]);
const MODIFIER_KEYS = new Set(["Control", "Shift", "Alt", "Meta", "AltGraph", "CapsLock", "OS"]);
const KEY_NAMES = { " ": "Space" };

/** The key part of a combination from a KeyboardEvent.key ("o" -> "O", " " -> "Space", "F2" stays). */
function keyName(key) {
  if (KEY_NAMES[key]) return KEY_NAMES[key];
  return key.length === 1 ? key.toUpperCase() : key;
}

/** The parts of a combination: { ctrl, alt, shift, key } (key upper-cased when it is one character). */
export function parseCombo(combo) {
  const parts = String(combo || "").split("+");
  // "Ctrl++" (the plus key): the last part is empty after the split
  const key = parts[parts.length - 1] === "" && parts.length > 1 ? "+" : parts.pop();
  const modifiers = new Set(parts.filter(Boolean).map((part) => part.toLowerCase()));
  return { ctrl: modifiers.has("ctrl") || modifiers.has("cmd"), alt: modifiers.has("alt"), shift: modifiers.has("shift"), key: keyName(key || "") };
}

/** Canonical text of a combination ("shift+ctrl+o" -> "Ctrl+Shift+O"); "" when it has no key. */
export function normalizeCombo(combo) {
  const parsed = parseCombo(combo);
  if (!parsed.key) return "";
  return [parsed.ctrl && "Ctrl", parsed.alt && "Alt", parsed.shift && "Shift", parsed.key].filter(Boolean).join("+");
}

/** The combination of a keydown event ("" for a lone modifier). Shift is left out of a printable symbol ("/", "?"). */
export function comboFromEvent(event) {
  if (!event || MODIFIER_KEYS.has(event.key)) return "";
  const ctrl = Boolean(event.ctrlKey || event.metaKey);
  const symbol = event.key.length === 1 && !/[a-z0-9]/i.test(event.key);
  return [ctrl && "Ctrl", event.altKey && "Alt", event.shiftKey && !symbol && "Shift", keyName(event.key)].filter(Boolean).join("+");
}

/** Whether a keydown event is this combination. */
export function eventMatches(event, combo) {
  const wanted = normalizeCombo(combo);
  return Boolean(wanted) && comboFromEvent(event) === wanted;
}

/** True when the combination needs no Ctrl / Alt: it acts only with the focus on the page itself. */
export function isPlainCombo(combo) {
  const parsed = parseCombo(combo);
  return !parsed.ctrl && !parsed.alt;
}

/** Why a combination cannot be used ("" = it can): empty, a reserved key, or a plain letter/digit. */
export function invalidReason(combo) {
  const parsed = parseCombo(combo);
  if (!parsed.key) return mark("Press a key combination");
  if (RESERVED_KEYS.has(parsed.key)) return mark("This key is reserved for the message box and the dialogs");
  if (!parsed.ctrl && !parsed.alt && /^[A-Z0-9]$/.test(parsed.key)) return mark("Add Ctrl or Alt: a plain letter or digit would be typed");
  return "";
}

/** The combination of every action: the user's override when valid, else the default. */
export function effectiveBindings(overrides = {}) {
  const bindings = {};
  for (const action of ACTIONS) {
    const custom = overrides && typeof overrides[action.id] === "string" ? normalizeCombo(overrides[action.id]) : "";
    bindings[action.id] = custom && !invalidReason(custom) ? custom : normalizeCombo(action.keys);
  }
  return bindings;
}

/** The actions that share a combination: [{ keys, actions: [id, id] }] (empty = no conflict). */
export function findConflicts(bindings) {
  const byCombo = new Map();
  for (const [id, combo] of Object.entries(bindings)) {
    if (!combo) continue;
    if (!byCombo.has(combo)) byCombo.set(combo, []);
    byCombo.get(combo).push(id);
  }
  return [...byCombo.entries()].filter(([, ids]) => ids.length > 1).map(([keys, actions]) => ({ keys, actions }));
}

/**
 * The override map after binding `actionId` to `combo`: { overrides, error, conflict }. A combination already used by
 * another action is refused (error + the action it conflicts with) and the map is returned unchanged; binding the
 * default combination removes the override.
 */
export function rebind(overrides, actionId, combo) {
  const current = { ...(overrides || {}) };
  const action = ACTIONS.find((item) => item.id === actionId);
  if (!action) return { overrides: current, error: mark("Unknown shortcut") };
  const wanted = normalizeCombo(combo);
  const reason = invalidReason(wanted);
  if (reason) return { overrides: current, error: reason };
  const bindings = effectiveBindings(current);
  const taken = Object.entries(bindings).find(([id, keys]) => id !== actionId && keys === wanted);
  if (taken) return { overrides: current, error: mark("Already used by another shortcut"), conflict: taken[0] };
  if (wanted === normalizeCombo(action.keys)) delete current[actionId];
  else current[actionId] = wanted;
  return { overrides: current, error: "" };
}

/** The rows of "/help": the rebindable shortcuts with the user's combinations, then the fixed keys. */
export function shortcutRows(overrides = {}) {
  const bindings = effectiveBindings(overrides);
  return [
    ...ACTIONS.map((action) => ({ id: action.id, keys: bindings[action.id], description: action.description,
      custom: bindings[action.id] !== normalizeCombo(action.keys) })),
    ...FIXED_SHORTCUTS,
  ];
}
