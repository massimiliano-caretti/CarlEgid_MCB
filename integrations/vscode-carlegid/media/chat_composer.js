/**
 * Chat webview, the input box: mode, model, effort and verification chips, attachments (+, drop, pasted
 * images), the active file, the keyboard (Enter, Shift+Tab, ArrowUp, Esc) and sending.
 *
 * Part of the chat webview script: media/chat_base.js, chat_composer.js, chat_popups.js, chat_status.js,
 * chat_turns.js and chat.js are loaded in this order (lib/webview_scripts.js) and share one global scope: the
 * state and the helpers declared in an earlier file are used by the later ones.
 */

"use strict";

// ------------------------------------------------------------------ composer
/** CarlEgid's face in a round button just before Send, where the browser keeps the face of who answers
 * (its voice conversation button): a click opens his companion window, his animated face reading the answers aloud. */
function voiceFace() {
  const face = document.body && document.body.dataset ? document.body.dataset.face : "";
  if (!face) return null;
  const button = el("button", "icon-button voice-face-button");
  button.type = "button";
  button.id = "voiceFace";
  button.title = t("Open CarlEgid's window: his animated face reads his answers aloud");
  button.setAttribute("aria-label", button.title);
  const img = el("img", "voice-face");
  img.src = face;
  img.alt = "";
  button.append(img);
  button.addEventListener("click", () => vscode.postMessage({ type: "command", name: "companion" }));
  return button;
}

function selectChip(id, values, current, describe, title) {
  const node = el("select", "chip-select");
  node.id = id;
  node.title = title;
  for (const value of values) {
    const option = el("option", "", describe(value));
    option.value = value;
    node.append(option);
  }
  if (current && !values.includes(current)) {
    const option = el("option", "", current);
    option.value = current;
    node.append(option);
  }
  node.value = current || values[0] || "";
  node.addEventListener("change", () => {
    if (id === "model") {
      const model = node.value;
      node.value = options.model || "auto";
      chooseModel(model);
      return;
    }
    sendOptions();
  });
  return node;
}

function sendOptions() {
  const value = (id) => (document.getElementById(id) || {}).value;
  options = { ...options, model: value("model"), effort: value("effort"), verification: value("verification") };
  vscode.postMessage({ type: "options", options: { model: options.model, effort: options.effort, verification: options.verification,
    planMode: Boolean(options.planMode), permissionMode: permissionModeOf(options) } });
}

// The permission mode of the chat (engine/security/permissions/permission_modes.py), in Claude Code's order: Ask ->
// Accept edits -> Plan -> Approve everything (only with carlegid.allowApproveEverything) -> Auto (only when the engine
// offers it: agent.auto_mode, capability "auto_mode"); Shift+Tab cycles them, a click on the chip opens their menu
function permissionModes() {
  const features = (setup && setup.features) || [];
  return ["ask", "accept_edits", "plan", ...(options.approveEverything ? ["full"] : []),
    ...(features.includes("auto_mode") ? ["auto"] : [])];
}

function permissionModeOf(state) {
  return state.planMode ? "plan" : state.fullAccess ? "full" : state.autoMode ? "auto" : state.acceptEdits ? "accept_edits" : "ask";
}

function nextPermissionMode(mode) {
  const modes = permissionModes();
  return modes[(modes.indexOf(mode) + 1) % modes.length];
}

/** What each mode does: [short line under it, the full explanation on hover]. */
function permissionModeTexts(mode) {
  return {
    ask: [t("asks before every change"),
      t("CarlEgid asks before changing files or running commands (Shift+Tab to switch)")],
    accept_edits: [t("edits files without asking"),
      t("Accept edits: file edits and new files inside the project run without asking; deletes and commands still ask (Shift+Tab to switch)")],
    plan: [t("read-only, proposes a plan"),
      t("Plan mode: CarlEgid explores read-only and answers with a plan to approve (Shift+Tab to switch)")],
    full: [t("asks only for outward actions, installs, deletes and hardware"),
      t("Approve everything: CarlEgid edits and runs without asking; outward actions, installs, deletes and hardware still ask. Only for this message's chat, never remembered (Shift+Tab to switch)")],
    auto: [t("a guardian approves the safe actions"),
      t("Auto: the permission guardian approves by itself only the low-risk, reversible actions inside the project; everything else asks as in Ask (Shift+Tab to switch)")],
  }[mode];
}

