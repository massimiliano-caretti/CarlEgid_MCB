// @ts-check
/**
 * The chat inside an artifact (docs/ARTIFACTS.md §7 "The chat inside an artifact"): a pane on the LEFT of the artifact
 * view, like a design tool's, in every view of an artifact the user may change (the artifacts page's full view, the
 * panel beside a chat, an artifact shared with his account as an editor).
 *
 *   conversation  the artifact's OWN chat (GET / POST /api/artifacts/{id}/chat: one per artifact and account, made at
 *                 the first message), so its history reopens with the artifact; every message carries artifact_id
 *                 (and the selection asked about), so the engine shows the model the CURRENT version as numbered
 *                 state and the kind's edit operations (engine/assistant/artifacts/chat_turn.py, edits/)
 *   streaming     POST /api/chat through client.streamChat; Stop aborts it and tells the engine (client.stop); a
 *                 published version moves the view at once (onPublished -> the viewer's latest(): change highlight,
 *                 the version arrows grow)
 *   composer      text (Enter sends, Shift+Enter a new line), Attach (files uploaded to the artifact's chat), Send /
 *                 Stop; the kind's suggestion chips (artifact_chat_suggestions.js) while the chat is empty
 *   layout        collapsible (a narrow strip with the chat icon), resizable with the handle on its right edge (the
 *                 width is remembered); under PHONE_WIDTH a bottom sheet over the page (its head opens / closes it)
 *   selection     while the pane is open, the page's "Ask CarlEgid" over a selection goes into ITS message box (the
 *                 classic chat's chip leaves it: artifact_chat_chip.js checks paneTakesSelection)
 * The classic path (the chip in the chat's message box beside the panel) keeps working as before.
 */

import { currentLanguage, t, tEngine } from "../i18n/index.js";
import { titleOf } from "./artifact_noun.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";
import { canEdit, kindOf } from "./artifacts_api.js";
import { createThread } from "./artifact_chat_thread.js";
import { chipText, needsMore, suggestionsFor } from "./artifact_chat_suggestions.js";
import { actionText, selectionQuote, QUICK_ACTIONS, MAX_SELECTION_CHARS } from "./artifact_chat_chip.js";
import { modeOf } from "./permission_mode.js";

export const WIDTH_KEY = "carlegid.artifactChatWidth";
export const OPEN_KEY = "carlegid.artifactChatOpen";
export const MIN_WIDTH = 260;
export const MAX_WIDTH = 640;
const PHONE_WIDTH = 768;
const SELECTION_EVENT = "carlegid:artifact-selection";
const MAX_FILES = 10;

/** True when an open chat pane of this artifact takes the page's selection (the classic chip then leaves it). */
export function paneTakesSelection(artifactId, root = typeof document !== "undefined" ? document : null) {
  const id = String(artifactId || "");
  return Boolean(id && [...(root?.querySelectorAll?.(".artifact-chat-pane:not(.collapsed)") || [])]
    .some((node) => node.getAttribute("data-artifact-id") === id));
}

function stored(key, fallback) {
  try { const value = localStorage.getItem(key); return value === null ? fallback : value; } catch (_) { return fallback; }
}
function store(key, value) { try { localStorage.setItem(key, String(value)); } catch (_) { /* private window */ } }

/** A width kept within [MIN_WIDTH, MAX_WIDTH] and half the view. */
export function clampChatWidth(width, viewWidth = 1280) {
  const max = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(viewWidth / 2)));
  return Math.round(Math.min(max, Math.max(MIN_WIDTH, Number(width) || 0)));
}

function phone() {
  return typeof window !== "undefined" && Number(window.innerWidth) > 0 && window.innerWidth < PHONE_WIDTH;
}

/** The fields of the chat turn, as the classic chat sends them (chat_controller.js), for this artifact. */
export function turnPayload({ chatId, text, attachmentIds, artifactId, selection, action, element = null }) {
  const preferences = appState.get("preferences") || {};
  const model = preferences.model || appState.get("config")?.default_model || null;
  return {
    conversation_id: chatId, message: text, attachment_ids: attachmentIds, model, think: false,
    effort: preferences.effort || "auto", language: currentLanguage(), profile: preferences.profile,
    persona: preferences.persona || null, computer_access: preferences.computerAccess, full_access: preferences.fullAccess,
    permission_mode: modeOf(preferences), artifact_id: artifactId,
    self_note: false,              // the persona's self off for the pane's turns only (the engine checks it too)
    ...(selection ? { artifact_selection: selection.slice(0, MAX_SELECTION_CHARS) } : {}),
    ...(selection && action ? { artifact_action: action } : {}),
    ...(element ? { artifact_element: element } : {}),
  };
}

