// @ts-check
/**
 * The card of a script graph's pause (carlegid_sdk.graph, PC-6.2), shown wherever the person is by
 * graph_pause_watch.js (loaded only when a pause waits). It is a permission dialog of the run's chat, always asked:
 *
 *   header    the graph, the step (before it runs / its result), the chat it belongs to, when the dialog expires
 *   question  the script's own words
 *   state     the graph's state, readable and collapsible, long values clipped (shown whole on request)
 *   changes   the keys the script lets the person edit, as a small form checked as the SDK checks it
 *             (graph_pause_schema.js); only the changed keys are sent
 *   decision  Approve (with the changes) or Reject (asks for an optional reason first)
 *
 * The answer goes through the existing permission endpoint (EngineClient.resolvePermission: allow_once with
 * {"edits"}, or deny with {"reason"}); it is never an "always allow", and nothing of it is remembered.
 * The script's texts and the state are other people's text: always shown as text, never as markup.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { describeSchema, fieldKind, readField, schemaOfValue, schemaProblems } from "./graph_pause_schema.js";
import { showToast } from "./toast.js";

const CLIP_CHARS = 280;                  // a longer value is clipped, with "Show the whole value"
const SDK_CLIPPED = 2003;                // the SDK shortened a value to 2000 characters + "..." (graph_approval.py)
const TEXTAREA_CHARS = 60;               // a longer text is edited in a text area
const PAUSE_ICON = '<rect x="6" y="5" width="4" height="14" rx="1.2"/><rect x="14" y="5" width="4" height="14" rx="1.2"/>';
let sequence = 0;

/**
 * @typedef {{ request_id: string, conversation_id: string, chat_title?: string, graph: string, node: string,
 *   when: string, question?: string, state?: Record<string, any>, editable?: string[],
 *   types?: Record<string, any>, expires_in_s?: number }} GraphPause
 * @typedef {{ client: any, openChat?: (id: string) => void, onSettled?: (id: string) => void }} CardOptions
 * @typedef {{ key: string, kind: string, schema: any, original: any, input: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement,
 *   error: HTMLElement, locked: boolean, field: HTMLElement }} EditField
 */

// ---------------------------------------------------------------------------
// The state
// ---------------------------------------------------------------------------

/** A value as text: a string as it is, anything else as compact JSON. */
const asText = (/** @type {any} */ value) => (typeof value === "string" ? value : JSON.stringify(value));

/** One value, clipped past CLIP_CHARS with a "Show the whole value" / "Show less" toggle. */
function valueView(/** @type {any} */ value) {
  const full = asText(value);
  const box = el("code.gp-value", { text: full.length > CLIP_CHARS ? full.slice(0, CLIP_CHARS) : full });
  if (full.length <= CLIP_CHARS) return el("div.gp-value-wrap", {}, [box]);
  const more = el("span.gp-more", { text: ` … ${t("{count} more characters", { count: full.length - CLIP_CHARS })}` });
  let open = false;
  const toggle = el("button.gp-link", {
    type: "button", text: t("Show the whole value"), "aria-expanded": "false",
    onclick: () => {
      open = !open;
      box.textContent = open ? full : full.slice(0, CLIP_CHARS);
      more.hidden = open;
      toggle.textContent = open ? t("Show less") : t("Show the whole value");
      toggle.setAttribute("aria-expanded", String(open));
    },
  });
  return el("div.gp-value-wrap", {}, [box, more, toggle]);
}

/** @param {Record<string, any>} state @param {Set<string>} editable */
function stateView(state, editable) {
  const keys = Object.keys(state);
  return el("details.gp-state", {}, [
    el("summary", {}, [el("span", { text: t("Current state") }), el("span.gp-count", { text: t("{count} keys", { count: keys.length }) })]),
    el("dl.gp-state-list", {}, keys.flatMap((key) => [
      el("dt", {}, [el("span", { text: key }), editable.has(key) ? el("span.gp-badge", { text: t("editable") }) : null]),
      el("dd", {}, [valueView(state[key])]),
    ])),
  ]);
}

// ---------------------------------------------------------------------------
// The changes
// ---------------------------------------------------------------------------

