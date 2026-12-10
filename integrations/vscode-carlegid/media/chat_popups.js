/**
 * Chat webview, the pop-ups of the input box: the "/" commands, the "@" context, the model and effort menus.
 *
 * Part of the chat webview script: media/chat_base.js, chat_composer.js, chat_popups.js, chat_status.js,
 * chat_turns.js and chat.js are loaded in this order (lib/webview_scripts.js) and share one global scope: the
 * state and the helpers declared in an earlier file are used by the later ones.
 */

"use strict";

// ------------------------------------------------------------------ "/" commands and "@" context
let fileCommands = [];            // the chat's skills and file commands (GET /api/conversations/{id}/commands)
let fileCommandsAsked = 0;        // when the list was last asked (it is asked again at most every 10 s)
let fileCommandsChat = null;      // the chat shown when the list was reset

function slashCommands() {
  // A chat's own command or skill named "board" takes /board; the agents board stays at /agents-board
  const ownBoard = fileCommands.some((item) => item && item.name === "board");
  const builtins = builtinSlashCommands().filter((item) => !(ownBoard && item.name === "board"));
  return builtins.concat(fileCommandItems(fileCommands, builtins.map((item) => item.name)));
}

/**
 * The skills and file commands of the chat after the built-in commands, whose names win. Typed with Enter they go to
 * the engine as a message ("/frontend:test unit"), which runs them; chosen in the menu they write "/name " in the box.
 */
function fileCommandItems(items, taken) {
  const builtin = new Set(taken);
  return (items || []).filter((item) => item && item.name && !builtin.has(item.name)).map((item) => ({
    name: item.name, passThrough: true,
    description: item.description || t(item.kind === "skill" ? "Skill of the project" : "Command of the project"),
    run: () => insertSlash(item.name),
  }));
}

function insertSlash(name) {
  const input = document.getElementById("input");
  if (!input) return;
  input.value = `/${name} `;
  input.setSelectionRange(input.value.length, input.value.length);
  input.focus();
}

/** Asks the extension for the chat's list (src/chat_commands.js "list-commands"); the answer is a "fileCommands" message. */
function askFileCommands(force = false) {
  if (!force && Date.now() - fileCommandsAsked < 10000) return;
  fileCommandsAsked = Date.now();
  vscode.postMessage({ type: "chatCommand", name: "list-commands", argument: "" });
}

/** The list arrived (or the chat changed: []): an open "/" menu shows it at once. */
function setFileCommands(items, reset = false, chat = fileCommandsChat) {
  fileCommands = Array.isArray(items) ? items : [];
  fileCommandsChat = chat;
  if (reset) fileCommandsAsked = 0;
  const input = document.getElementById("input");
  if (popup && popup.kind === "command" && !popup.models && input) {
    if (popup.fromButton) showPopup(slashCommands().map((item) => ({ label: `/${item.name}`, detail: item.description, command: item })));
    else updatePopup(input);
  }
}

