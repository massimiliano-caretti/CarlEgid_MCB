/**
 * Background script of "Explain with CarlEgid": the context menu items.
 *
 * A click on a menu item builds the request from what the browser passes for that click
 * (selected text, image or link address, title and address of the page) and opens the
 * answer view, which sends it to CarlEgid. Nothing is done on the page. The text of the page
 * is read only for a click that asks about the page itself ("Summarize the page" here, the
 * question of the toolbar popup through the "carlegid-ask-page" message), only when the user
 * keeps "Send the text of the page" on, and only in that tab (activeTab + scripting:
 * page_content.js).
 *
 * The one exception, opt-in: while the user keeps "Let CarlEgid use this browser" on (toolbar popup, off by default,
 * per browser session), CarlEgid acts in the tabs it opened and the ones the user shared (agent_control.js).
 *
 * Chrome loads this file as a service worker (the other scripts via importScripts); Firefox loads them as background
 * scripts.
 */

if (typeof importScripts === "function" && !globalThis.CarlEgid) {
  importScripts("common.js", "page_content.js", "agent_page.js", "agent_control.js");
}

const { api, message, loadSettings, openAnswerView, queueRequest } = globalThis.CarlEgid;
const { readPageContent } = globalThis.CarlEgidPage;
// "Let CarlEgid use this browser" (agent_control.js): off until the user switches it on in the popup
const agent = globalThis.CarlEgidAgent.createAgent(api, globalThis.CarlEgid);
const agentReady = agent.load().catch((error) => console.warn("CarlEgid: browser control state not read", error));

// Menu item -> where it appears and the title of the item
const MENU_DEFINITIONS = {
  explain: { contexts: ["selection"], title: "menuExplain" },
  summarize: { contexts: ["selection"], title: "menuSummarize" },
  translate: { contexts: ["selection"], title: "menuTranslate" },
  ask: { contexts: ["selection"], title: "menuAsk" },
  describe_image: { contexts: ["image"], title: "menuDescribeImage" },
  summarize_page: { contexts: ["link"], title: "menuSummarizeLink" },
  summarize_tab: { contexts: ["page"], title: "menuSummarizeTab" },
  annotate: { contexts: ["all"], title: "menuAnnotate" },      // opt-in (options page), off by default
};
// Menu items that ask about the page in the tab: its text is read for them
const PAGE_ITEMS = new Set(["summarize_tab"]);

let rebuilding = Promise.resolve();

function rebuildMenus() {
  rebuilding = rebuilding.then(async () => {
    const settings = await loadSettings();
    await api.contextMenus.removeAll();
    for (const [id, definition] of Object.entries(MENU_DEFINITIONS)) {
      if (settings.menus[id] === false) continue;
      api.contextMenus.create({ id, title: message(definition.title), contexts: definition.contexts });
    }
  }).catch((error) => console.warn("CarlEgid: menus not created", error));
  return rebuilding;
}

/** The request for one click: only what the user pointed at. */
function requestFor(info, tab) {
  const request = {
    action: PAGE_ITEMS.has(info.menuItemId) ? "summarize_page" : info.menuItemId,
    page_title: (tab && tab.title) || "",
    page_url: info.pageUrl || (tab && tab.url) || "",
    window_id: tab ? tab.windowId : null,         // the side panel of this window answers
  };
  if (info.menuItemId === "describe_image") request.image_url = info.srcUrl || "";
  else if (info.menuItemId === "summarize_page") request.link_url = info.linkUrl || "";
  else if (!PAGE_ITEMS.has(info.menuItemId)) request.text = info.selectionText || "";
  return request;
}

/** Queues a request about the page in the tab, with the page text when the user keeps it on. */
async function queueWithPage(request, tab) {
  const settings = await loadSettings();
  const content = settings.sendPageText ? await readPageContent(api, tab, { screenshot: settings.sendScreenshot }) : {};
  return queueRequest({ ...request, ...content });
}

api.contextMenus.onClicked.addListener((info, tab) => {
  if (!MENU_DEFINITIONS[info.menuItemId]) return;
  // The view is opened first, inside the user gesture (the side panel requires it)
  openAnswerView(tab);
  if (info.menuItemId === "annotate") {
    annotate(tab).catch((error) => console.warn("CarlEgid: annotation not taken", error));
    return;
  }
  const request = requestFor(info, tab);
  // Reading the page failed (settings not readable...): the request still goes, without the page text, as for the
  // popup's question; the answer view is already open and waits for it
  const queued = PAGE_ITEMS.has(info.menuItemId) ? queueWithPage(request, tab).catch(() => queueRequest(request)) : queueRequest(request);
  queued.catch((error) => console.warn("CarlEgid: request not queued", error));
});

/**
 * "Annotate an element": the user picks one element of this tab (annotate_page.js, injected only now, activeTab) and
 * writes a comment; the comment and a bounded locator + context of the element go to CarlEgid, which fences them as
 * page content. Nothing is sent when the user cancels (Escape, empty comment).
 */
async function annotate(tab) {
  if (!tab || typeof tab.id !== "number") return;
  const target = { tabId: tab.id };
  await api.scripting.executeScript({ target, files: ["annotate_page.js"] });
  const [result] = await api.scripting.executeScript({
    target, func: (text) => globalThis.CarlEgidAnnotate.pick(text), args: [message("annotatePrompt")],
  });
  const picked = result && result.result;
  if (!picked || !picked.comment) return;
  await queueRequest({ action: "annotate", question: picked.comment, element: picked.element,
    page_title: tab.title || "", page_url: tab.url || "", window_id: tab.windowId });
}

// The toolbar popup's question: the popup opened the answer view in its click and closes right after,
// so the page is read and the request queued here
api.runtime.onMessage.addListener((note, sender, sendResponse) => {
  if (!note || (sender && sender.tab)) return false;    // only the extension's own pages, never a web page
  if (note.type === "carlegid-agent") return answerAgent(note, sendResponse);
  if (note.type !== "carlegid-ask-page" || !note.request) return false;
  queueWithPage(note.request, note.tab)
    .catch(() => queueRequest(note.request))            // reading failed: the question goes as before
    .then(() => sendResponse({ ok: true }), (error) => sendResponse({ ok: false, error: String(error) }));
  return true;                                          // the answer is sent asynchronously
});

// The popup's switch, "Share this tab" and "Stop" (answered asynchronously)
function answerAgent(note, sendResponse) {
  const run = {
    status: () => agent.status(),
    on: () => agent.setEnabled(true),
    off: () => agent.setEnabled(false),
    share: () => agent.share(note.tab, true),
    unshare: () => agent.share(note.tab, false),
  }[note.op];
  if (!run) return false;
  agentReady.then(run).then((value) => sendResponse({ ok: true, status: value }),
    (error) => sendResponse({ ok: false, error: String(error) }));
  return true;
}
if (api.alarms) {
  api.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === globalThis.CarlEgidAgent.ALARM) agentReady.then(() => agent.loop());
  });
}

api.runtime.onInstalled.addListener((details) => {
  rebuildMenus();
  if (details.reason === "install") api.runtime.openOptionsPage();     // first run: pair with CarlEgid
});
if (api.runtime.onStartup) api.runtime.onStartup.addListener(rebuildMenus);
api.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.menus) rebuildMenus();
});
// Toolbar click when the browser opens the side panel instead of the popup (not used by default)
if (api.sidePanel && api.sidePanel.setPanelBehavior) {
  api.sidePanel.setPanelBehavior({ openPanelOnActionClick: false }).catch(() => {});
}