/** @param {string} key @param {any} schema @param {any} original @param {string} id @returns {EditField} */
function editField(key, schema, original, id) {
  const kind = fieldKind(schema);
  const locked = typeof original === "string" && original.length === SDK_CLIPPED && original.endsWith("...");
  const errorId = `${id}-error`;
  const common = { id, "aria-describedby": errorId, disabled: locked || undefined };
  /** @type {any} */
  let input;
  if (kind === "boolean") {
    input = el("input", { ...common, type: "checkbox" });
    input.checked = original === true;
  } else if (kind === "enum") {
    input = el("select", common, schema.enum.map((/** @type {any} */ option, /** @type {number} */ index) =>
      el("option", { value: String(index), text: asText(option) })));
    const at = schema.enum.findIndex((/** @type {any} */ option) => option === original);
    input.value = String(at < 0 ? 0 : at);
  } else if (kind === "json" || (kind === "string" && (String(original ?? "").length > TEXTAREA_CHARS || String(original ?? "").includes("\n")))) {
    const text = kind === "json" ? (original === undefined ? "" : JSON.stringify(original, null, 2)) : String(original ?? "");
    input = el(`textarea.gp-input${kind === "json" ? ".gp-json" : ""}`, { ...common, rows: Math.min(8, Math.max(2, text.split("\n").length)), value: text, spellcheck: false });
  } else {
    input = el("input.gp-input", { ...common, type: kind === "string" ? "text" : "number", step: kind === "integer" ? "1" : kind === "number" ? "any" : undefined,
      value: original === undefined || original === null ? "" : String(original) });
  }
  const error = el("span.gp-error", { id: errorId, role: "alert", hidden: true });
  const field = el("div.gp-field", {}, [
    el("label.gp-label", { for: id }, [el("span.gp-key", { text: key }), el("span.gp-type", { text: describeSchema(schema) })]),
    input,
    locked ? el("span.gp-note", { text: t("Too long to show in full here: change it in the script.") }) : null,
    error,
  ]);
  return { key, kind, schema, original, input, error, locked, field };
}

/** The field's value: {changed, value} or {problems}. @param {EditField} item */
function fieldValue(item) {
  if (item.locked) return { changed: false };
  let value;
  if (item.kind === "boolean") value = /** @type {HTMLInputElement} */ (item.input).checked;
  else if (item.kind === "enum") value = item.schema.enum[Number(item.input.value)];
  else {
    const raw = item.input.value;
    if (item.original === undefined && raw.trim() === "") return { changed: false };
    const read = readField(item.kind, raw, item.key);
    if (read.problem) return { problems: [read.problem] };
    value = read.value;
  }
  if (JSON.stringify(value) === JSON.stringify(item.original)) return { changed: false };
  const problems = schemaProblems(value, item.schema, item.key);
  return problems.length ? { problems } : { changed: true, value };
}

/** The changed keys, or null after marking the wrong ones (the first one focused). @param {EditField[]} fields */
function collectEdits(fields) {
  /** @type {Record<string, any>} */
  const edits = {};
  /** @type {EditField | null} */
  let first = null;
  for (const item of fields) {
    const result = fieldValue(item);
    item.error.hidden = !result.problems;
    item.error.textContent = (result.problems || []).join("; ");
    item.input.setAttribute("aria-invalid", String(Boolean(result.problems)));
    if (result.problems) item.field.classList.add("invalid");
    else item.field.classList.remove("invalid");
    if (result.problems && !first) first = item;
    if (result.changed) edits[item.key] = result.value;
  }
  if (first) {
    first.input.focus();
    return null;
  }
  return edits;
}

// ---------------------------------------------------------------------------
// The card
// ---------------------------------------------------------------------------

/** "Expires in N min" (null: no deadline known). @param {number | null} deadline */
function expiryText(deadline) {
  if (deadline === null) return "";
  const minutes = Math.floor((deadline - Date.now()) / 60000);
  return minutes >= 1 ? t("Expires in {minutes} min", { minutes }) : t("Expires in less than a minute");
}

/**
 * The card of one pause: {node, update(pause)} (update refreshes the expiry without touching the form).
 * @param {GraphPause} pause @param {CardOptions} options
 */
