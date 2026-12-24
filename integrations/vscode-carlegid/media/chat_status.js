/**
 * Chat webview, the live state under the conversation: busy, the activity line, the memory clock, the
 * microphone, the context in use and the running sub-agents.
 *
 * Part of the chat webview script: media/chat_base.js, chat_composer.js, chat_popups.js, chat_status.js,
 * chat_turns.js and chat.js are loaded in this order (lib/webview_scripts.js) and share one global scope: the
 * state and the helpers declared in an earlier file are used by the later ones.
 */

"use strict";

// ------------------------------------------------------------------ busy state and activity line
/**
 * One button at the end of the box, as the browser's (the owner, 2026-11-16): a green arrow when it can send, grey with
 * nothing to send or the model down (chat.css); a red square (stop) while CarlEgid works; the arrow again if you type
 * during the work (your words join the task).
 */
function updateSendButton() {
  const stop = document.getElementById("stop");
  const send = document.getElementById("send");
  const input = document.getElementById("input");
  if (!stop || !send) return;
  const typed = Boolean(input && input.value.trim());
  stop.hidden = !busy || typed;
  send.hidden = busy && !typed;
  send.classList.toggle("is-empty", !typed);
}

function setBusy(value) {
  busy = value;
  updateSendButton();
  const input = document.getElementById("input");
  if (input) input.placeholder = value ? t("Queue another message…") : t("Ask CarlEgid…");
  if (!value) {
    clearInterval(ticker);
    ticker = null;
    activityBox.hidden = true;
    clearAgents();                      // the turn is over: no sub-agent line left
  }
  renderMemory();
  renderModelPill();                    // green while a turn uses the model
}

// ------------------------------------------------------------------ memory clock
/**
 * The engine's warm-state of the chat (src/chat_panel.js asks for it): the countdown runs here between two
 * refreshes. opened: a chat just shown, the context ring takes its last known fill (none: hidden).
 */
function setMemory(state, opened) {
  memoryOff = Boolean(state && state.enabled === false);          // the clock switched off in the settings: hidden
  memoryState = state && state.enabled !== false && state.model ? state : null;
  memoryDeadline = memoryState && typeof memoryState.seconds_left === "number" ? Date.now() + memoryState.seconds_left * 1000 : null;
  if (memoryState) followClock(memoryState.loaded);
  const gauge = document.getElementById("gauge");
  if (opened && !busy && gauge) {
    const context = memoryState && memoryState.context;
    if (context) {
      showContext({ fraction: R.contextFraction(context.used, context.window), level: R.contextLevel(context.used, context.window),
        context: R.formatContext(context.used, context.window) });
    } else resetContext();
  }
  renderMemory();
}

function renderMemory() {
  const chip = document.getElementById("memoryClock");
  if (!chip) return;
  // Always in the row, as the browser's (the owner, 2026-11-16): a small clock and "20m"; a new chat shows "0m"
  chip.hidden = memoryOff;
  const dot = el("span", "memory-dot");
  dot.innerHTML = I.clock;
  if (!memoryState) {
    clearInterval(memoryTicker);
    memoryTicker = null;
    chip.replaceChildren(dot, el("span", "memory-text", "0m"));
    chip.className = "memory-clock cold unloaded";
    chip.title = t("Chat cold: the next message re-reads the conversation");
    chip.setAttribute("aria-label", chip.title);
    return;
  }
  const left = memoryDeadline === null ? null : Math.max(0, (memoryDeadline - Date.now()) / 1000);
  const parts = R.memoryClockParts({ ...memoryState, busy: busy || memoryState.busy }, left, t);
  chip.replaceChildren(dot, el("span", "memory-text", parts.label));
  chip.className = `memory-clock ${parts.warm ? "warm" : "cold"} ${parts.level}`;
  chip.title = parts.lines.join("\n");
  chip.setAttribute("aria-label", parts.lines.join(". "));
  if (left !== null && left > 0 && !busy) {
    if (!memoryTicker) memoryTicker = setInterval(renderMemory, 1000);
  } else {
    clearInterval(memoryTicker);
    memoryTicker = null;
  }
}

// ------------------------------------------------------------------ the Model pill
/** The chat's model, loaded by a click on the grey pill ("" = the engine's default). */
function chosenModel() {
  return options.model && options.model !== "auto" ? options.model : "";
}

