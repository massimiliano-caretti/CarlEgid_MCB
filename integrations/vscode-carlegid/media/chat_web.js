// The WEB and Agents-W buttons of the box (the owner, 2026-12-09), as the browser's (interface/js/components/
// web_activity.js): the extension reads and switches them (src/web_switches.js, {type: "webSwitches"}); the answer is
// "webState". WEB: green while CarlEgid uses the Internet, red when blocked for this user, a click blocks / unblocks.
// Agents-W: grey while allowed, green while in use, red when off, a click switches it; its number counts the web agents
// in use now and is not shown while none works (the owner, 2026-12-10). Hidden until the engine answers.
// Part of the chat script (lib/webview_scripts.js CHAT_SCRIPTS): it uses el, t, vscode of chat_base.js.

const WEB_POLL_MS = 2000;
let webPoller = null;
let webBusy = false;               // a switch asked from a button is under way
let webView = { web: { shown: false }, mcp: { shown: false } };
let webButtons = [];               // [WEB, Agents-W] of the box

/** The two buttons, in the box's row before Agents-L (built once; their state painted by setWebState). */
function webSwitchesNodes() {
  const web = el("button", "web-switch");
  web.id = "webSwitch";
  web.type = "button";
  web.hidden = true;
  web.append(el("span", "web-dot"), el("span", "web-switch-text", "WEB"));
  web.addEventListener("click", () => askWeb("block", !webView.web.blocked));
  const mcp = el("button", "web-switch mcp-switch");
  mcp.id = "mcpSwitch";
  mcp.type = "button";
  mcp.hidden = true;
  const count = el("span", "web-count");
  count.hidden = true;
  mcp.append(el("span", "web-dot"), el("span", "web-switch-text", t("Agents-W")), count);
  mcp.addEventListener("click", () => askWeb("mcp", !webView.mcp.enabled));
  if (!webPoller) {
    const ask = () => { if (!document.hidden && !webBusy) vscode.postMessage({ type: "webSwitches" }); };
    webPoller = setInterval(ask, WEB_POLL_MS);
    ask();
  }
  webButtons = [web, mcp];
  if (webView.web.shown || webView.mcp.shown) setWebState({ ...webView, repaint: true });   // a box built again
  return webButtons;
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
  webView = { web: data.web || { shown: false }, mcp: data.mcp || { shown: false } };
  const [web, mcp] = webButtons;
  if (web) {
    web.hidden = !webView.web.shown;
    web.classList.toggle("on", Boolean(webView.web.on));
    web.classList.toggle("blocked", Boolean(webView.web.blocked));
    web.title = webTitle(webView.web);
    web.setAttribute("aria-label", `WEB: ${web.title}`);
  }
  if (mcp) {
    mcp.hidden = !webView.mcp.shown;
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
  }
}
