/**
 * Script of the CarlEgid chat webview, laid out like the chat of an agentic IDE: a slim header (chat title, past
 * chats, new chat, more actions), the conversation (your messages in boxes, the answer as text, every tool call as a
 * compact row "● Read calc.py" that unfolds into its output or its diff, the reasoning folded), and at the bottom the
 * live activity line, the permission prompt and the input box with its controls (mode, @ context, / commands, model,
 * effort, verification, context in use, send / stop).
 *
 * Display only: every action is posted to the extension (src/chat_panel.js), which talks to the engine.
 * Cards: lib/render.js (window.CarlEgidRender); tool rows: media/chat_steps.js with lib/tool_rows.js
 * (window.CarlEgidToolRows) and lib/tool_step_text.js (window.CarlEgidToolStepText, shared with the browser);
 * code: lib/code_render.js (window.CarlEgidCodeRender: diffs, languages, ANSI) + media/highlight.min.js (window.hljs);
 * `@` mentions: lib/mentions.js (window.CarlEgidMentions); icons: media/icons.js (window.CarlEgidIcons).
 *
 * Keyboard: Enter sends (Shift+Enter new line), Esc stops the running answer, Shift+Tab switches plan mode,
 * ArrowUp in an empty box recalls your previous message, "/" at the start opens the commands, "@" the context,
 * 1-9 answer the permission prompt when the box is empty.
 *
 * The script is split into ordered parts sharing one global scope (lib/webview_scripts.js): chat_base.js (state,
 * helpers, header), chat_composer.js (input box), chat_popups.js ("/" and "@" pop-ups, model menu),
 * chat_status.js (busy, activity, memory clock, sub-agents), chat_turns.js (the conversation), chat_steps.js (the
 * tool steps of an answer), chat_cards.js, chat_web.js and this file, the last one: the permission prompt, the
 * stream events, the clicks and the messages of the extension.
 */

"use strict";

// ------------------------------------------------------------------ permission prompt (above the input box)
function showPermission(event) {
  const holder = el("div", "card-holder permission");
  holder.dataset.request = event.request_id;
  holder.innerHTML = R.renderPermission(event, t);
  const actions = holder.querySelector(".card-actions");
  if (actions && !event.destructive) {
    const buttons = [...actions.querySelectorAll("button")];
    const rank = (button) => (button.classList.contains("primary") ? 0 : button.classList.contains("danger") ? 2 : 1);
    buttons.sort((a, b) => rank(a) - rank(b)).forEach((button) => actions.append(button));
  }
  holder.querySelectorAll(".card-actions button").forEach((button, index) => {
    if (index < 9) button.prepend(el("span", "key", `${index + 1}`));
  });
  promptBox.append(holder);
  promptBox.hidden = false;
  scrollDown(true);
}

function resolvePermission(requestId, decision) {
  const holder = promptBox.querySelector(`.card-holder.permission[data-request="${CSS.escape(String(requestId))}"]`);
  if (!holder) return;
  const allowed = decision && decision !== "deny";
  const tool = (holder.querySelector(".card-header code") || {}).textContent || "";
  holder.remove();
  promptBox.hidden = !promptBox.children.length;
  const line = el("div", `decision-line ${allowed ? "allowed" : "denied"}`, `${allowed ? t("Allowed") : t("Denied")}${tool ? ` · ${tool}` : ""}`);
  currentTurn().body.append(line);
  currentTurn().answer = null;
}

