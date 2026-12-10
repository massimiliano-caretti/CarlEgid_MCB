// The WEB and Agents-W buttons of the box (the owner, 2026-12-09), as the browser's (interface/js/components/
// web_activity.js): the extension reads and switches them (src/web_switches.js, {type: "webSwitches"}); the answer is
// "webState". WEB: green while CarlEgid uses the Internet, red when blocked for this user, a click blocks / unblocks.
// Agents-W: grey while allowed, green while in use, red when off, a click switches it; its number counts the web agents
// in use now and is not shown while none works (the owner, 2026-12-10). Its caret ▾ (the owner, 2026-12-10, as the
// browser's) opens the list of every web agent (name and role, how it is reached, last use, state, what it does now),
// asked with {list: true} while open. A pill like Agents-L (span.agents): the switch, the caret, the list. Hidden until
// the engine answers.
// Part of the chat script (lib/webview_scripts.js CHAT_SCRIPTS): it uses el, t, vscode of chat_base.js.

const WEB_POLL_MS = 2000;
let webPoller = null;
let webBusy = false;               // a switch asked from a button is under way
let webView = { web: { shown: false }, mcp: { shown: false } };
let webButtons = [];               // [WEB, Agents-W's switch] of the box
let webGroup = null;               // Agents-W's pill: its switch, its caret and its list
let webListOpen = false;           // Agents-W's list is open: its rows are asked with the state

/** The two buttons, in the box's row before Agents-L (built once; their state painted by setWebState). */
function webSwitchesNodes() {
  const web = el("button", "web-switch");
  web.id = "webSwitch";
  web.type = "button";
  web.hidden = true;
  web.append(el("span", "web-dot"), el("span", "web-switch-text", "WEB"));
  web.addEventListener("click", () => askWeb("block", !webView.web.blocked));
  const mcp = el("button", "agents-switch mcp-switch");
  mcp.id = "mcpSwitch";
  mcp.type = "button";
  const count = el("span", "web-count");
  count.hidden = true;
  mcp.append(el("span", "agents-dot"), el("span", "agents-switch-text", t("Agents-W")), count);
  mcp.addEventListener("click", () => askWeb("mcp", !webView.mcp.enabled));
  const caret = el("button", "agents-toggle web-caret");
  caret.type = "button";
  caret.append(el("span", "agents-caret", "▾"));
  caret.addEventListener("click", (event) => {
    if (event && event.stopPropagation) event.stopPropagation();
    setWebList(!webListOpen);
  });
  const list = el("ul", "agents-list web-agents-list");
  list.hidden = true;
  list.addEventListener("click", (event) => { if (event && event.stopPropagation) event.stopPropagation(); });
  webGroup = el("span", "agents web-agents idle");
  webGroup.id = "webAgents";
  webGroup.hidden = true;
  webGroup.append(mcp, caret, list);
  if (!webPoller) {
    const ask = () => {
      if (!document.hidden && !webBusy) vscode.postMessage(webListOpen ? { type: "webSwitches", list: true } : { type: "webSwitches" });
    };
    webPoller = setInterval(ask, WEB_POLL_MS);
    ask();
    if (typeof document.addEventListener === "function") {
      document.addEventListener("click", () => setWebList(false));
      document.addEventListener("keydown", (event) => { if (event.key === "Escape") setWebList(false); });
    }
  }
  webButtons = [web, mcp];
  paintWebCaret();
  if (webView.web.shown || webView.mcp.shown) setWebState({ ...webView, repaint: true });   // a box built again
  return [web, webGroup];
}

/** Agents-W's list opened / closed: opened, its rows are asked at once (then with every state poll). */
function setWebList(open) {
  if (Boolean(open) === webListOpen) return;
  webListOpen = Boolean(open);
  paintWebCaret();
  renderWebList();
  if (webListOpen && !webBusy) vscode.postMessage({ type: "webSwitches", list: true });
}

function paintWebCaret() {
  const caret = webGroup && webGroup.querySelector(".web-caret");
  if (!caret) return;
  caret.setAttribute("aria-expanded", String(webListOpen));
  caret.title = webListOpen ? t("Hide the web agents") : t("Show the web agents");
  caret.setAttribute("aria-label", caret.title);
}