/** The engine's /api/ollama/power state (src/chat_panel.js asks for it); null hides the pill (network user). */
function setModelPower(state) {
  modelPower = state || null;
  modelPowerChanging = false;
  renderModelPill();
}

function renderModelPill() {
  const pill = document.getElementById("modelPill");
  if (!pill) return;
  pill.hidden = !modelPower;
  const parts = modelPower && R.modelPillParts(modelPower, { inUse: busy, changing: modelPowerChanging, model: chosenModel() }, t);
  // No model loaded: every icon of the box grey (chat.css), as the browser's (the owner, 2026-11-16, evening)
  composer.classList.toggle("model-unloaded", Boolean(parts && !parts.on));
  const modelButton = document.getElementById("modelButton");
  if (modelButton) modelButton.classList.toggle("model-up", Boolean(parts && parts.on));   // the model's name green
  if (!parts) return;
  pill.classList.toggle("on", parts.on);
  pill.classList.toggle("off", !parts.on);
  pill.classList.toggle("in-use", parts.on && busy);
  pill.classList.toggle("busy", modelPowerChanging);
  pill.title = parts.lines.join("\n");
  pill.setAttribute("aria-pressed", String(parts.on));
  pill.setAttribute("aria-label", `${t("Model")}: ${parts.lines.join(". ")}`);
}

/** The memory clock saw the chat's model loaded / unloaded: a change the pill does not show is asked again. */
function followClock(loaded) {
  if (typeof loaded !== "boolean" || loaded === clockLoaded) return;
  clockLoaded = loaded;
  if (modelPower && !modelPowerChanging && loaded !== Boolean(modelPower.on)) vscode.postMessage({ type: "ollamaPower" });
}

function setVoice(state) {
  voice = state;
  const mic = document.getElementById("mic");
  if (!mic) return;
  mic.classList.toggle("recording", state === "recording");
  mic.classList.toggle("transcribing", state === "transcribing");
  mic.title = state === "recording" ? t("Recording: click to stop and transcribe")
    : state === "transcribing" ? t("Transcribing…") : t("Dictate (click again to stop)");
}

// While the model only thinks or works, the line shows one playful word per turn instead (setting
// carlegid.playfulWords, on by default; the plain phase stays in its tooltip), as the browser's activity line
// (interface/js/components/activity_line.js PLAYFUL_WORDS: the same words, a test checks it)
const PLAYFUL_WORDS = ["Pondering…", "Mulling it over…", "Connecting the dots…", "Untangling…",
  "Weighing the options…", "Puzzling it out…", "Tinkering…", "Brewing ideas…"];
let turnWord = "";                    // the playful word of the running turn (chosen when it starts)
let activityNodes = null;             // the line's spans, built once and only their text changed every second

function pickTurnWord() {
  turnWord = PLAYFUL_WORDS[Math.floor(Math.random() * PLAYFUL_WORDS.length)];
}

/** The text of the phase: the turn's playful word in place of the plain "Thinking…" / "Working…". */
function shownPhase(parts) {
  const phase = String(activity.phase || "working");
  const plain = R.PHASE_TEXTS[phase] || (phase.startsWith("tool:") ? "" : R.PHASE_TEXTS.working);
  const playful = options.playfulWords !== false && (plain === R.PHASE_TEXTS.thinking || plain === R.PHASE_TEXTS.working);
  if (playful && !turnWord) pickTurnWord();
  return playful ? { text: t(turnWord), title: parts.phase } : { text: parts.phase, title: "" };
}

function renderActivity() {
  if (!activity || !busy) {
    activityBox.hidden = true;
    return;
  }
  const parts = R.activityParts(activity, t, (Date.now() - activityAt) / 1000);
  activityBox.hidden = false;
  if (!activityNodes || activityNodes.phase.parentNode !== activityBox) {
    const mark = el("span", "working");
    mark.innerHTML = I.mark;
    activityNodes = { phase: el("span", "phase"), model: el("span", "model-name"), meta: el("span", "meta"), label: el("span", "label") };
    activityBox.replaceChildren(mark, activityNodes.phase, activityNodes.model, activityNodes.meta, activityNodes.label);
  }
  const phase = shownPhase(parts);
  const meta = [parts.elapsed, parts.tokens, parts.thinking, t("esc to interrupt")].filter(Boolean).join(" · ");
  const model = activity.phase === "loading_model" && activity.model ? activity.model : "";
  const texts = { phase: phase.text, model, meta: `(${meta})`, label: parts.label };
  for (const [name, text] of Object.entries(texts)) {
    const node = activityNodes[name];
    if (node.textContent !== text) node.textContent = text;
    node.hidden = !text;
  }
  activityNodes.phase.title = phase.title;
  showContext(parts);
}