/**
 * Mounts the pane. Returns {element, isOpen, setOpen(on), toggle(), setArtifact(record), ask(text, element), destroy()}.
 * @param {{client: any, artifact: any, docked?: boolean, onPublished: (version: number|null) => any, onToggle?: (open: boolean) => void}} options
 */
export function mountChatPane({ client, artifact, docked = false, onPublished, onToggle }) {
  let record = artifact;
  let chatId = null;
  let loading = null;           // the history, read once (a promise)
  let running = null;            // {controller, answer}
  /** @type {any[]} */
  let files = [];
  let selection = "";
  let action = "";
  let pointed = null;            // the element pointed at in the page (artifact_pick.js), sent with the next message
  // open at first in the full view, closed beside a chat (its own chip works there) and on a phone (a sheet over the page)
  let open = !phone() && stored(`${OPEN_KEY}.${docked ? "docked" : "full"}`, docked ? "0" : "1") === "1";

  const list = el("div.artifact-chat-thread", { role: "log", "aria-live": "polite", "aria-label": t("Messages about {title}", { title: titleOf(record) }) });
  const thread = createThread(list);
  const chips = el("div.artifact-chat-chips");
  const fileRow = el("div.artifact-chat-attached", { hidden: true });
  const textarea = /** @type {HTMLTextAreaElement} */ (el("textarea.artifact-chat-input", {
    rows: 1, placeholder: t("Ask for a change…"), "aria-label": t("Message about {title}", { title: titleOf(record) }),
  }));
  const picker = /** @type {HTMLInputElement} */ (el("input", { type: "file", multiple: true, hidden: true }));
  const attach = el("button.artifact-chat-tool", { type: "button", title: t("Attach files"), "aria-label": t("Attach files"),
    onclick: () => picker.click() }, [icon(LUCIDE.paperclip)]);
  const send = el("button.artifact-chat-send", { type: "button", title: t("Send"), "aria-label": t("Send"),
    onclick: () => (running ? stop() : submit()) }, [icon(LUCIDE.arrowUp)]);
  const composer = el("div.artifact-chat-composer", {}, [fileRow, textarea, el("div.artifact-chat-bar", {}, [attach, picker,
    el("span.artifact-chat-hint.muted", { text: t("Enter sends · Shift+Enter new line") }), send])]);
  const title = el("span.artifact-chat-title", { text: t("Chat") });
  const toggleButton = el("button.artifact-chat-tool.artifact-chat-collapse", { type: "button",
    onclick: () => setOpen(!open) }, [icon(LUCIDE.panelLeft)]);
  const head = el("div.artifact-chat-head", {}, [icon(LUCIDE.messageSquare), title, el("span.artifact-chat-spacer"),
    el("button.artifact-chat-tool", { type: "button", title: t("Open this chat in the chat view"), "aria-label": t("Open this chat in the chat view"),
      onclick: () => { if (chatId) window.location.hash = `#/c/${chatId}`; else showToast(t("The chat starts with the first message")); } },
    [icon(LUCIDE.externalLink)]), toggleButton]);
  const resizer = el("div.artifact-chat-resizer", { role: "separator", tabindex: "0", "aria-orientation": "vertical",
    "aria-label": t("Resize the chat"), title: t("Drag to resize") });
  const element = el("aside.artifact-chat-pane", { role: "complementary", "aria-label": t("Chat about {title}", { title: titleOf(record) }),
    "data-artifact-id": String(record.id) },
    [head, list, chips, composer, resizer]);
  head.addEventListener("click", (event) => {         // on a phone the head opens and closes the sheet
    if (phone() && !(/** @type {HTMLElement} */ (event.target)).closest?.("button")) setOpen(!open);
  });

  // ------------------------------------------------------------------ layout
  const applyWidth = (width) => { element.style.setProperty?.("--artifact-chat-width", `${clampChatWidth(width, element.parentElement?.clientWidth || 1280)}px`); };
  applyWidth(Number(stored(WIDTH_KEY, "340")));
  resizer.addEventListener("pointerdown", (event) => {
    if (phone()) return;
    event.preventDefault();
    const startX = event.clientX, startWidth = element.getBoundingClientRect().width;
    let width = startWidth;
    element.classList.add("resizing");
    const move = (moved) => { width = startWidth + (moved.clientX - startX); applyWidth(width); };
    const up = () => { element.classList.remove("resizing"); window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); store(WIDTH_KEY, Math.round(width)); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  });
  resizer.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const width = element.getBoundingClientRect().width + (event.key === "ArrowRight" ? 32 : -32);
    applyWidth(width);
    store(WIDTH_KEY, Math.round(width));
  });
  const renderOpen = () => {
    element.classList.toggle("collapsed", !open);
    const label = open ? t("Hide the chat") : t("Show the chat");
    toggleButton.setAttribute("title", label);
    toggleButton.setAttribute("aria-label", label);
    toggleButton.setAttribute("aria-expanded", String(open));
  };
  function setOpen(on) {
    open = Boolean(on);
    store(`${OPEN_KEY}.${docked ? "docked" : "full"}`, open ? "1" : "0");
    renderOpen();
    if (open) { load(); setTimeout(() => textarea.focus(), 0); }
    onToggle?.(open);
  }

  // ------------------------------------------------------------------ composer
  const grow = () => { textarea.style.height = "auto"; textarea.style.height = `${Math.min(200, textarea.scrollHeight)}px`; };
  const renderButtons = () => {
    send.replaceChildren(icon(running ? LUCIDE.square : LUCIDE.arrowUp));
    const label = running ? t("Stop") : t("Send");
    send.setAttribute("title", label);
    send.setAttribute("aria-label", label);
    send.classList.toggle("stop", Boolean(running));
    send.disabled = !running && !textarea.value.trim() && !files.length;
    attach.disabled = Boolean(running);
  };
  const renderFiles = () => {
    fileRow.hidden = !files.length;
    fileRow.replaceChildren(...files.map((file, at) => el("span.artifact-chat-file", {}, [icon(LUCIDE.paperclip),
      el("span", { text: file.filename || file.name || t("File") }),
      el("button.artifact-chat-file-remove", { type: "button", title: t("Remove"), "aria-label": t("Remove"),
        onclick: () => { files.splice(at, 1); renderFiles(); renderButtons(); } }, [icon(LUCIDE.x)])])));
  };
  const renderChips = () => {
    const show = thread.empty() && !running;
    chips.hidden = !show;
    if (!show) { chips.replaceChildren(); return; }
    chips.replaceChildren(el("p.artifact-chat-empty", { text: t("Ask CarlEgid for a change: it writes a new version that you can compare and undo.") }),
      ...suggestionsFor(kindOf(record)).map((text) => el("button.artifact-chat-chip", { type: "button", text, onclick: () => {
        if (needsMore(text)) { textarea.value = chipText(text); grow(); renderButtons(); textarea.focus(); }
        else { textarea.value = chipText(text); submit(); }
      } })));
  };
  textarea.addEventListener("input", () => { grow(); renderButtons(); });
  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!running) submit(); }
    if (event.key === "Escape" && running) { event.preventDefault(); event.stopPropagation(); stop(); }
  });
  picker.addEventListener("change", async () => {
    const chosen = [...(picker.files || [])].slice(0, MAX_FILES - files.length);
    picker.value = "";
    if (!chosen.length) return;
    try {
      const id = await ensureChat();
      for (const file of chosen) files.push(await client.uploadFile(id, file));
    } catch (error) { showToast(t("Upload failed: {error}", { error: error.message }), { error: true }); }
    renderFiles();
    renderButtons();
  });

  // ------------------------------------------------------------------ the conversation
  async function ensureChat() {
    if (chatId) return chatId;
    const answer = await client.request(`/api/artifacts/${encodeURIComponent(record.id)}/chat`, { method: "POST", body: {} });
    chatId = answer?.chat_id || null;
    if (!chatId) throw new Error(t("Its chat could not be opened"));
    return chatId;
  }
  function load() {
    loading = loading || fill();
    return loading;
  }
  async function fill() {
    try {
      const answer = await client.request(`/api/artifacts/${encodeURIComponent(record.id)}/chat`);
      chatId = answer?.chat_id || null;
      if (chatId) {
        const conversation = await client.conversation(chatId);
        await thread.renderHistory(conversation?.messages || []);
      }
    } catch (error) {
      if (error?.status !== 404) showToast(error.message, { error: true });
    }
    renderChips();
  }

  async function submit() {
    const text = textarea.value.trim();
    if ((!text && !files.length) || running) return;
    if (!canEdit(record)) showToast(t("You can only view this: CarlEgid answers without changing it"));
    let id;
    try { id = await ensureChat(); } catch (error) { showToast(error.message, { error: true }); return; }
    const sent = files;
    files = [];
    textarea.value = "";
    grow();
    renderFiles();
    thread.addUser(text, sent);
    const answer = thread.startAnswer();
    const controller = new AbortController();
    running = { controller, answer };
    renderButtons();
    renderChips();
    const payload = turnPayload({ chatId: id, text, attachmentIds: sent.map((file) => file.id), artifactId: record.id, selection, action, element: pointed });
    selection = "";
    pointed = null;
    action = "";
    let permissions = null;
    try {
      await client.streamChat(payload, (event) => {
        if (event?.type === "permission_request") {
          event.summary = tEngine(event.summary, event.summary_key, event.summary_params);
          event.warning = event.warning ? tEngine(event.warning, event.warning_key, event.warning_params) : "";
          import("./permission_dialog.js").then((m) => { permissions = permissions || new m.PermissionDialog(client); permissions.show(event); });
          return;
        }
        if (event?.type === "permission_resolved") { permissions?.dismiss(event.request_id); return; }
        const seen = answer.handle(event);
        if (seen?.published) Promise.resolve(onPublished(seen.published)).catch(() => {});
      }, controller.signal);
    } catch (error) {
      if (error?.name !== "AbortError") answer.showError(error.message || String(error));
    } finally {
      await answer.finish();
      running = null;
      renderButtons();
      renderChips();
    }
  }

  async function stop() {
    if (!running) return;
    const current = running;
    try { if (chatId) await client.stop(chatId); } catch (_) { /* the abort below ends it anyway */ }
    current.controller.abort();
  }

  // ------------------------------------------------------------------ the page's selection
  const onSelection = (event) => {
    const detail = /** @type {CustomEvent} */ (event).detail || {};
    if (!open || String(detail.artifact?.id || "") !== String(record.id)) return;
    const quick = QUICK_ACTIONS.includes(detail.action) ? detail.action : "";
    const quote = quick ? actionText(quick, detail.text) : selectionQuote(detail.text);
    if (!quote) return;
    selection = String(detail.text || "").slice(0, MAX_SELECTION_CHARS);
    action = quick;
    const current = textarea.value.trimStart();
    textarea.value = current ? `${quote}${quick ? " " : ""}${current}` : quote;
    grow();
    renderButtons();
    textarea.focus();
  };
  window.addEventListener(SELECTION_EVENT, onSelection);

  renderOpen();
  renderButtons();
  renderChips();
  if (open) load();
  return {
    element,
    isOpen: () => open,
    setOpen,
    toggle: () => setOpen(!open),
    setArtifact: (next) => { record = next || record; renderChips(); },
    /** Sends `text` about one element of the page (artifact_pick.js): the pane opens; false while a turn runs. */
    ask: async (text, target) => {
      if (running || !String(text || "").trim()) return false;
      if (!open) setOpen(true);
      await load();
      pointed = target || null;
      textarea.value = String(text);
      submit();
      return true;
    },
    /** Puts `text` into the pane's message box (a code run's output, artifact_run.js), never sent; false when closed. */
    put: (text) => {
      if (!open) return false;
      textarea.value = textarea.value.trim() ? `${textarea.value.trimEnd()}\n\n${text}` : String(text);
      grow();
      renderButtons();
      textarea.focus();
      return true;
    },
    destroy: () => { window.removeEventListener(SELECTION_EVENT, onSelection); running?.controller.abort(); },
  };
}