const PERMISSION_MODE_LABELS = { ask: "Ask", accept_edits: "Accept edits", plan: "Plan", full: "Approve everything", auto: "Auto" };
const PERMISSION_MODE_ICONS = { ask: "edit", accept_edits: "edit", plan: "pause", full: "bolt", auto: "pulse" };

/** A click on the chip: the three modes in a small menu, the current one marked (Shift+Tab still cycles them). */
function openPermissionModeMenu(anchor) {
  const current = permissionModeOf(options);
  menu(anchor, permissionModes().map((mode) => {
    const [detail, title] = permissionModeTexts(mode);
    return { icon: PERMISSION_MODE_ICONS[mode], label: t(PERMISSION_MODE_LABELS[mode]), detail, title,
      active: mode === current, run: () => setPermissionMode(mode) };
  }), "from-left mode-menu");
}

function setPermissionMode(mode, notify = true) {
  const chosen = permissionModes().includes(mode) ? mode : "ask";
  options.planMode = chosen === "plan";
  options.acceptEdits = chosen === "accept_edits";
  options.fullAccess = chosen === "full";
  options.autoMode = chosen === "auto";
  const chip = document.getElementById("mode");
  if (chip) {
    chip.classList.toggle("plan", options.planMode);
    chip.classList.toggle("accept-edits", options.acceptEdits);
    chip.classList.toggle("full-access", options.fullAccess);
    chip.classList.toggle("auto-mode", options.autoMode);
    chip.dataset.mode = chosen;
    chip.replaceChildren();
    chip.insertAdjacentHTML("afterbegin", I[PERMISSION_MODE_ICONS[chosen]] || I.edit);
    chip.append(el("span", "", { plan: t("Plan"), accept_edits: t("Accept edits"), ask: t("Ask"),
      full: t("Approve everything"), auto: t("Auto") }[chosen]));
    chip.title = `${permissionModeTexts(chosen)[1]}\n${t("Click to choose the mode")}`;
  }
  if (notify) sendOptions();
}

/** Plan on / off (the /plan command and the extension's toggle): off = Ask. */
function setPlanMode(on, notify = true) {
  setPermissionMode(on ? "plan" : options.acceptEdits ? "accept_edits" : "ask", notify);
}