/** The context ring: kept after the turn (the last known value), like the size of the conversation itself. */
function showContext(parts) {
  const gauge = document.getElementById("gauge");
  if (!gauge || !parts || parts.fraction === null || parts.fraction === undefined) return;
  const percent = fillRing(gauge, parts.fraction);
  gauge.className = `context-ring ${parts.level || ""}`.trim();
  gauge.hidden = false;
  gauge.title = `${t("Context in use: {percent}% ({detail})", { percent, detail: parts.context })}\n${t("Click to compact the conversation now")}`;
  gauge.setAttribute("aria-label", gauge.title);
}

/** The ring of a chat with no known fill (a new chat, an unknown model): empty, "0%", still in the row. */
function resetContext() {
  const gauge = document.getElementById("gauge");
  if (!gauge) return;
  fillRing(gauge, 0);
  gauge.className = "context-ring";
  gauge.hidden = false;
  gauge.title = t("Context in use: not measured yet (it appears after the first answer)");
  gauge.setAttribute("aria-label", gauge.title);
}

/** The ring's arc and the percentage inside it (0-1 in, the rounded percent out). */
function fillRing(gauge, fraction) {
  const circumference = 2 * Math.PI * 14;
  const fill = gauge.querySelector(".ring-fill");
  if (fill) {
    fill.style.strokeDasharray = `${circumference}`;
    fill.style.strokeDashoffset = `${circumference * (1 - fraction)}`;
  }
  const percent = Math.round(fraction * 100);
  const text = gauge.querySelector(".context-pct");
  if (text) text.textContent = `${percent}%`;
  return percent;
}

// ------------------------------------------------------------------ the Agents pill and the running sub-agents
/**
 * The Agents pill of the box, as the browser's (the owner, 2026-11-16): bordered, grey while none runs, green while
 * sub-agents work, red while they are blocked for this user (a click on "Agents" blocks / unblocks them through
 * /api/system/agents-block, src/chat_message_requests.js). The caret ▾ is always there (the owner, 2026-12-10, as the
 * browser's): while some run, their count beside it expands the list (name and kind, task, elapsed time, state); with
 * none at work it lists the agents ready to use (asked to the extension: {type: "agentsAvailable"}) and a button that
 * opens the Library in the browser. A click elsewhere or Escape closes it. Every "agents" event carries the whole list.
 */
let agentsReady = null;          // the agents ready to use ({builtIn, custom, domain}), null until asked
let agentsCloser = false;        // the document listeners that close the list, added once
function setAgents(event) {
  agents = Array.isArray(event.agents) ? event.agents.filter((agent) => agent && agent.id) : [];
  if (typeof event.now === "number") agentsOffset = Date.now() / 1000 - event.now;
  if (!agents.length) {
    clearAgents();
    return;
  }
  renderAgents();
  if (!agentsTicker) agentsTicker = setInterval(tickAgents, 1000);
}

/** The engine's answer about the block (null: not known, an older engine: allowed). */
function setAgentsBlocked(state) {
  agentsBlocked = Boolean(state && state.blocked);
  agentsBlockChanging = false;
  renderAgents();
}

function clearAgents() {
  agents = [];
  agentsExpanded = false;
  clearInterval(agentsTicker);
  agentsTicker = null;
  renderAgents();
}

/** "Agents-L" (the local agents, as the browser's pill) with its light: the block's switch (aria-pressed), always shown. */
function agentsSwitch() {
  const button = el("button", "agents-switch");
  button.type = "button";
  button.append(el("span", "agents-dot"), el("span", "agents-switch-text", t("Agents-L")));
  button.setAttribute("aria-pressed", String(agentsBlocked));
  button.title = agentsBlocked ? t("Agents blocked for you: CarlEgid starts no sub-agent for your chats (click to unblock)")
    : agents.length ? t("{agents} running: CarlEgid is using agents (click to block new agents)", { agents: R.agentsCountText(agents.length, t) })
      : t("Agents allowed: CarlEgid may start sub-agents (click to block them)");
  button.setAttribute("aria-label", `${t("Agents-L")}: ${button.title}`);
  button.addEventListener("click", () => {
    if (agentsBlockChanging) return;
    agentsBlockChanging = true;
    vscode.postMessage({ type: "agentsBlock", blocked: !agentsBlocked });
  });
  return button;
}

