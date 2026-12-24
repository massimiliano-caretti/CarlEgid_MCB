/**
 * Chat webview, the conversation: your messages, the answers (streamed Markdown, highlighted code, coloured
 * diffs), the reasoning, the model dividers, the cards and the stored history (the tool rows: chat_steps.js).
 *
 * Part of the chat webview script: media/chat_base.js, chat_composer.js, chat_popups.js, chat_status.js,
 * chat_turns.js and chat.js are loaded in this order (lib/webview_scripts.js) and share one global scope: the
 * state and the helpers declared in an earlier file are used by the later ones.
 */

"use strict";

// ------------------------------------------------------------------ conversation
function emptyState() {
  const node = el("div", "welcome");
  const mark = el("div", "welcome-mark");
  mark.setAttribute("aria-hidden", "true");
  const src = document.body && document.body.dataset ? document.body.dataset.face : "";
  if (src) {
    // The CE mark as a coin turning slowly, its MCB badge still, as the browser's (interface/index.html .brand-coin,
    // the owner, 2026-11-28): the face, six darker layers behind it (its thickness), the back; layers by class (CSP)
    const coin = el("span", "welcome-coin");
    for (const name of ["coin-face", "coin-layer z1", "coin-layer z2", "coin-layer z3", "coin-layer z4", "coin-layer z5",
      "coin-layer z6", "coin-face coin-back"]) {
      const img = el("img", name);
      img.src = src;
      img.alt = "";
      coin.append(img);
    }
    mark.append(coin, el("span", "welcome-badge", "MCB"));
  } else {
    mark.innerHTML = I.mark;
  }
  node.append(mark, el("div", "welcome-title", t("What should CarlEgid do in this project?")),
    el("div", "welcome-hint", t("It sees the open file, the selection and the errors. Type @ to add context, / for commands, Shift+Tab for plan mode.")));
  return node;
}

/** "14:32" on the right of a message or of a step, at the time it arrived (a stored chat: the time it was saved). */
function stamp(node, when = historyTime) {
  // Only questions and answer texts carry a time, on its own line above them (tools and reasoning: none)
  if (node.tagName === "DETAILS") return node;
  const date = when ? new Date(when) : new Date();
  if (Number.isNaN(date.getTime())) return node;
  const newDay = days ? days.next(date) : null;
  if (newDay) node.dayLine = dayDivider(newDay);
  const time = el("time", "stamp", date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }));
  time.dateTime = date.toISOString();
  time.title = date.toLocaleString();
  node.stampLine = el("div", "stamp-line");
  node.stampLine.append(time);
  return node;
}

/** The line across the chat where a new local day starts: weekday, date and time of its first message. */
function dayDivider(date) {
  const label = D.dayLabel(date, document.documentElement && document.documentElement.lang);
  const line = el("div", "day-divider");
  line.setAttribute("role", "separator");
  line.setAttribute("aria-label", label);
  line.append(el("span", "", label));
  return line;
}

/** A chat drawn from the start (or emptied): its first message opens no day line. */
function resetDays() {
  if (D) days = new D.DayTracker();
}

function userBubble(text, extra = {}) {
  // Sent by another chat: shown without the framing note for the model, marked as information (no action on it)
  const origin = extra.fromChat || null;
  const node = el("div", `message user${extra.interjection ? " interjection" : ""}${origin ? " from-chat" : ""}`);
  if (extra.messageId) node.dataset.messageId = extra.messageId;
  const content = extra.planApproved ? t("Approved plan: run it") : origin ? origin.text : text;
  if (content) node.append(el("div", "user-text", content));
  if (origin) node.append(el("div", "from-chat-label", origin.label));
  stamp(node, extra.at || historyTime);
  node.append(iconButton("copy", t("Copy the question"), () => vscode.postMessage({ type: "copy", text: content }), "copy"));
  if (extra.messageId) node.append(deleteButton(extra.messageId, "user"));        // stored: the bin (as in the browser)
  if (extra.queuedId) node.append(queuedActions(node, extra.queuedId));          // written during the turn, waiting
  if (node.dayLine) log.append(node.dayLine);
  if (node.stampLine) log.append(node.stampLine);
  const labels = [...(extra.mentions || []), ...(extra.files || []).map((name) => `📎 ${name}`)];
  if (labels.length) {
    const chips = el("div", "mention-chips");
    for (const label of labels) chips.append(el("span", "mention-chip", label));
    chips.title = t("Context attached with @ mentions");
    node.append(chips);
  }
  log.append(node);
}

/**
 * "Send now" (the bolt: stop the answer in progress and send it at once) and the bin of a message still queued during
 * a turn, as in the browser (interface/js/queued_messages.js); the extension asks the engine to take it back.
 */