// ------------------------------------------------------------------ stream events
function onEvent(event) {
  switch (event.type) {
    case "message_start":
      if (turn && turn.text && turn.answer) turn.text += "\n\n";
      if (turn) turn.segmentStart = (turn.text || "").length;
      break;
    case "message_withdrawn":
      // The engine dropped the answer being written (a copy of the previous answer): it is written again
      if (turn && typeof turn.segmentStart === "number") {
        turn.text = turn.text.slice(0, turn.segmentStart);
        scheduleAnswer();
      }
      break;
    case "token":
      closeThinking();
      appendText(event.text || "");
      break;
    case "thinking":
      appendThinking(event.text || "");
      break;
    case "tool_call":
      closeThinking();
      rows.set(event.call_id || `${Date.now()}`, toolRow(event.name, event.arguments || {}, { live: true }));
      scrollDown();
      break;
    case "tool_result":
      finishToolRow(rows.get(event.call_id), event.name, event.output, event.ok);
      rows.delete(event.call_id);
      if (event.blocked === "plan_mode") showPlanBlocked(event.name);
      scrollDown();
      break;
    case "status": {
      const current = currentTurn();
      const last = current.body.lastElementChild;
      if (last && last.classList.contains("status")) last.textContent = event.text;
      else current.body.append(el("div", "status", event.text));
      current.answer = null;
      break;
    }
    case "activity":
      activity = event;
      activityAt = Date.now();
      noteModel(event.model, event.agent);
      showContext(R.activityParts(event, t));
      if (event.phase === "done" && event.turn) currentTurn().footer.textContent = R.turnFooter(event.turn, t);
      renderActivity();
      if (!ticker && busy) ticker = setInterval(renderActivity, 1000);
      break;
    case "agents":
      setAgents(event);
      break;
    case "attachment":
      if (event.file) addCard(event.file, currentTurn().cards);
      scrollDown();
      break;
    case "permission_request":
      showPermission(event);
      break;
    case "permission_resolved":
      resolvePermission(event.request_id, event.decision);
      break;
    case "user_interjection": {
      // A message from another chat taken in by the running turn: drawn marked, the answer goes on below it
      const origin = R.chatMessageOrigin(event.message, t);
      if (origin) {
        closeThinking();
        userBubble("",{ fromChat: origin, messageId: event.message.id, interjection: true });
        turn = null;
        scrollDown();
        break;
      }
      if (event.queued_id) settleQueued(event.queued_id, "read");     // its "send now" and bin go
      currentTurn().body.append(el("div", "status", `↳ ${t("Your message was taken in")}`));
      break;
    }
    case "error":
      currentTurn().body.append(el("div", "status error", `${t("Error")}: ${event.text || event.message || ""}`));
      break;
    case "memory_learned":
      showLearned(event);
      break;
    default:
      break;
  }
}

// ------------------------------------------------------------------ clicks in cards and in the prompt

/**
 * The folders of the files the chat produced (its chips and the absolute paths of its tool calls): where a file
 * named only by its name in an answer lives. The newest first.
 */
function producedFolders() {
  const folders = new Set();
  const add = (file) => {
    const text = String(file || "");
    const cut = Math.max(text.lastIndexOf("/"), text.lastIndexOf("\\"));
    if (cut > 0 && /^([a-zA-Z]:[\\/]|\/)/.test(text)) folders.add(text.slice(0, cut));
  };
  const chips = [...document.querySelectorAll('[data-action="open-attachment"][data-path]')].reverse();
  for (const chip of chips) add(chip.dataset.path);
  for (const row of [...document.querySelectorAll("details.tool")].reverse()) {
    const args = (row.call && row.call.args) || {};
    for (const key of ["path", "output", "output_path", "file"]) if (typeof args[key] === "string") add(args[key]);
  }
  return [...folders].slice(0, 40);
}