function buildComposer() {
  composer.replaceChildren();
  const box = el("div", "input-box");
  const input = el("textarea");
  input.id = "input";
  input.rows = 1;
  input.placeholder = t("Ask CarlEgid…");
  input.title = t("Ask CarlEgid to work on this project… (@ to add context, / for commands)");
  const footer = el("div", "input-footer");
  const left = el("div", "input-left");
  const mode = el("button", "chip mode");
  mode.id = "mode";
  mode.type = "button";
  mode.setAttribute("aria-haspopup", "menu");
  mode.addEventListener("click", () => openPermissionModeMenu(mode));
  // The file CarlEgid sees (the active editor, shared as context): click to open it
  const file = el("button", "chip file-chip");
  file.id = "activeFile";
  file.type = "button";
  file.hidden = true;
  file.addEventListener("click", () => file.dataset.path && vscode.postMessage({ type: "openFile", path: file.dataset.path, line: 1 }));
  const right = el("div", "input-right");
  const settingsButton = iconButton("gear", t("Verification of code changes"), (event) => toggleSettings(event.currentTarget), "settings");
  settingsButton.id = "settingsButton";
  // The ring of the context in use, as the browser's (the owner, 2026-11-16): a circle that fills, only its percentage
  // inside, always in the row (0% until measured); a click compacts the chat (not during an answer)
  const gauge = el("button", "context-ring");
  gauge.id = "gauge";
  gauge.type = "button";
  gauge.innerHTML = '<svg viewBox="0 0 32 32" width="32" height="32" aria-hidden="true"><circle class="ring-track" cx="16" cy="16" r="14"/>'
    + '<circle class="ring-fill" cx="16" cy="16" r="14" transform="rotate(-90 16 16)"/></svg>';
  gauge.append(el("span", "context-pct", "0%"));
  gauge.title = t("Context in use: not measured yet (it appears after the first answer)");
  gauge.addEventListener("click", () => { if (!busy) vscode.postMessage({ type: "command", name: "compact" }); });
  // Memory clock: a small clock and the minutes the chat's model stays loaded ("20m"; "0m" for a new chat), always shown
  const memory = el("span", "memory-clock");
  memory.id = "memoryClock";
  memory.tabIndex = 0;
  memory.setAttribute("role", "status");
  const models = selectChip("model", setup.models || ["auto"], options.model || "auto",
    (value) => (value === "auto" ? t("Automatic") : value), t("Model"));
  const efforts = selectChip("effort", setup.efforts || [], options.effort || "auto", (value) => t({
    auto: "Automatic", fast: "Low", normal: "Medium", deep: "High", heavy: "Max" }[value] || value), t("Effort"));
  const levels = selectChip("verification", setup.verificationLevels || [], options.verification || "", (value) => t({
    "": "Default", off: "Off", light: "Light", standard: "Standard", thorough: "Thorough" }[value] || value),
  t("Verification of code changes"));
  const mic = iconButton("mic", t("Dictate (click again to stop)"), () => {
    if (voice === "transcribing") return;
    vscode.postMessage({ type: "voice", action: voice === "recording" ? "stop" : "start" });
  }, "mic");
  mic.id = "mic";
  const send = iconButton("send", t("Send (Enter)"), submit, "send");
  send.id = "send";
  const stop = iconButton("stop", t("Stop (Esc)"), () => vscode.postMessage({ type: "stop" }), "stop");
  stop.id = "stop";
  stop.hidden = true;
  const settingsPanel = el("div", "settings-panel");
  settingsPanel.id = "settingsPanel";
  settingsPanel.hidden = true;
  models.hidden = true;                           // kept for the options: the model chip chooses model and effort
  efforts.hidden = true;
  settingsPanel.append(models, efforts, labelled(t("Checks"), levels));
  const modelButton = el("button", "chip model-button");
  modelButton.id = "modelButton";
  modelButton.type = "button";
  modelButton.addEventListener("click", () => (popup && popup.models ? closePopup() : openModelMenu()));
  // The effort beside the model, always in sight (the owner, 2026-11-28, as the browser's pill): Auto, Low, Medium,
  // High, Max; a click opens the levels, each with what it does
  const effortButton = el("button", "chip effort-button");
  effortButton.id = "effortButton";
  effortButton.type = "button";
  effortButton.addEventListener("click", () => openEffortMenu(effortButton));
  // One button for files and images, as the browser's (the owner, 2026-11-28): a small paperclip then a small camera,
  // its menu the "+" one (files, context, the checks)
  const plusButton = iconButton("plus", t("Add files, context and more"), (event) => openPlusMenu(event.currentTarget), "plus-button");
  plusButton.innerHTML = `<span class="combo-icons">${I.paperclip}${I.camera}</span>`;
  // The Model pill (engine/llm/residency/ollama_power.py) where the ON / OFF switch was, on the side opposite the
  // microphone: grey with no model loaded, green when loaded or in use; a click unloads / loads (chat_status.js)
  const power = el("button", "model-pill off");
  power.id = "modelPill";
  power.type = "button";
  power.hidden = true;
  power.innerHTML = I.power;                      // only the classic power icon (the owner, 2026-11-16, evening)
  power.addEventListener("click", () => {
    if (power.classList.contains("busy") || !modelPower) return;
    const turnOn = !power.classList.contains("on");
    modelPowerChanging = true;
    renderModelPill();
    vscode.postMessage({ type: "ollamaPower", on: turnOn, model: chosenModel() });
  });
  // Remote control through Telegram: green R on, grey R off, amber R on with an error; the first click (nothing
  // set up yet) and right-click open the setup in the browser (#/command/remote)
  const remote = el("button", "remote-switch off", "R");
  remote.id = "remoteSwitch";
  remote.type = "button";
  remote.hidden = true;
  remote.addEventListener("click", () => {
    if (remote.classList.contains("busy")) return;
    if (remote.dataset.mode === "setup") { vscode.postMessage({ type: "remoteControlSetup" }); return; }
    remote.classList.add("busy");
    vscode.postMessage({ type: "remoteControl", on: remote.dataset.mode === "off" });
  });
  remote.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    vscode.postMessage({ type: "remoteControlSetup" });
  });
  // A square with a slash, as in the browser: "/" written in an empty box with the list open (a box with text: the list)
  const slashButton = iconButton("slash", t("Commands"), () => {
    if ((document.getElementById("input") || {}).value) openCommandMenu();
    else insertTrigger("/");
  }, "slash-button");
  // The browser's order (the owner, 2026-11-16): power, R, paperclip and camera, commands, ring, clock, Agents, model, ...
  // "Add context" only in the paperclip and camera menu (the owner, 2026-12-09: the separate button was a double)
  left.append(power, remote, plusButton, slashButton, gauge, memory, ...webSwitchesNodes(), ...(agentsBox ? [agentsBox] : []), modelButton, effortButton,
    settingsButton, file);
  right.append(...[mode, voiceFace(), send, stop].filter(Boolean));   // his face just before Send, as the browser's
  clearAgents();                                  // the grey Agents pill until a sub-agent starts
  footer.append(left, right);
  watchFooterFit(footer);
  const chips = el("div", "attachment-chips");
  chips.id = "attachmentChips";
  chips.hidden = true;
  // The text and the microphone on one line, the icons below a thin divider (the owner, 2026-11-16, as the browser's)
  const line = el("div", "input-line");
  line.append(input, mic);
  box.append(chips, line, footer);
  composer.append(settingsPanel, box);
  setPermissionMode(permissionModeOf(options), false);
  showModelButton();
  vscode.postMessage({ type: "ollamaPower" });          // state of the Model pill, then once a minute
  if (!powerPoller) powerPoller = setInterval(() => { if (!document.hidden) vscode.postMessage({ type: "ollamaPower" }); }, 60000);
  vscode.postMessage({ type: "agentsBlock" });          // the Agents pill: blocked or not for this user (red / grey)
  vscode.postMessage({ type: "remoteControl" });        // state of the R button of the remote control, the same way
  if (!remotePoller) remotePoller = setInterval(() => { if (!document.hidden) vscode.postMessage({ type: "remoteControl" }); }, 60000);

  input.addEventListener("input", () => { autoGrow(input); recall = -1; updatePopup(input); updateSendButton(); });
  input.addEventListener("click", () => updatePopup(input));
  input.addEventListener("blur", () => setTimeout(() => { if (!(popup && popup.fromButton)) closePopup(); }, 150));
  input.addEventListener("paste", (event) => pasteImages(event));
  input.addEventListener("keydown", (event) => onKey(event, input));
  // Drag and drop on the box: files of the computer are attached (like +), files of VS Code's explorer become
  // @file mentions, dragged text (from the chat or elsewhere) is inserted where it is dropped
  const carriesFiles = (event) => [...(event.dataTransfer.types || [])].some((type) => type === "Files" || type === "text/uri-list");
  box.addEventListener("dragover", (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    box.classList.add("drop");
  });
  box.addEventListener("dragleave", () => box.classList.remove("drop"));
  box.addEventListener("drop", (event) => {
    event.preventDefault();
    box.classList.remove("drop");
    const files = [...(event.dataTransfer.files || [])];
    if (files.length) {
      dropFiles(files);
      return;
    }
    if (carriesFiles(event)) {
      const uris = (event.dataTransfer.getData("text/uri-list") || "")
        .split(/\r?\n/).map((line) => line.trim()).filter((line) => line && !line.startsWith("#"));
      if (uris.length) vscode.postMessage({ type: "dropFiles", uris });
      return;
    }
    const text = event.dataTransfer.getData("text/plain");
    if (text) insertText(text);
  });
}