function queuedActions(node, id) {
  node.dataset.queuedId = id;
  const row = el("div", "queued-actions");
  const ask = (action) => () => {
    row.querySelectorAll("button").forEach((button) => { button.disabled = true; });
    vscode.postMessage({ type: "queuedMessage", action, id });
  };
  row.append(iconButton("bolt", t("Send it now: stop the answer in progress"), ask("sendNow"), "send-now"),
    iconButton("trash", t("Delete this queued message"), ask("withdraw"), "withdraw"));
  return row;
}

/** A queued message read by the turn (state "read": no actions any more) or taken back ("withdrawn": it goes). */
function settleQueued(id, state) {
  for (const node of log.querySelectorAll(".message.user")) {
    if (id && node.dataset.queuedId !== id) continue;
    if (state === "withdrawn") {
      for (const line of [node.dayLine, node.stampLine]) if (line) line.remove();
      node.remove();
    } else {
      node.querySelectorAll(".queued-actions").forEach((row) => row.remove());
      delete node.dataset.queuedId;
    }
  }
}

/** The bin of a stored message (the extension asks for confirmation, then draws the chat again). */
function deleteButton(messageId, role) {
  return iconButton("trash", t("Delete this message"), () => vscode.postMessage({ type: "deleteMessage", messageId, role }), "delete");
}

/**
 * CarlEgid's face left of every answer, as in the browser chat (src/chat_panel.js puts its URI on <body data-face>);
 * a click (or Enter / Space) opens his companion window: his animated photograph with his voice (src/companion.js).
 */
function faceAvatar() {
  const face = document.body && document.body.dataset ? document.body.dataset.face : "";
  if (!face) return null;
  const img = el("img", "assistant-avatar");
  img.src = face;
  img.alt = "";
  img.title = t("Open CarlEgid's window: his animated face reads his answers aloud");
  img.setAttribute("role", "button");
  img.setAttribute("aria-label", img.title);
  img.tabIndex = 0;
  const open = () => vscode.postMessage({ type: "command", name: "companion" });
  img.addEventListener("click", open);
  img.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    open();
  });
  return img;
}

function newTurn() {
  const root = el("div", "message assistant");
  const column = el("div", "assistant-body");       // the answer's column, right of the face
  const body = el("div", "turn-body");
  const cards = el("div", "cards");
  const footer = el("div", "turn-footer");
  const copy = iconButton("copy", t("Copy the answer"), () => vscode.postMessage({ type: "copy", text: turnText(root) }), "copy");
  column.append(body, cards, footer);
  root.append(...[faceAvatar(), column, copy].filter(Boolean));
  log.append(root);
  turn = { root, body, cards, footer, text: "", answer: null, thinking: null };
  return turn;
}

function turnText(root) {
  return [...root.querySelectorAll(".answer")].map((node) => node.dataset.text || node.textContent).join("\n\n").trim();
}

function currentTurn() {
  return turn || newTurn();
}

/** The text block the next tokens go to (a new one after every tool row, so text and tools stay in order). */
function answerBlock() {
  const current = currentTurn();
  if (!current.answer) {
    current.answer = el("div", "answer markdown");
    current.text = "";
    stamp(current.answer);
    // An answer that starts a new day: the line above its turn (or inside it, when the turn began the day before)
    if (current.answer.dayLine) {
      if (current.body.children.length) current.body.append(current.answer.dayLine);
      else log.insertBefore(current.answer.dayLine, current.root);
    }
    if (current.answer.stampLine) current.body.append(current.answer.stampLine);
    current.body.append(current.answer);
  }
  return current.answer;
}

function drawAnswer() {
  renderFrame = null;
  if (turn && turn.answer) {
    turn.answer.innerHTML = R.markdownLite(turn.text, t);
    turn.answer.dataset.text = turn.text;
    colourCodeBlocks(turn.answer, true);
  }
  scrollDown();
}

function scheduleAnswer() {
  if (renderFrame) return;
  renderFrame = requestAnimationFrame(drawAnswer);
}

/** A frame still to draw is drawn now: the text block is about to close (a tool row, reasoning, a new model). */
function flushAnswer() {
  if (!renderFrame) return;
  cancelAnimationFrame(renderFrame);
  drawAnswer();
}

/** The first words of a text block are drawn at once (PC-2.4: not a frame later); the next ones once per frame. */
function appendText(text) {
  const opening = !turn || !turn.answer;
  if (opening) flushAnswer();
  answerBlock();
  turn.text += text;
  return opening ? drawAnswer() : scheduleAnswer();
}

