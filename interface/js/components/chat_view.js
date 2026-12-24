/**
 * Central area of the chat: welcome screen, redrawing of the
 * saved history, adding the turns while streaming, scrolling.
 */

import { currentLocale, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el } from "../utils/dom.js";
import { welcomeMark } from "../utils/icons.js";
import { AssistantTurnView, UserTurnView } from "./turn_views.js";
import { showArtifactAttachment, showArtifactCard } from "./artifact_card.js";
import { greetingText, homeChips, renderHomeChips } from "./home_greeting.js";
import { forgetPending, nearScheduler, runNow } from "./near_view.js";
import { loadVendor } from "../utils/vendor_loader.js";
import "../utils/day_divider.js";

const Days = globalThis.CarlEgidDayDivider;       // the line between two days, shared with VS Code (utils/day_divider.js)

const SCROLL_STICK_THRESHOLD_PX = 140;
// A long chat opens on its latest turns at once; the older ones follow in short slices above them (I219-19: 1000
// messages were one 300-400 ms task of the main thread, 3000 almost one second). PERF-7: the latest turns are what
// fills a screen or two, and a slice of older turns stops after SLICE_MS (whole turns), so the page answers to the
// keyboard and the mouse between two slices instead of freezing 100 ms for every 150 messages.
export const EAGER_MESSAGES = 40;           // exported for the tests
const SLICE_MS = 12;

/** Lets the browser paint and handle input before the next slice (a task of its own, never clamped like a timer). */
function yieldToPage() {
  if (globalThis.scheduler?.yield) return globalThis.scheduler.yield();
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/** After the latest turns are on screen: the next frame painted (or 100 ms, a hidden tab paints none). */
function afterPaint() {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, 100);
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => setTimeout(() => { clearTimeout(timer); resolve(); }, 0));
    }
  });
}

/**
 * Where the latest turns start: the first user message at or after `from` (default: EAGER_MESSAGES from the end),
 * so a turn is never split; 0 = draw everything at once (a short chat, or no user message there).
 */
function olderCut(messages, from = messages.length - EAGER_MESSAGES) {
  if (from <= 0) return 0;
  for (let index = from; index < messages.length; index++) {
    if (messages[index].role === "user") return index;
  }
  return 0;
}

/** The time of the last message before `index` that can open a day (a user message or an answer), or null. */
function timeBefore(messages, index) {
  for (let i = index - 1; i >= 0; i--) {
    if (["user", "assistant"].includes(messages[i].role) && messages[i].created_at) return messages[i].created_at;
  }
  return null;
}

/** The line across the chat where a new local day starts: weekday, date and time of its first message. */
export function dayDivider(date) {
  const label = Days.dayLabel(date, currentLocale());
  return el("div.day-divider", { role: "separator", "aria-label": label }, [el("span", { text: label })]);
}

export class ChatView {
  /**
   * @param {object} turnContext context shared by the turn views
   * @param {{ onSuggestion: Function, onEditMessage: Function }} handlers
   */
  constructor(turnContext, handlers) {
    // "Correct" on the intent card prefills the composer (never sends); not in views without a composer
    // (a shared chat has no onChoice): there the card is read-only
    // never a spread: it would read the avatar's getter once, before sign-in (live 2026-11-06: the shield lost)
    this.turnContext = turnContext.onCorrect || !turnContext.onChoice || !handlers?.onSuggestion ? turnContext
      : Object.defineProperties({}, { ...Object.getOwnPropertyDescriptors(turnContext),
        onCorrect: { value: (text) => handlers.onSuggestion(text), enumerable: true } });
    this.handlers = handlers;
    this.scroller = document.getElementById("chat-scroll");
    this.column = document.getElementById("chat-column");
    this.drawGeneration = 0;               // a later full redraw stops the older turns still being drawn
    this.drawn = Promise.resolve();        // settles when the whole chat is in the page (the archive's jump waits)
    this.days = new Days.DayTracker();     // the last message at the bottom: a new day after it gets its line
  }

  isNearBottom() {
    return this.scroller.scrollHeight - this.scroller.scrollTop - this.scroller.clientHeight < SCROLL_STICK_THRESHOLD_PX;
  }