function renderAttachments() {
  const box = document.getElementById("attachmentChips");
  if (!box) return;
  box.replaceChildren();
  box.hidden = !attachments.length;
  for (const file of attachments) {
    const chip = el("span", `attachment-chip${file.uploading ? " uploading" : ""}`);
    chip.title = file.name;
    if (file.preview) {
      const image = el("img");
      image.src = file.preview;
      image.alt = "";
      chip.append(image);
    }
    chip.append(el("span", "attachment-name", file.uploading ? `${file.name} …` : file.name));
    if (!file.uploading) {
      chip.append(iconButton("close", t("Remove"), () => {
        attachments = attachments.filter((item) => item !== file);
        renderAttachments();
        updateSendButton();
      }, "remove"));
    }
    box.append(chip);
  }
}

/** Files dropped from the computer: read here, uploaded to the chat by the extension, sent with the next message. */
function dropFiles(files) {
  for (const file of files.slice(0, 10)) {
    if (file.size > 50 * 1024 * 1024) {
      notice(t("{name} is too large to attach ({size} MB, limit {limit} MB)", { name: file.name, size: Math.round(file.size / 1048576), limit: 50 }), "error");
      continue;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const placeholder = { name: file.name, uploading: true, key: uploadKey(), preview: file.type.startsWith("image/") ? reader.result : null };
      attachments.push(placeholder);
      renderAttachments();
      vscode.postMessage({ type: "pasteImage", name: file.name, dataUrl: reader.result, key: placeholder.key, anyFile: true });
    };
    reader.readAsDataURL(file);
  }
}