// ------------------------------------------------------------------ code: highlighted blocks and coloured diffs
const CODE_ROWS_SHOWN = 40;          // rows drawn before "Show all"
const CODE_ROWS_MAX = 3000;          // rows drawn at most
const SIGNS = { added: "+", removed: "-", context: " ", plain: " " };
// A streaming answer recolours its code blocks at every frame while that takes less than a quarter of a frame on
// this machine; beyond, the answer is coloured once at the end of the turn
const STREAM_COLOUR_BUDGET_MS = 1000 / 60 / 4;

/** Colours the code blocks of an answer (highlight.js output only: it escapes the code). */
function colourCodeBlocks(answer, streaming) {
  if (!window.hljs) return;
  if (streaming && answer.dataset.uncoloured) return;
  const started = performance.now();
  for (const code of answer.querySelectorAll("pre.code > code")) {
    const language = code.parentElement.dataset.language || "";
    const lines = C.highlightLines(window.hljs, code.textContent.split("\n"), language);
    if (lines) code.innerHTML = lines.join("\n");
  }
  if (streaming && performance.now() - started > STREAM_COLOUR_BUDGET_MS) answer.dataset.uncoloured = "1";
  else if (!streaming) delete answer.dataset.uncoloured;
}

/** Text into a node: highlighted with `language` when highlight.js knows it, else plain text. */
function highlightInto(node, text, language) {
  const lines = C.highlightLines(window.hljs, String(text).split("\n"), language);
  if (lines) node.innerHTML = lines.join("\n");
  else node.textContent = text;
}

/** Text into a node with its terminal colour codes as coloured spans (text only). */
function ansiInto(node, text) {
  if (!C.hasAnsi(text) && !String(text).includes("\r")) {
    node.textContent = text;
    return;
  }
  node.replaceChildren(...C.ansiSegments(text).map((segment) => (segment.classes.length
    ? el("span", segment.classes.join(" "), segment.text) : document.createTextNode(segment.text))));
}

/** The view of a written file as a diff of added lines (numbered from 1). */
function asDiffView(view) {
  if (!view || view.kind === "command") return null;
  if (view.kind === "diff") return view;
  return { ...view, kind: "diff", numbered: true, files: [{ path: view.path, hunks: C.buildHunks(C.lineDiff("", view.code), -1) }] };
}

/**
 * A diff as coloured lines (removed red, added green, context grey, hunk headers, line numbers when known), the
 * code highlighted inside the lines. Long diffs: the first rows, then "Show all". block.update(view) redraws it.
 */
function diffBlock(view) {
  const pre = el("pre", "diff code-diff");
  const more = el("button", "code-more");
  more.type = "button";
  const note = el("div", "muted more");
  const block = el("div", "diff-block");
  block.append(pre, more, note);
  let rows = [];
  let drawn = 0;
  let current = view;
  const rowNode = (row) => {
    if (row.kind !== "line") return el("span", `diff-line ${row.kind === "hunk" ? "hunk" : "file"}`, row.text);
    const line = el("span", `diff-line ${row.type}`);
    if (current.numbered) {
      line.append(el("span", "ln", row.oldNo == null ? "" : String(row.oldNo)), el("span", "ln", row.newNo == null ? "" : String(row.newNo)));
    }
    const code = el("span", "code-text");
    if (row.html !== undefined) code.innerHTML = row.html;
    else code.textContent = row.text;
    line.append(el("span", "sign", SIGNS[row.type] || " "), code);
    return line;
  };
  const draw = (limit) => {
    const end = Math.min(rows.length, limit);
    const slice = rows.slice(drawn, end);
    C.colourRows(window.hljs, slice, current.language);
    pre.append(...slice.map(rowNode));
    drawn = Math.max(drawn, end);
    const left = rows.length - drawn;
    more.hidden = !(left > 0 && drawn < CODE_ROWS_MAX);
    more.textContent = t("… {count} more lines", { count: rows.length - drawn });
    note.hidden = !(left > 0 && more.hidden);
    note.textContent = t("… {count} more lines", { count: left });
  };
  more.addEventListener("click", (event) => {
    event.preventDefault();
    draw(CODE_ROWS_MAX);
  });
  block.update = (next) => {
    current = next;
    rows = C.viewRows(next);
    drawn = 0;
    pre.replaceChildren();
    draw(rows.length <= CODE_ROWS_SHOWN * 1.25 ? rows.length : CODE_ROWS_SHOWN);
  };
  block.update(view);
  return block;
}

/**
 * The reasoning of the model. Live: open, the text scrolling as it arrives ("Thinking…"); as soon as the answer or
 * a tool call starts it folds into "Thought for N s" (click to read it again). From a stored chat: folded.
 */