function builtinSlashCommands() {
  return [
    { name: "new", description: t("Start a new chat"), run: command("newChat") },
    { name: "history", description: t("Past chats of CarlEgid"), run: command("listConversations") },
    { name: "plan", description: t("Plan mode on/off: explore and propose a plan first"), run: () => setPlanMode(!options.planMode) },
    { name: "model", description: t("Choose the model (the installed ones)"), run: () => openModelMenu() },
    ...(setup.engineSelector ? [{ name: "engine", description: t("Choose the engine of the model (Automatic, Ollama, llama.cpp...)"), run: chatCommand("engine") }] : []),
    { name: "changes", description: t("Review the changes of the last turn"), run: command("openReview") },
    { name: "review", description: t("Review my diff: the uncommitted changes reviewed by CarlEgid"), run: command("command", { name: "reviewDiff" }) },
    { name: "init", description: t("Draft CarlEgid.md from the project (shown as a diff, written only if you confirm)"), run: command("command", { name: "initProject" }) },
    { name: "run", description: t("Open the Run page of the last turn"), run: command("openRun") },
    { name: "browser", description: t("Open the chat in the browser"), run: command("openBrowser") },
    { name: "stop", description: t("Stop the running answer"), run: command("stop") },
    // The same commands as the web interface's dialogs (src/chat_commands.js); an argument follows the name
    { name: "rename", description: t("Rename this chat"), run: chatCommand("rename") },
    { name: "fork", description: t("Continue in a new chat from the last answer (this chat stays as it is)"), run: chatCommand("fork") },
    { name: "resume", description: t("Continue an interrupted chat, or pick one from the archive"), run: chatCommand("resume") },
    { name: "rewind", description: t("Go back to one of your messages: undo the files and/or restart the conversation from there"), run: chatCommand("rewind") },
    { name: "export", description: t("Export this chat as Markdown or JSON"), run: chatCommand("export") },
    { name: "context", description: t("Context in use, broken down by part: system prompt, tools, memories, documents, conversation"), run: chatCommand("context") },
    { name: "status", description: t("Engine, models and memory in use"), run: chatCommand("status") },
    { name: "doctor", description: t("Health checks of this installation (no model is used)"), run: chatCommand("doctor") },
    { name: "stats", description: t("Usage statistics"), run: chatCommand("stats") },
    { name: "hooks", description: t("Project hooks: commands on edits, tool calls, prompt submit, turn stop and chat start (in the browser)"), run: chatCommand("hooks") },
    { name: "permissions", description: t("Folder permissions: allow, ask or deny per folder"), run: chatCommand("permissions") },
    { name: "board", run: chatCommand("board"),
      description: t("Agents board: the live sessions and the projects of several agents (in the browser)") },
    { name: "agents-board", run: chatCommand("board"),
      description: t("Agents board: the live sessions and the projects of several agents (in the browser)") },
    { name: "compact", description: t("Summarise the conversation now (the messages stay in the history)"), run: command("command", { name: "compact" }) },
    { name: "btw", description: t("Side question: answered apart, without stopping the answer in progress"),
      run: (question) => vscode.postMessage({ type: "sideQuestion", question }) },
    { name: "chats", description: t("Open chats: open one, or send it a message"), run: chatCommand("chats") },
    { name: "add-dir", description: t("Add a working folder to this chat (same rules as the project)"), run: chatCommand("add-dir") },
    { name: "worktree", description: t("Run this chat in an isolated git worktree: merge or discard at the end"), run: chatCommand("worktree") },
    { name: "goal", description: t("Pursue an objective over several turns within a budget, until a check proves it (tests pass, a command, a file)"), run: chatCommand("goal") },
  ];
}

function chatCommand(name) {
  return (argument) => vscode.postMessage({ type: "chatCommand", name, argument: argument || "" });
}

function runSlash(text) {
  const name = text.slice(1).split(/\s/)[0].toLowerCase();
  const found = slashCommands().find((item) => item.name === name);
  if (!found || found.passThrough) return false;           // a skill / file command: the engine runs the message
  found.run(text.slice(1 + name.length).trim());          // "/rename Budget 2026": the rest is the argument
  return true;
}

function closePopup() {
  if (popup && popup.node) popup.node.remove();
  popup = null;
}

/** The model picker of /model: every installed model, the chosen one marked; a choice draws the divider line. */
function openModelMenu() {
  const input = document.getElementById("input");
  closePopup();
  const chosen = options.model || "auto";
  popup = { kind: "command", fromButton: true, models: true, start: 0, end: 0, query: "", items: [], node: null,
    index: Math.max(0, (setup.models || ["auto"]).indexOf(chosen)) };
  showPopup([
    ...(setup.models || ["auto"]).map((model) => ({
      label: `${model === chosen ? "● " : "  "}${model === "auto" ? t("Automatic") : model}`,
      detail: modelDetail(model),
      command: { run: () => chooseModel(model) },
    })),
    // engines.selector on: the chosen model's engine, a quick pick of the extension (src/engine_choice.js)
    ...(setup.engineSelector && chosen !== "auto" ? [{ label: `  ${t("Engine…")}`, detail: t("Which program runs {model}", { model: chosen }),
      command: { run: chatCommand("engine") } }] : []),
  ]);                                             // the effort has its own pill beside the model (openEffortMenu)
  input.focus();
}