  /**
   * After a forced scroll (a chat opened, a message sent) the view stays at the bottom while the content still grows
   * (images, formulas, coloured code, turns laid out late): the owner, 2026-10-24 and 2026-10-27, "a chat opened starts
   * from the last message". No time limit: what the column and the view really measure keeps it there. The person's
   * own scrolling (wheel, touch, keys, the scrollbar, a jump to a message) ends it at once.
   */
  stickToBottom() {
    this.stuck = true;
    if (!this.stickObserver) {
      for (const kind of ["wheel", "touchstart", "keydown"]) {
        this.scroller.addEventListener(kind, () => this.unstick(), { passive: true });
      }
      // The scrollbar dragged: a press on the view. Never any scroll that leaves the bottom, as before: the browser's
      // own (scroll anchoring, turns laid out late, the older turns drawn above) ended it, and a chat opened stayed
      // at its first turns (the owner, 2026-11-03)
      this.scroller.addEventListener("pointerdown", () => this.unstick(), { passive: true });
      this.stickObserver = new ResizeObserver(() => this.keepBottom());
      this.stickObserver.observe(this.scroller);
      this.stickObserver.observe(this.column);
    }
    this.keepBottom();
  }

  keepBottom() {
    if (this.stuck) this.scroller.scrollTop = this.scroller.scrollHeight;
  }

  /** The view no longer follows the bottom (the person scrolled, or a search hit is shown). */
  unstick() {
    this.stuck = false;
  }

  scrollToBottom(force = false) {
    if (force || this.isNearBottom()) this.scroller.scrollTop = this.scroller.scrollHeight;
    if (force) this.stickToBottom();
  }

  /** One line of the interface in the chat, never a message: it goes when the chat is drawn again. */
  showNote(text) {
    this.column.append(el("div.chat-note", { text, role: "status" }));
    this.keepBottom();
  }

  /**
   * The home of an empty chat (laid out by app_shell.js: the greeting and the box in the middle of the page): the mark
   * of who speaks and a greeting by the time of day, the notes of a temporary chat, a project or a named chat, and
   * the starter chips under the box (home_greeting.js).
   */
  showWelcome() {
    this.days = new Days.DayTracker();     // an empty chat: its first message opens no line
    const project = appState.get("projects").find((p) => p.id === appState.get("currentProjectId"));
    const temporary = appState.get("temporaryChat");
    const chatName = appState.get("pendingChatTitle");          // "New chat with a name..."
    const user = appState.get("user");
    const heading = temporary ? t("Temporary chat") : project ? project.name
      : greetingText(new Date(), user ? user.display_name || user.username : "");
    clear(this.column).append(el("div.welcome", {}, [
      el("div.welcome-greeting", {}, [
        el("img.welcome-mark", { src: welcomeMark(), alt: "", title: "CarlEgid" }),
        el("h1", { text: heading }),
      ]),
      chatName ? el("p.welcome-chat-name", { text: t("New chat: \u201c{name}\u201d", { name: chatName }) }) : null,
      temporary ? el("p.temporary-note", {
        text: t("This chat will not be saved in the history and CarlEgid will not draw memories from it. It is deleted after 24 hours."),
      }) : null,
      project && !temporary ? el("p.muted", { text: t("New chats will be created in this project and follow its instructions.") }) : null,
    ]));
    renderHomeChips(document.getElementById("home-starters"), homeChips(this.starters()), (text) => this.handlers.onSuggestion(text));
  }

  /** The starters of the selected custom assistant (written by the user, shown as they are); [] for the general chips. */
  starters() {
    const assistant = appState.get("profiles").find((p) => p.id === appState.get("preferences").profile);
    return assistant?.starters || [];
  }

  /**
   * Redraws the whole conversation from the saved messages.
   * With replaceFrom (a node of the column) only that node and the following ones are replaced by
   * `messages` (the turn just finished, starting with its user message): the earlier turns stay as they are.
   */
  renderMessages(messages, { errors = [], pendingAnswer = false, replaceFrom = null } = {}) {
    let before = null;                       // the message above the ones drawn now (its day)
    if (replaceFrom && replaceFrom.parentNode === this.column && messages.length && messages[0].role === "user") {
      before = replaceFrom.dayBefore || null;
      if (replaceFrom.previousSibling?.classList?.contains("day-divider")) replaceFrom.previousSibling.remove();
      while (replaceFrom.nextSibling) replaceFrom.nextSibling.remove();
      replaceFrom.remove();
      // The previous answer is no longer the last one: no "Regenerate", no version switcher, no suggestions
      const previous = this.lastAssistantTurn;
      if (previous && previous.root.isConnected) {
        previous.showActions({ canRegenerate: false });
        previous.root.querySelectorAll(".suggestion-chips").forEach((chips) => chips.remove());
      }
    } else {
      clear(this.column);
      forgetPending();                      // the buttons and colours still waiting belonged to the turns just removed
      const generation = ++this.drawGeneration;
      if (!messages.length) {
        this.drawn = Promise.resolve();
        this.showWelcome();
        return;
      }
      const cut = olderCut(messages);
      this.drawn = cut ? this.drawOlder(messages.slice(0, cut), generation) : Promise.resolve();
      before = timeBefore(messages, cut);
      messages = messages.slice(cut);
    }
    this.lastAssistantTurn = null;
    this.days = new Days.DayTracker(before);
    const drawing = { assistantTurn: null, toolCallOwners: new Map(), days: this.days };
    this.appendMessages(messages, this.column, drawing);
    const assistantTurn = drawing.assistantTurn;
    if (pendingAnswer) {                     // the answer is arriving live: no actions and no "Retry"
      this.scrollToBottom(true);
      return;
    }
    if (assistantTurn) assistantTurn.showActions({ canRegenerate: true });
    this.lastAssistantTurn = assistantTurn;
    this.showTurnErrors(errors, assistantTurn, messages[messages.length - 1]);
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    if (assistantTurn && lastUser) this.decorateVariants(assistantTurn, lastUser);
    this.scrollToBottom(true);
  }