/** The rows of every web agent (the last answer that carried them). */
function renderWebList() {
  const list = webGroup && webGroup.querySelector(".web-agents-list");
  if (!list) return;
  list.hidden = !webListOpen;
  if (!webListOpen) return;
  const rows = R.webAgentRows(webView.mcp.agents, webView.mcp.now, t);
  list.replaceChildren(el("li", "agents-head", t("Web agents: the MCP servers of the Internet")));
  for (const row of rows) {
    const item = el("li", "agents-item web-agents-item");
    item.setAttribute("data-state", row.stateKey);
    const reach = el("span", "agents-task", row.reach);
    reach.title = row.reach;
    item.append(el("span", "agents-name", row.name), reach, el("span", "agents-elapsed", row.used),
      el("span", "agents-state", row.state));
    if (row.doing) item.append(el("span", "web-agents-doing", row.doing));
    list.append(item);
  }
}

function askWeb(action, value) {
  if (webBusy) return;
  webBusy = true;
  vscode.postMessage({ type: "webSwitches", action, value });
}

function webTitle(state) {
  const tail = t("(click to block the Internet for you)");
  if (state.blocked) {
    return t("Internet blocked for you: CarlEgid does not go online for your chats and tools (click to unblock)");
  }
  if (state.on) {
    const what = (state.what || []).join(", ");
    const using = what ? t("CarlEgid is using the Internet: {what}", { what }) : t("CarlEgid is using the Internet");
    return `${using} ${tail}`;
  }
  return `${t("CarlEgid is not using the Internet")} ${tail}`;
}

function mcpTitle(state) {
  if (!state.enabled) return t("Agents-W off: no MCP server of the Internet (click to turn on)");
  const what = (state.what || []).join(", ") || "MCP";
  if (state.lit) return t("CarlEgid is using MCP servers of the Internet: {what}", { what });
  return t("Agents-W on: CarlEgid may use MCP servers of the Internet (click to turn off)");
}

/** The engine's answer: {web: {shown, on, blocked, what}, mcp: {shown, enabled, lit, what}}. */
function setWebState(data) {
  if (!data.repaint) webBusy = false;
  const before = webView.mcp;
  webView = { web: data.web || { shown: false }, mcp: data.mcp || { shown: false } };
  if (!Array.isArray(webView.mcp.agents) && before && Array.isArray(before.agents)) {
    webView.mcp = { ...webView.mcp, agents: before.agents, now: before.now };    // a poll without the list keeps the rows
  }
  const [web, mcp] = webButtons;
  if (web) {
    web.hidden = !webView.web.shown;
    web.classList.toggle("on", Boolean(webView.web.on));
    web.classList.toggle("blocked", Boolean(webView.web.blocked));
    web.title = webTitle(webView.web);
    web.setAttribute("aria-label", `WEB: ${web.title}`);
  }
  if (mcp) {
    if (webGroup) {
      webGroup.hidden = !webView.mcp.shown;
      const off = webView.mcp.shown && !webView.mcp.enabled;
      webGroup.className = `agents web-agents ${off ? "blocked" : webView.mcp.lit ? "lit" : "idle"}`;
      if (!webView.mcp.shown) setWebList(false);
    }
    mcp.classList.toggle("on", Boolean(webView.mcp.lit));
    const busy = webView.mcp.lit ? Number(webView.mcp.inUse) || 0 : 0;   // no number while no web agent works
    const count = mcp.querySelector(".web-count");
    if (count) {
      count.textContent = busy > 0 ? String(busy) : "";
      count.hidden = busy === 0;
    }
    mcp.classList.toggle("blocked", webView.mcp.shown && !webView.mcp.enabled);
    mcp.setAttribute("aria-pressed", String(Boolean(webView.mcp.enabled)));
    mcp.title = mcpTitle(webView.mcp);
    mcp.setAttribute("aria-label", `${t("Agents-W")}: ${mcp.title}`);
    renderWebList();
  }
}