/** Under a model: what it can do, its size and its context, as the browser's selector (badges, size). */
function modelDetail(model) {
  if (model === "auto") return t("CarlEgid picks the model for each request");
  const info = (setup.modelInfo || {})[model];
  if (!info) return t("Model");
  const parts = [];
  if (info.tools) parts.push(t("agent"));
  if (info.vision) parts.push(t("vision"));
  if (info.thinking) parts.push(t("reasoning"));
  if (info.tuned) parts.push(t("fine-tuned"));
  if (info.remote) parts.push(t("leaves this computer"));
  if (info.params) parts.push(info.params);
  if (info.bytes) parts.push(`${(info.bytes / 1e9).toFixed(1)} GB`);
  if (info.context) parts.push(t("context {k}k", { k: Math.round(info.context / 1024) }));
  return parts.join(" · ") || t("Model");
}

/** Under an effort: what it changes (engine/agents/delegation/budget.py: 8, 20, 35 steps). */
function effortDetail(effort) {
  return t({
    auto: "Effort: CarlEgid picks it for each request",
    fast: "Effort: quick answer, few steps",
    normal: "Effort: balanced, enough steps for most tasks",
    deep: "Effort: more steps for harder tasks",
    heavy: "Effort: the most thorough, slowest",
  }[effort] || "Effort");
}

/** The effort pill's menu: the levels, the chosen one marked, what each does beside it and on hover. */
function openEffortMenu(anchor) {
  const chosen = options.effort || "auto";
  menu(anchor, (setup.efforts || ["auto"]).map((value) => ({
    icon: "brain", label: effortLabel(value), detail: effortDetail(value).replace(/^[^:：]+[:：]\s*/, ""),
    title: effortDetail(value), active: value === chosen, run: () => chooseEffort(value),
  })), "from-left effort-menu");
}

function effortLabel(effort) {
  // Claude's names (the owner, 2026-11-28); the values stay CarlEgid's (engine/agents/strategy/effort_names.py)
  // Claude's own values too (low ... max, as a setting or the engine may give them), never shown raw
  return t({ auto: "Auto", fast: "Low", normal: "Medium", deep: "High", heavy: "Max", low: "Low", medium: "Medium",
    high: "High", xhigh: "High", max: "Max" }[effort] || effort);
}

function chooseEffort(effort) {
  const select = document.getElementById("effort");
  if (select) select.value = effort;
  sendOptions();
  showModelButton();
}

/** At most 12 characters of a model name on its button ("qwen3-coder:30b" -> "qwen3-coder…"); the tooltip has it all. */
function shortModel(model) {
  const name = model === "auto" ? t("Auto") : String(model || "");
  return name.length > 12 ? `${name.slice(0, 11)}…` : name;
}

function showModelButton() {
  const button = document.getElementById("modelButton");
  if (!button) return;
  const model = options.model || "auto";
  const effort = options.effort || "auto";
  button.replaceChildren(el("span", "model-name", shortModel(model)));
  button.title = `${t("Model")}: ${model === "auto" ? t("Automatic") : model}`;
  const pill = document.getElementById("effortButton");
  if (pill) {
    pill.replaceChildren();
    pill.insertAdjacentHTML("afterbegin", I.brain);
    pill.append(el("span", "effort-name", effortLabel(effort)));
    pill.title = `${t("Effort")}: ${effortDetail(effort)}`;
    pill.classList.toggle("raised", effort === "deep" || effort === "heavy");
  }
}