  /**
   * The turns before the latest ones, drawn once the latest are painted, a slice of whole turns per task (at most
   * about SLICE_MS of work), each slice inserted above the turns already shown at the same distance from the bottom
   * (what the person is reading does not move). Their text is complete at once (find, selection, copy, search); the
   * buttons under them and the colours of their code wait until they near the view (near_view.js).
   */
  async drawOlder(messages, generation) {
    await afterPaint();
    const anchor = this.column.firstChild;           // the latest turns, drawn by renderMessages meanwhile
    const drawing = { assistantTurn: null, toolCallOwners: new Map(), days: new Days.DayTracker(), later: nearScheduler() };
    for (let start = 0; start < messages.length;) {
      if (generation !== this.drawGeneration || !anchor?.isConnected) return;
      const chunk = document.createDocumentFragment();
      const began = performance.now();
      do {
        const end = olderCut(messages, start + 1) || messages.length;               // one whole turn
        this.appendMessages(messages.slice(start, end), chunk, drawing);
        start = end;
      } while (start < messages.length && performance.now() - began < SLICE_MS);
      const fromBottom = this.scroller.scrollHeight - this.scroller.scrollTop;
      this.column.insertBefore(chunk, anchor);
      this.scroller.scrollTop = this.scroller.scrollHeight - fromBottom;
      await yieldToPage();
    }
    if (drawing.assistantTurn) drawing.assistantTurn.showActions({ canRegenerate: false });
    this.colourOlderCode(generation);                // after `drawn`: the whole text is already in the page
  }

  /**
   * The code of the older turns not coloured yet (still far from the view), coloured in slices once the whole chat
   * is drawn, the nearest to the bottom first: soon every block has its colours, as before (the browser's find then
   * never sees a block change under it), and the page never stops for long.
   */
  async colourOlderCode(generation) {
    const codes = [...this.column.querySelectorAll("code[data-hl-later]")].reverse();
    if (!codes.length) return;
    try { await loadVendor("hljs"); } catch (_) { return; }      // loaded first: never all the blocks in one task
    for (let index = 0; index < codes.length;) {
      if (generation !== this.drawGeneration) return;
      const began = performance.now();
      while (index < codes.length && performance.now() - began < SLICE_MS) runNow(codes[index++]);
      await yieldToPage();
    }
  }