function onCardClick(event) {
  const target = event.target.closest("[data-action]");
  if (!target) return;
  event.preventDefault();
  const data = target.dataset;
  switch (data.action) {
    case "permission":
      target.closest(".card").querySelectorAll("button").forEach((button) => { button.disabled = true; });
      vscode.postMessage({ type: "permission", request: data.request, decision: data.decision });
      break;
    case "plan-approve":
    case "plan-discard":
    case "plan-restore": {
      const holder = target.closest(".card-holder");
      const plan = (holder && holder.cardData) || {};
      target.disabled = true;
      vscode.postMessage({ type: "plan", action: data.action.slice(5), message: data.message, attachment: data.attachment,
        text: plan.text || "" });
      break;
    }
    case "plan-edit":
      editPlan(target.closest(".card-holder"));
      break;
    case "open-file":
      vscode.postMessage({ type: "openFile", path: data.path, line: data.line, folders: producedFolders() });
      break;
    case "open-attachment":
      vscode.postMessage({ type: "openAttachment", path: data.path });
      break;
    case "open-diff":
      vscode.postMessage({ type: "openDiff", path: data.path });
      break;
    case "open-review":
      vscode.postMessage({ type: "openReview" });
      break;
    case "undo-turn":
      vscode.postMessage({ type: "undoTurn", checkpoint: data.checkpoint });
      break;
    case "suggestion":
      vscode.postMessage({ type: "suggestion", text: data.text });
      break;
    case "copy-code": {
      const code = target.closest(".code-block").querySelector("pre code").textContent;
      vscode.postMessage({ type: "copy", text: code });
      target.textContent = t("Copied");
      setTimeout(() => { target.textContent = t("Copy"); }, 1500);
      break;
    }
    case "open-code":
      vscode.postMessage({ type: "openCode", text: target.closest(".code-block").querySelector("pre code").textContent,
        language: data.language || "" });
      break;
    case "open-link":
      vscode.postMessage({ type: "openLink", url: data.href });
      break;
    default:
      questionCardAction(target, data);          // ask_user questions, "Learned" Undo, proposals (media/chat_cards.js)
      break;
  }
}
log.addEventListener("click", onCardClick);

/** Right click: Copy (and Select all) in the conversation; Cut / Copy / Paste / Select all in the input box. */
document.addEventListener("contextmenu", (event) => {
  if (event.target.closest(".menu, .popup")) return;
  event.preventDefault();
  const input = document.getElementById("input");
  const inBox = Boolean(input && event.target.closest(".input-box"));
  const selected = inBox ? input.value.slice(input.selectionStart, input.selectionEnd) : String(window.getSelection() || "");
  const items = [];
  if (inBox && selected) {
    items.push({ icon: "close", label: t("Cut"), run: () => {
      vscode.postMessage({ type: "copy", text: selected });
      insertText("");
    } });
  }
  if (selected) items.push({ icon: "copy", label: t("Copy"), run: () => vscode.postMessage({ type: "copy", text: selected }) });
  if (inBox) items.push({ icon: "edit", label: t("Paste"), run: () => vscode.postMessage({ type: "paste" }) });
  const message = event.target.closest(".message");
  items.push({ icon: "check", label: t("Select all"), run: () => {
    if (inBox) {
      input.focus();
      input.select();
      return;
    }
    const range = document.createRange();
    range.selectNodeContents(message || log);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  } });
  const point = { getBoundingClientRect: () => ({ left: event.clientX, right: event.clientX, bottom: event.clientY }) };
  menu(point, items, "context-menu from-left");
});
document.addEventListener("mousedown", (event) => {
  if (popup && popup.fromButton && !event.target.closest(".popup, .slash-button, .model-button")) closePopup();
});
promptBox.addEventListener("click", onCardClick);

// 1-9 answer the permission prompt (only when the input box is empty: typing a number never decides)
document.addEventListener("keydown", (event) => {
  if (!/^[1-9]$/.test(event.key) || event.ctrlKey || event.metaKey || event.altKey) return;
  const input = document.getElementById("input");
  if (input && input.value) return;
  // A digit typed in another field (the chat search, the plan editor) is text, never a decision
  const field = event.target && event.target.closest ? event.target.closest("input, textarea, select, [contenteditable]") : null;
  if (field && field !== input) return;
  const holder = promptBox.querySelector(".card-holder.permission");
  if (!holder) return;
  const button = holder.querySelectorAll(".card-actions button")[Number(event.key) - 1];
  if (!button || button.disabled) return;
  event.preventDefault();
  button.click();
});