function chooseModel(model) {
  const select = document.getElementById("model");
  if (select) select.value = model;
  if ((options.model || "auto") === model) return;
  sendOptions();
  showModelButton();
  modelDivider(model);
}

/** The "/" button: every command in the list, the text of the box untouched; arrows + Enter or a click run one. */
function openCommandMenu() {
  const input = document.getElementById("input");
  if (popup && popup.fromButton) {
    closePopup();
    return;
  }
  closePopup();
  popup = { kind: "command", fromButton: true, start: 0, end: 0, query: "", items: [], index: 0, node: null };
  showPopup(slashCommands().map((item) => ({ label: `/${item.name}`, detail: item.description, command: item })));
  askFileCommands();
  input.focus();
}

function showPopup(items) {
  if (!popup) return;
  if (popup.node) popup.node.remove();
  popup.items = items;
  popup.index = Math.min(popup.index || 0, Math.max(0, items.length - 1));
  if (!items.length) {
    popup.node = null;
    return;
  }
  const list = el("ul", "popup");
  list.setAttribute("role", "listbox");
  items.forEach((item, index) => {
    const row = el("li", `popup-item${index === popup.index ? " active" : ""}`);
    row.setAttribute("role", "option");
    row.append(el("span", "popup-label", item.label));
    if (item.detail) row.append(el("span", "popup-detail", item.detail));
    row.addEventListener("mousedown", (event) => {
      event.preventDefault();
      popup.index = index;
      acceptPopup();
    });
    list.append(row);
  });
  popup.node = list;
  composer.prepend(list);
}

function updatePopup(input) {
  if (popup && popup.fromButton) closePopup();
  const value = input.value;
  const caret = input.selectionStart;
  if (/^\/[\w:-]*$/.test(value.slice(0, caret)) && !value.slice(caret).trim()) {
    const query = value.slice(1, caret).toLowerCase();
    const previous = popup && popup.kind === "command" ? popup.index : 0;
    if (!popup || popup.kind !== "command") askFileCommands();
    if (popup && popup.node) popup.node.remove();
    popup = { kind: "command", start: 0, end: caret, query, items: [], index: previous, node: null };
    showPopup(slashCommands().filter((item) => item.name.startsWith(query))
      .map((item) => ({ label: `/${item.name}`, detail: item.description, command: item })));
    return;
  }
  const found = M.mentionAt(value, caret);
  if (!found) {
    closePopup();
    return;
  }
  const previousIndex = popup && popup.kind === "mention" && popup.mentionKind === found.kind ? popup.index : 0;
  if (popup && popup.node) popup.node.remove();
  popup = { kind: "mention", mentionKind: found.kind, start: found.start, end: found.end, query: found.query,
    items: [], index: previousIndex, node: null };
  if (!found.kind) {
    showPopup(M.kindSuggestions(found.query).map((k) => ({
      label: `@${k.kind}`, detail: t(k.description), insert: k.argument ? `@${k.kind}:` : `@${k.kind} `, partial: k.argument })));
    return;
  }
  mentionSeq += 1;
  vscode.postMessage({ type: "mentionQuery", kind: found.kind, query: found.query, seq: mentionSeq });
}

function acceptPopup() {
  const input = document.getElementById("input");
  if (!popup || !input || !popup.items.length) return false;
  const item = popup.items[popup.index] || popup.items[0];
  if (popup.kind === "command") {
    if (!popup.fromButton) {
      input.value = "";
      autoGrow(input);
    }
    closePopup();
    item.command.run();
    return true;
  }
  const insert = item.partial ? item.insert : `${item.insert.trimEnd()} `;
  input.value = input.value.slice(0, popup.start) + insert + input.value.slice(popup.end);
  const caret = popup.start + insert.length;
  input.setSelectionRange(caret, caret);
  input.focus();
  closePopup();
  if (item.partial) updatePopup(input);
  return true;
}