  /** Draws saved messages into `target`; `drawing` carries the open assistant turn and the tool calls' owners. */
  appendMessages(messages, target, drawing) {
    const toolCallOwners = drawing.toolCallOwners;
    let assistantTurn = drawing.assistantTurn;
    for (const message of messages) {
      const dayBefore = drawing.days.last;
      const newDay = ["user", "assistant"].includes(message.role) ? drawing.days.next(message.created_at) : null;
      if (message.role === "user") {
        if (assistantTurn) assistantTurn.showActions({ canRegenerate: false });
        assistantTurn = null;
        if (newDay) target.append(dayDivider(newDay));
        const view = new UserTurnView(message, {
          client: this.turnContext.client, onEdit: this.handlers.onEditMessage, onDelete: this.turnContext.onDelete,
          onImageClick: this.turnContext.onImageClick,
          onSelectBranch: this.turnContext.onSelectBranch, onOpenPreview: this.turnContext.onOpenPreview, later: drawing.later,
        });
        view.root.dayBefore = dayBefore;
        target.append(view.root);
        continue;
      }
      if (!assistantTurn) {
        assistantTurn = new AssistantTurnView(this.turnContext);
        assistantTurn.later = drawing.later || null;     // an older turn: its buttons and code colours near the view
        if (newDay) target.append(dayDivider(newDay));
        target.append(assistantTurn.root);
      } else if (newDay) {
        assistantTurn.body.insertBefore(dayDivider(newDay), assistantTurn.attachments);   // an answer past midnight
      }
      if (message.role === "assistant") {
        assistantTurn.setMessageMeta(message);
        const segment = assistantTurn.startSegment(message.model);
        assistantTurn.setSegmentContent(segment, message.content, message.thinking);
        for (const call of message.tool_calls || []) {
          assistantTurn.addToolCall({ call_id: call.id, name: call.name, arguments: call.arguments, startedAt: message.created_at });
          toolCallOwners.set(call.id, assistantTurn);
        }
        (message.attachments || []).forEach((file) => {
          assistantTurn.addAttachment(file);
          showArtifactAttachment(assistantTurn, file);      // the artifact made from the answer: its card
        });
      } else if (message.role === "tool") {
        const owner = toolCallOwners.get(message.tool_call_id) || assistantTurn;
        const result = {
          call_id: message.tool_call_id,
          output: message.content,
          // Older messages have no tool_ok: a failure is recognised by its prefix ("ERROR", legacy "ERRORE")
          ok: message.tool_ok ?? !/^ERRORE?\b/.test(String(message.content || "")),
          attachments: message.attachments,
          finishedAt: message.created_at,
        };
        owner.setToolResult(result);
        showArtifactCard(owner, result);                // artifact_publish: "Open the artifact"
        if (result.attachments?.some((file) => file?.kind === "sandbox")) {   // which sandbox ran it (PC-3.1)
          import("./sandbox_badge.js").then((m) => m.showSandboxBadge(owner, result)).catch(() => {});
        }
        (message.attachments || []).forEach((file) => showArtifactAttachment(owner, file));   // ... from its card
      }
    }
    drawing.assistantTurn = assistantTurn;
  }

  /**
   * Errors of the turn that has just ended (they are not saved: we show them again after the redraw).
   * If the chat ends with a user message without an answer, "Retry" is offered.
   */
  showTurnErrors(errors, lastAssistantTurn, lastMessage) {
    const unanswered = lastMessage && lastMessage.role === "user";
    if (!errors.length && !unanswered) return;
    let target = lastAssistantTurn;
    if (unanswered || !target) {
      target = new AssistantTurnView(this.turnContext);
      this.column.append(target.root);
    }
    errors.forEach((text) => target.showError(text));
    if (unanswered) {
      target.actions.replaceChildren(el("button.button.small", { onclick: () => this.turnContext.onRegenerate() }, [`↻ ${t("Retry")}`]));
    }
  }

  /** If the answer has several versions (regenerated) shows the selector < n/total >. */
  async decorateVariants(assistantTurn, userMessage) {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId || !userMessage.id) return;
    let info;
    try { info = await this.turnContext.client.variants(conversationId, userMessage.id); } catch (_) { return; }
    if (!info || info.total < 2 || !assistantTurn.root.isConnected) return;
    const go = (position) => this.turnContext.onSelectVariant(userMessage.id, position);
    assistantTurn.actions.prepend(el("span.variant-switcher", {}, [
      el("button.icon-button", { title: t("Previous version"), "aria-label": t("Previous version"), disabled: info.current <= 1,
        onclick: () => go(info.current - 1), text: "‹" }),
      el("span", { text: `${info.current}/${info.total}` }),
      el("button.icon-button", { title: t("Next version"), "aria-label": t("Next version"), disabled: info.current >= info.total,
        onclick: () => go(info.current + 1), text: "›" }),
    ]));
  }

  /** Follow-up suggestions under the last answer (they arrive a moment after the end of the turn). */
  showSuggestions(options) {
    if (this.lastAssistantTurn && this.lastAssistantTurn.root.isConnected) {
      this.lastAssistantTurn.showSuggestions(options);
      this.scrollToBottom();
    }
  }

  // ------------------------------------------------------------ streaming
  appendUserTurn(message, { pending = false, queued = null } = {}) {
    if (this.column.querySelector(".welcome")) clear(this.column);
    const view = new UserTurnView(message, {
      client: this.turnContext.client, onImageClick: this.turnContext.onImageClick, onOpenPreview: this.turnContext.onOpenPreview, pending,
      queued,
    });
    view.root.dayBefore = this.days.last;
    this.liveDay(message.created_at);
    this.column.append(view.root);
    this.scrollToBottom(true);
    return view;
  }

  /** A new assistant turn. */
  appendAssistantTurn() {
    const view = new AssistantTurnView(this.turnContext);
    this.liveDay();
    this.column.append(view.root);
    this.scrollToBottom(true);
    return view;
  }

  /** A message arriving now (or at `when`): the day line first when the local day changed since the last one. */
  liveDay(when = new Date()) {
    const newDay = this.days.next(when || new Date());
    if (newDay) this.column.append(dayDivider(newDay));
  }
}