function editPlan(holder) {
  if (!holder || !holder.cardData) return;
  const plan = holder.cardData;
  const body = holder.querySelector(".card-body");
  const actions = holder.querySelector(".card-actions");
  const area = el("textarea", "plan-editor");
  area.rows = 14;
  area.value = plan.text || "";
  const save = el("button", "btn primary", t("Save"));
  const cancel = el("button", "btn", t("Cancel"));
  save.type = "button";
  cancel.type = "button";
  save.addEventListener("click", () => {
    if (!area.value.trim()) return;
    save.disabled = true;
    vscode.postMessage({ type: "plan", action: "save", message: plan.message_id, attachment: plan.id, text: area.value });
  });
  cancel.addEventListener("click", () => {
    holder.innerHTML = R.renderPlanCard(plan, t);
  });
  body.replaceChildren(area);
  actions.replaceChildren(save, cancel);
  area.focus();
}

function planUpdated(plan) {
  document.querySelectorAll(".card-holder").forEach((holder) => {
    if (holder.cardData && holder.cardData.kind === "plan" && holder.cardData.id === plan.id) {
      holder.cardData = { ...holder.cardData, ...plan };
      holder.innerHTML = R.renderPlanCard(holder.cardData, t);
    }
  });
}

function notice(text, level) {
  log.append(el("div", `notice ${level || ""}`, text));
  scrollDown();
}