export function renderGraphPauseCard(pause, { client, openChat, onSettled }) {
  const id = `gp-${++sequence}`;
  const state = pause.state && typeof pause.state === "object" ? pause.state : {};
  const editable = (pause.editable || []).map(String);
  const types = pause.types || {};
  const fields = editable.map((key, index) => editField(key, types[key] || schemaOfValue(state[key]), state[key], `${id}-f${index}`));
  let deadline = typeof pause.expires_in_s === "number" ? Date.now() + pause.expires_in_s * 1000 : null;

  const expiry = el("span.gp-expiry", { text: expiryText(deadline) });
  const status = el("p.gp-status", { role: "status", "aria-live": "polite" });
  const reason = /** @type {HTMLInputElement} */ (el("input.gp-input", { id: `${id}-reason`, type: "text", maxlength: "500" }));
  const rejectBox = el("div.gp-reject", { hidden: true }, [
    el("label.gp-label.gp-reason-label", { for: `${id}-reason`, text: t("Reason (optional)") }), reason]);
  const body = el(`div.gp-body#${id}-body`, {}, [
    pause.question ? el("p.gp-question", { text: pause.question }) : null,
    Object.keys(state).length ? stateView(state, new Set(editable)) : null,
    fields.length ? el("fieldset.gp-changes", {}, [
      el("legend", { text: t("Your changes") }),
      el("p.gp-note", { text: t("Only the keys the script allows can be changed; the graph checks them again.") }),
      ...fields.map((item) => item.field),
    ]) : null,
    rejectBox,
    el("p.permission-hint.gp-hint", { text: t("This answer covers this pause only: nothing is remembered.") }),
    status,
  ]);

  const node = el("section.gp-card", { role: "region", "aria-labelledby": `${id}-title`, "data-request": pause.request_id });
  const busy = (/** @type {boolean} */ on) => node.querySelectorAll("button").forEach((button) => { button.disabled = on; });

  /** @param {string} decision @param {Record<string, any>} content @param {string} done */
  const send = async (decision, content, done) => {
    busy(true);
    status.textContent = t("Sending…");
    try {
      await client.resolvePermission(pause.request_id, decision, content);
    } catch (error) {
      busy(false);
      status.textContent = "";
      const gone = /** @type {any} */ (error)?.status === 404;
      showToast(gone ? t("This pause is no longer waiting.") : t("Answer not sent: {error}", { error: /** @type {Error} */ (error).message }),
        { error: !gone });
      if (gone) onSettled?.(pause.request_id);
      return;
    }
    node.classList.add("settled");
    node.classList.add(decision === "deny" ? "rejected" : "approved");
    status.textContent = done;
    onSettled?.(pause.request_id);
  };

  const approve = el("button.button.accent.gp-approve", {
    type: "button", text: t("Approve"),
    onclick: () => {
      const edits = collectEdits(fields);
      if (edits === null) {
        status.textContent = t("Fix the highlighted values first.");
        return;
      }
      send("allow_once", { edits }, t("Pause approved"));
    },
  });
  const confirmReject = el("button.button.danger.gp-confirm-reject", { type: "button", text: t("Confirm rejection"), hidden: true,
    onclick: () => send("deny", { reason: reason.value.trim() }, t("Pause rejected")) });
  const back = el("button.button.gp-back", { type: "button", text: t("Back"), hidden: true, onclick: () => showReject(false) });
  const reject = el("button.button.danger.gp-reject-start", { type: "button", text: t("Reject…"), onclick: () => showReject(true) });
  /** Reject asks for its reason first; Back returns to the choice. @param {boolean} on */
  function showReject(on) {
    rejectBox.hidden = !on;
    reject.hidden = on;
    approve.hidden = on;
    confirmReject.hidden = !on;
    back.hidden = !on;
    status.textContent = "";
    (on ? reason : reject).focus();
  }

  const actions = el("div.gp-actions", {}, [reject, back, el("span.gp-spacer"), confirmReject, approve]);
  const toggle = el("button.icon-button.gp-toggle", {
    type: "button", "aria-expanded": "true", "aria-controls": `${id}-body`, title: t("Collapse"), "aria-label": t("Collapse"),
    onclick: () => collapse(toggle.getAttribute("aria-expanded") === "true"),
  }, [icon(ICONS.chevronDown)]);
  /** @param {boolean} on */
  function collapse(on) {
    node.classList[on ? "add" : "remove"]("collapsed");
    body.hidden = on;
    actions.hidden = on;
    toggle.setAttribute("aria-expanded", String(!on));
    const label = on ? t("Expand") : t("Collapse");
    toggle.setAttribute("title", label);
    toggle.setAttribute("aria-label", label);
  }

  const step = pause.when === "after" ? t("After step {node}", { node: pause.node }) : t("Before step {node}", { node: pause.node });
  const header = el("header.gp-header", {}, [
    el("span.gp-mark", { "aria-hidden": "true" }, [el("span.gp-pulse"), icon(PAUSE_ICON)]),
    el("div.gp-heading", {}, [
      el("span.gp-eyebrow", { text: t("Graph paused") }),
      el("h2.gp-title", { id: `${id}-title` }, [el("span.gp-graph", { text: pause.graph }), el("span.gp-step", { text: step })]),
      el("div.gp-meta", {}, [
        openChat && pause.conversation_id ? el("button.gp-link.gp-chat", {
          type: "button", title: t("Open the chat"), text: pause.chat_title || t("Open the chat"),
          onclick: () => openChat(pause.conversation_id),
        }) : null,
        expiry,
      ]),
    ]),
    toggle,
  ]);
  node.append(header, body, actions);
  node.addEventListener("keydown", (/** @type {KeyboardEvent} */ event) => {
    if (event.key !== "Escape") return;
    if (!rejectBox.hidden) showReject(false);           // Escape leaves the reason first, then folds the card
    else if (!node.classList.contains("collapsed")) { collapse(true); toggle.focus(); }
  });

  return {
    node,
    collapse,
    /** @param {GraphPause} fresh */
    update(fresh) {
      if (typeof fresh.expires_in_s === "number") deadline = Date.now() + fresh.expires_in_s * 1000;
      expiry.textContent = expiryText(deadline);
      node.classList[deadline !== null && deadline - Date.now() < 120000 ? "add" : "remove"]("expiring");
    },
  };
}