/** Images pasted in the box (Ctrl+V of a screenshot): uploaded to the chat like the files added with +. */
function pasteImages(event) {
  const items = [...((event.clipboardData && event.clipboardData.items) || [])].filter((item) => item.type.startsWith("image/"));
  if (!items.length) return;
  event.preventDefault();
  items.forEach((item, index) => {
    const blob = item.getAsFile();
    if (!blob) return;
    const reader = new FileReader();
    reader.onload = () => {
      const extension = (item.type.split("/")[1] || "png").replace("jpeg", "jpg");
      // Several images in one paste share the second: a suffix keeps their names apart
      const name = `pasted-${new Date().toISOString().replace(/\D/g, "").slice(0, 14)}${index ? `-${index + 1}` : ""}.${extension}`;
      const placeholder = { name, uploading: true, key: uploadKey(), preview: reader.result };
      attachments.push(placeholder);
      renderAttachments();
      vscode.postMessage({ type: "pasteImage", name, dataUrl: reader.result, key: placeholder.key });
    };
    reader.readAsDataURL(blob);
  });
}

/** A key of its own for every upload: the answer fills its placeholder even when two files share a name. */
function uploadKey() {
  uploadSeq += 1;
  return `upload-${uploadSeq}`;
}

function labelled(text, control) {
  const row = el("label", "settings-row");
  row.append(el("span", "settings-label", text), control);
  return row;
}

// ------------------------------------------------------------------ the row of icons on one line whenever it can be
const FOOTER_FITS = [[], ["fit-compact"], ["fit-compact", "fit-tight"]];

/** True when the visible icons of the row's left group all stand on one line (Send's group never wraps). */
function footerOneLine(left) {
  let first = null;
  for (const item of left.children) {
    const box = item.getBoundingClientRect();
    if (!box.width) continue;                                // hidden or empty
    const top = box.top;
    if (first === null) first = top;
    else if (Math.abs(top - first) > 12) return false;      // the icons differ in height by a few pixels, a line by ~30
  }
  return true;
}

/**
 * The owner, 2026-12-10 ("va a capo anche quando non serve"): the icons go to a second line only when nothing else
 * makes them fit. The row is tried as it is, then with the mode and the effort as icons only, then with the clock's
 * minutes alone and a shorter model name; the first that fits on one line stays, else the most compact one wraps
 * (whole icons, never scaled down or overlapping). The open file's chip gives way by itself (chat.css). Measured on
 * the icons each time, so a longer model name, a new icon or another language refits.
 */
function fitFooter(footer) {
  const composer = document.getElementById("composer");
  const left = footer && footer.querySelector(".input-left");
  if (!composer || !left || !footer.isConnected) return;
  const every = FOOTER_FITS[FOOTER_FITS.length - 1];
  for (const fit of FOOTER_FITS) {
    composer.classList.remove(...every);
    if (fit.length) composer.classList.add(...fit);
    if (footerOneLine(left)) return;
  }
}

/** Refits the row when the panel is resized or its icons change (a model name, the file, an icon shown or hidden). */
function watchFooterFit(footer) {
  let pending = 0;
  const refit = () => {
    if (pending) return;
    pending = (window.requestAnimationFrame || setTimeout)(() => { pending = 0; fitFooter(footer); });
  };
  // the classes go on #composer, outside what the MutationObserver watches: a refit never triggers another
  if (typeof ResizeObserver === "function") new ResizeObserver(refit).observe(document.getElementById("composer") || footer);
  if (typeof MutationObserver === "function") {
    new MutationObserver(refit).observe(footer, { childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ["hidden", "class"] });
  }
  refit();
}