// ------------------------------------------------------------------ messages from the extension
window.addEventListener("message", ({ data }) => {
  switch (data.type) {
    case "init":
      strings = data.strings || {};
      setup = data;
      options = { ...(data.options || {}) };
      buildHeader(data.title || "");
      buildComposer();
      setBusy(Boolean(data.busy));
      log.replaceChildren(emptyState());
      resetDays();
      break;
    case "options":
      options = { ...options, ...(data.options || {}) };
      setPermissionMode(permissionModeOf(options), false);
      showModelButton();
      break;
    case "mentionItems":
      if (popup && popup.kind === "mention" && popup.mentionKind && data.seq === mentionSeq) showPopup(data.items || []);
      break;
    case "conversations":
      showConversations(data.items || [], data.current, Boolean(data.bookmarks));
      break;
    case "bookmark":
      pinned = Boolean(data.pinned);
      buildHeader((header.querySelector(".title-text") || {}).textContent || "");
      break;
    case "engineSelector":                           // engines.selector: the model menu offers the model's engine
      setup = { ...setup, engineSelector: Boolean(data.on) };
      break;
    case "version":                                  // CarlEgid's version, known after the panel opened or changed
      setup = { ...setup, engineVersion: data.version || "" };
      buildHeader((header.querySelector(".title-text") || {}).textContent || "");
      break;
    case "voice":
      setVoice(data.state || "idle");
      break;
    case "activeFile":
      showActiveFile(data);
      break;
    case "attached":
      // Files added with + (or a pasted image, matched by its key): ready to go with the next message
      for (const file of data.files || []) {
        const pending = data.key ? attachments.find((item) => item.uploading && item.key === data.key) : null;
        if (pending) Object.assign(pending, file, { uploading: false });
        else attachments.push({ ...file, preview: file.preview || null });
      }
      if (data.failed && data.key) attachments = attachments.filter((item) => !(item.uploading && item.key === data.key));
      renderAttachments();
      updateSendButton();
      break;
    case "fileCommands":
      setFileCommands(data.items);
      break;
    case "history":
      if (data.conversationId !== fileCommandsChat) setFileCommands([], true, data.conversationId);   // its own list
      promptBox.replaceChildren();
      promptBox.hidden = true;
      pinned = Boolean(data.pinned);
      renderHistory(data.messages || [], data.title || "");
      break;
    case "user": {
      const empty = log.querySelector(".welcome");
      if (empty) empty.remove();
      userBubble(data.text, data);
      if (data.interjection) break;
      turn = null;
      newTurn();
      pickTurnWord();                         // one playful word per turn (chat_status.js)
      activity = { phase: "queued", elapsed_s: 0 };
      activityAt = Date.now();
      setBusy(true);
      renderActivity();
      if (!ticker) ticker = setInterval(renderActivity, 1000);
      scrollDown(true);
      break;
    }
    case "busy":
      setBusy(Boolean(data.busy));
      break;
    case "memoryClock":
      setMemory(data.state, Boolean(data.opened));
      break;
    case "event":
      onEvent(data.event || {});
      break;
    case "turnEnd":
      closeThinking();
      setBusy(false);
      log.querySelectorAll(".answer[data-uncoloured]").forEach((answer) => colourCodeBlocks(answer, false));
      if (data.error) notice(`${t("Error")}: ${data.error}`, "error");
      else if (data.stopped) notice(t("Stopped"), "");
      promptBox.querySelectorAll(".card-holder.permission button").forEach((button) => { button.disabled = true; });
      settleSteps();                          // steps still running (a stopped turn): their clock stops
      rows.clear();
      addStepsToggle(turn);
      turn = null;
      settleQueued(null, "read");             // the engine keeps the unread messages in the chat: nothing to take back
      break;
    case "ollamaPowerState":
      setModelPower(data.state);                                  // null: network user / engine unreachable
      if (data.text) notice(data.text, data.level || "");
      break;
    case "agentsAvailable":
      setAgentsAvailable(data);                                   // Agents-L's list with none at work
      break;
    case "agentsBlockState":
      setAgentsBlocked(data.state);                               // null: an older engine, agents allowed
      if (data.text) notice(data.text, data.level || "");
      break;
    case "webState":
      setWebState(data);                                          // WEB and Agents-W of the box (chat_web.js)
      if (data.text) notice(data.text, data.level || "");
      break;
    case "remoteControlState": {
      const remote = document.getElementById("remoteSwitch");
      if (!remote) break;
      const state = data.state;
      remote.classList.remove("busy");
      if (!state || !state.allowed) { remote.hidden = true; if (data.text) notice(data.text, data.level || ""); break; }
      const mode = !state.paired ? "setup" : !state.enabled ? "off" : state.running && !state.last_error ? "on" : "error";
      remote.hidden = false;
      remote.dataset.mode = mode;
      for (const name of ["on", "off", "error"]) remote.classList.toggle(name, mode === name || (name === "off" && mode === "setup"));
      remote.title = {
        on: t("Remote control on: your Telegram account talks to CarlEgid. Click to switch it off (right-click: settings)"),
        off: t("Remote control off: click to switch it on (right-click: settings)"),
        error: t("Remote control on, but Telegram reports an error: right-click for the details"),
        setup: t("Remote control through Telegram: click to set it up"),
      }[mode];
      remote.setAttribute("aria-pressed", String(mode === "on" || mode === "error"));
      remote.setAttribute("aria-label", t("Remote control on / off"));
      if (data.text) notice(data.text, data.level || "");
      break;
    }
    case "chatMessage": {
      // Sent by another chat while this one was idle (already in the chat's history: drawn once)
      const message = data.message || {};
      const origin = R.chatMessageOrigin(message, t);
      if (!origin || (message.id && [...log.querySelectorAll(".message.user")].some((node) => node.dataset.messageId === message.id))) break;
      const empty = log.querySelector(".welcome");
      if (empty) empty.remove();
      userBubble("", { fromChat: origin, messageId: message.id, at: message.created_at || null });
      turn = null;
      scrollDown();
      break;
    }
    case "title": {
      const node = header.querySelector(".title-text");
      if (node && data.title) node.textContent = data.title;
      break;
    }
    case "queuedState":
      if (data.id) settleQueued(String(data.id), data.state === "withdrawn" ? "withdrawn" : "read");
      break;
    case "planUpdated":
      planUpdated(data.plan || {});
      break;
    case "notice":
      notice(data.text, data.level);
      break;
    case "insertText":
      if (data.text) insertText(data.text);
      break;
    case "pasteText":
      // Paste from the right-click menu: the clipboard read by the extension, put where the caret is
      if (typeof data.text === "string" && data.text) insertText(data.text);
      break;
    case "focusInput": {
      const input = document.getElementById("input");
      if (input) {
        if (data.text) input.value = data.text;
        autoGrow(input);
        input.focus();
      }
      break;
    }
    default:
      questionCardMessage(data);                 // proposal states and Undo results (media/chat_cards.js)
      break;
  }
});

vscode.postMessage({ type: "ready" });