/** The extension's answer: the agents ready to use. */
function setAgentsAvailable(data) {
  agentsReady = { builtIn: data.builtIn || [], custom: data.custom || [], domain: data.domain || [] };
  if (agentsExpanded && !agents.length) renderAgents();
}

function closeAgentsList() {
  if (!agentsExpanded) return;
  agentsExpanded = false;
  renderAgents();
}

function renderAgents() {
  if (!agentsBox) return;
  const running = agents.length > 0;
  agentsBox.className = `agents ${agentsBlocked ? "blocked" : running ? "lit" : "idle"}`;
  agentsBox.replaceChildren(agentsSwitch());
  agentsBox.hidden = false;
  if (!agentsCloser && typeof document.addEventListener === "function") {
    agentsCloser = true;
    document.addEventListener("click", closeAgentsList);
    document.addEventListener("keydown", (event) => { if (event.key === "Escape") closeAgentsList(); });
  }
  const toggle = el("button", "agents-toggle");
  toggle.type = "button";
  toggle.setAttribute("aria-expanded", String(agentsExpanded));
  const what = running ? (agentsExpanded ? t("Hide the running agents") : t("Show the running agents"))
    : (agentsExpanded ? t("Hide the available agents") : t("Show the available agents"));
  toggle.title = running ? `${R.agentsCountText(agents.length, t)}: ${what}` : what;
  toggle.setAttribute("aria-label", toggle.title);
  if (running) toggle.append(el("span", "agents-text", R.agentsCountText(agents.length, t)));
  toggle.append(el("span", "agents-caret", "▾"));
  toggle.addEventListener("click", (event) => {
    if (event && event.stopPropagation) event.stopPropagation();
    agentsExpanded = !agentsExpanded;
    if (agentsExpanded && !agents.length) vscode.postMessage({ type: "agentsAvailable" });   // read again at each opening
    renderAgents();
    const again = agentsBox.querySelector(".agents-toggle");
    if (again) again.focus();
  });
  agentsBox.append(toggle);
  if (agentsExpanded && !running) {
    agentsBox.append(readyAgentsList());
    return;
  }
  if (agentsExpanded) {
    const list = el("ul", "agents-list");
    for (const row of R.agentRows(agents, t, Date.now() / 1000, agentsOffset)) {
      const item = el("li", "agents-item");
      item.setAttribute("data-state", row.stateKey);
      const task = el("span", "agents-task", row.task);
      task.title = row.task;
      item.append(el("span", "agents-name", row.name), task, el("span", "agents-elapsed", row.elapsed),
        el("span", "agents-state", row.state));
      list.append(item);
    }
    agentsBox.append(list);
  }
}

/** With no agent at work: the agents ready to use, then the button to the Library (opened in the browser). */
function readyAgentsList() {
  const list = el("ul", "agents-list agents-ready-list");
  list.addEventListener("click", (event) => { if (event && event.stopPropagation) event.stopPropagation(); });
  list.append(el("li", "agents-head", agentsBlocked ? t("Agents blocked: CarlEgid starts none until you unblock them.")
    : t("No agent at work now. Ready to use:")));
  for (const row of R.availableAgentRows(agentsReady, t)) {
    const item = el("li", "agents-item agents-ready");
    const task = el("span", "agents-task", row.task);
    task.title = row.task;
    item.append(el("span", "agents-name", row.name), task);
    list.append(item);
  }
  const library = el("button", "agents-library", t("Create or manage agents"));
  library.type = "button";
  library.addEventListener("click", () => {
    agentsExpanded = false;
    renderAgents();
    vscode.postMessage({ type: "chatCommand", name: "library" });
  });
  const actions = el("li", "agents-actions");
  actions.append(library);
  list.append(actions);
  return list;
}

/** Once a second: only the elapsed times change between two events. */
function tickAgents() {
  if (!agentsBox || !agentsExpanded) return;
  const rows = R.agentRows(agents, t, Date.now() / 1000, agentsOffset);
  agentsBox.querySelectorAll(".agents-elapsed").forEach((node, index) => {
    if (rows[index]) node.textContent = rows[index].elapsed;
  });
}