/** The "+" menu: the row's own actions in one list (files, @ context, the checks), as the browser's "+". */
function openPlusMenu(anchor) {
  menu(anchor, [
    { icon: "paperclip", label: t("Add files or images"), run: command("attach") },
    { icon: "context", label: t("Add context (@file, @folder, @symbol, @problems, @terminal, @git-diff)"), run: () => insertTrigger("@") },
    { icon: "gear", label: t("Verification of code changes"), run: () => toggleSettings(document.getElementById("settingsButton")) },
  ], "from-left");
}

/** The gear: model, effort and checks of the next request, in a small panel above the box. */
function toggleSettings(button) {
  const panel = document.getElementById("settingsPanel");
  panel.hidden = !panel.hidden;
  button.classList.toggle("active", !panel.hidden);
}

function showActiveFile(data) {
  const chip = document.getElementById("activeFile");
  if (!chip) return;
  chip.hidden = !data || !data.name;
  if (chip.hidden) return;
  chip.replaceChildren();
  chip.insertAdjacentHTML("afterbegin", I.code);
  chip.append(el("span", "", data.name));
  chip.dataset.path = data.path || "";
  chip.title = t("CarlEgid sees this file (the open editor is shared as context)");
}

function autoGrow(input) {
  input.style.height = "auto";
  const limit = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--input-max")) || 200;
  input.style.height = `${Math.min(input.scrollHeight, limit, Math.round(window.innerHeight * 0.4))}px`;
}

/** The "@" / "/" buttons of the input box: the character typed for you, with its list open. */
function insertTrigger(char) {
  const input = document.getElementById("input");
  if (char === "/") {
    if (input.value.trim()) {
      input.focus();
      return;
    }
    input.value = "";
    insertText("/");
  } else {
    const before = input.value.slice(0, input.selectionStart);
    insertText(`${before && !/\s$/.test(before) ? " " : ""}@`);
  }
  updatePopup(input);
}

function insertText(text) {
  const input = document.getElementById("input");
  const start = input.selectionStart ?? input.value.length;
  const before = input.value.slice(0, start);
  // A space between the words already there and the inserted ones (dictation, a mention); none for a cut ("")
  const glue = text && before && !/\s$/.test(before) && !/^[\s/@]/.test(text) && !/[@/]$/.test(before) ? " " : "";
  input.value = before + glue + text + input.value.slice(input.selectionEnd ?? start);
  const caret = start + glue.length + text.length;
  input.setSelectionRange(caret, caret);
  input.focus();
  autoGrow(input);
  updateSendButton();
}

function submit() {
  const input = document.getElementById("input");
  const text = input.value.trim();
  if (!text) return;
  if (text.startsWith("/") && runSlash(text)) {
    input.value = "";
    autoGrow(input);
    return;
  }
  if (attachments.some((file) => file.uploading)) return;            // wait until every file is uploaded
  vscode.postMessage({ type: "send", text, attachments: attachments.map((file) => ({ id: file.id, name: file.name })) });
  attachments = [];
  renderAttachments();
  sent.push(text);
  recall = -1;
  input.value = "";
  autoGrow(input);
  closePopup();
  updateSendButton();
}

function onKey(event, input) {
  if (popup && popup.items.length && !event.isComposing) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      popup.index = (popup.index + step + popup.items.length) % popup.items.length;
      showPopup(popup.items);
      return;
    }
    if (event.key === "Enter" || event.key === "Tab") {
      event.preventDefault();
      acceptPopup();
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closePopup();
      return;
    }
  }
  if (event.key === "Tab" && event.shiftKey) {
    event.preventDefault();
    setPermissionMode(nextPermissionMode(permissionModeOf(options)));
    return;
  }
  if (event.key === "Escape" && busy) {
    event.preventDefault();
    vscode.postMessage({ type: "stop" });
    return;
  }
  if (event.key === "ArrowUp" && sent.length && (!input.value || recall >= 0) && input.selectionStart === 0) {
    event.preventDefault();
    recall = recall < 0 ? sent.length - 1 : Math.max(0, recall - 1);
    input.value = sent[recall];
    autoGrow(input);
    return;
  }
  if (event.key === "ArrowDown" && recall >= 0) {
    event.preventDefault();
    recall += 1;
    input.value = recall < sent.length ? sent[recall] : "";
    if (recall >= sent.length) recall = -1;
    autoGrow(input);
    return;
  }
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    submit();
  }
}