function thinkingBlock(live = true) {
  const current = currentTurn();
  if (!current.thinking) {
    current.thinking = el("details", `thinking${live ? " live" : ""}`);      // reasoning: no time stamp
    current.thinking.open = live;
    current.thinking.append(el("summary", "", live ? t("Thinking…") : t("Thinking")), el("pre", ""));
    current.thinking.startedAt = Date.now();
    current.body.append(current.thinking);
    flushAnswer();
    current.answer = null;
  }
  return current.thinking;
}

function appendThinking(text) {
  const block = thinkingBlock(true);
  const pre = block.querySelector("pre");
  pre.textContent += text;
  pre.scrollTop = pre.scrollHeight;
  scrollDown();
}

/** The live reasoning is over: folded, with how long it took. */
function closeThinking() {
  const block = turn && turn.thinking;
  if (!block || !block.classList.contains("live")) return;
  block.classList.remove("live");
  block.open = false;
  const seconds = Math.max(1, Math.round((Date.now() - block.startedAt) / 1000));
  block.querySelector("summary").textContent = t("Thought for {seconds} s", { seconds });
  turn.thinking = null;                          // a later reasoning step gets its own block
}

/** "──── Model: qwen3-coder:30b ────" in the conversation, when the model that answers changes. */
function modelDivider(model) {
  const line = el("div", "model-divider");
  line.append(el("span", "", model === "auto" ? t("Auto") : model));
  line.title = t("Model changed to {model}", { model: model === "auto" ? t("Automatic") : model });
  if (turn && turn.body && turn.body.isConnected && busy) {
    turn.body.append(line);
    flushAnswer();
    turn.answer = null;
  } else {
    log.append(line);
  }
  scrollDown();
}

function noteModel(model, agent) {
  if (!model || agent) return;                    // specialists (agent set) do not change the chat's model
  if (currentModel && model !== currentModel) modelDivider(model);
  currentModel = model;
}

function cardKey(card) {
  return ["todos", "requirements"].includes(card.kind) ? `kind:${card.kind}` : `id:${card.id}`;
}

function addCard(card, target) {
  const html = R.renderAttachment(card, t, { fileUrl: (id) => `${setup.engineUrl || ""}/api/files/${encodeURIComponent(id)}${setup.fileToken ? `?token=${encodeURIComponent(setup.fileToken)}` : ""}` });
  if (!html) return;
  const holder = el("div", "card-holder");
  holder.dataset.key = cardKey(card);
  holder.innerHTML = html;
  holder.cardData = card;
  const existing = [...target.children].find((node) => node.dataset.key === holder.dataset.key);
  if (existing) existing.replaceWith(holder); else target.append(holder);
  // A proposal shows what happened to it (saved, dismissed, expired): its state is read from the engine
  if (card.kind === "proposal" && card.proposal_id && !card.status) vscode.postMessage({ type: "proposal", action: "state", id: card.proposal_id });
}

function renderHistory(messages, title) {
  buildHeader(title);
  log.replaceChildren();
  resetDays();
  rows.clear();
  turn = null;
  currentModel = "";
  const toolRowsByMessage = new Map(T.rowsFromMessages(messages).map((entry) => [entry.messageId, entry.rows]));
  let visible = 0;
  for (const message of messages) {
    historyTime = message.created_at || null;
    if (message.role === "user") {
      userBubble(message.content, { mentions: message.mentions || [], messageId: message.id,
        fromChat: R.chatMessageOrigin(message, t) });
      addStepsToggle(turn);                       // the turn before it is complete: Expand all / Collapse all
      turn = null;
      visible += 1;
      continue;
    }
    if (message.role !== "assistant") continue;
    if (message.model && message.model !== currentModel) {
      if (currentModel) modelDivider(message.model);
      currentModel = message.model;
    }
    const current = currentTurn();
    if (!current.root.querySelector(".delete")) current.root.append(deleteButton(message.id, "assistant"));   // its whole turn
    visible += 1;
    if (message.thinking) {
      thinkingBlock(false).querySelector("pre").textContent += message.thinking;
      current.thinking = null;
    }
    if (message.content) {
      answerBlock();
      current.text += (current.text ? "\n\n" : "") + message.content;
      current.answer.innerHTML = R.markdownLite(current.text, t);
      current.answer.dataset.text = current.text;
      colourCodeBlocks(current.answer, false);
    }
    for (const call of toolRowsByMessage.get(message.id) || []) {
      const row = toolRow(call.name, call.args, { startedAt: call.startedAt });
      finishToolRow(row, call.name, call.output, call.ok, call.finishedAt);
    }
    for (const attachment of message.attachments || []) addCard(attachment, current.cards);
    if (message.stats) current.footer.textContent = R.turnFooter(message.stats, t);
  }
  addStepsToggle(turn);
  turn = null;
  historyTime = null;
  if (!visible) log.append(emptyState());
  scrollDown(true);
}
