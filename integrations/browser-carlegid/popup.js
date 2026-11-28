/**
 * Toolbar popup: a question about the current page. The title and the address of the page go with
 * the question and, when "Send the text of the page" is checked, the text of the page (the selection
 * when there is one), read in this tab on this click only by the background script (page_content.js).
 */

const G = globalThis.CarlEgid;
const { api } = G;

async function start() {
  G.localizePage();
  const settings = await G.loadSettings();
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  const page = document.getElementById("page");
  page.textContent = (tab && (tab.title || tab.url)) || "";
  if (!settings.token) document.getElementById("not-paired").classList.remove("hidden");
  document.getElementById("options").addEventListener("click", () => { api.runtime.openOptionsPage(); window.close(); });

  const includePage = document.getElementById("include-page");
  includePage.checked = settings.sendPageText !== false;
  includePage.addEventListener("change", () => { G.saveSettings({ sendPageText: includePage.checked }); });

  const question = document.getElementById("question");
  question.focus();
  question.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      document.getElementById("form").requestSubmit();
    }
  });
  document.getElementById("form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = question.value.trim();
    if (!text) return;
    // The answer view is opened first, inside the click (the side panel requires a user gesture)
    const opening = G.openAnswerView(tab);
    const request = {
      action: "page_question", question: text,
      page_title: (tab && tab.title) || "", page_url: (tab && tab.url) || "",
      window_id: tab ? tab.windowId : null,
    };
    // With the page text: the background script reads the page and queues the request (this popup closes now)
    const queued = includePage.checked && tab
      ? api.runtime.sendMessage({ type: "carlegid-ask-page", request, tab: { id: tab.id, windowId: tab.windowId } })
      : G.queueRequest(request);
    Promise.allSettled([opening, queued]).then(() => window.close());
  });
}

// ---------------------------------------------------------------------------------------------------------------- //
// "Let CarlEgid use this browser"
// ---------------------------------------------------------------------------------------------------------------- //

function agentRequest(op, tabId) {
  return api.runtime.sendMessage({ type: "carlegid-agent", op, tab: tabId });
}

function showAgent(status, tab, note) {
  const on = Boolean(status && status.enabled);
  const shared = on && tab && status.sharedTabs.includes(tab.id);
  const opened = on && tab && status.agentTabs.includes(tab.id);
  document.getElementById("agent").classList.toggle("on", on);
  document.getElementById("agent-toggle").checked = on;
  document.getElementById("agent-stop").classList.toggle("hidden", !on);
  const shareButton = document.getElementById("agent-share");
  shareButton.classList.toggle("hidden", !on || !tab || opened);
  shareButton.textContent = G.message(shared ? "agentUnshareTab" : "agentShareTab");
  shareButton.dataset.shared = shared ? "1" : "";
  const available = !status || status.available !== false;
  document.getElementById("agent-status").textContent = note
    || G.message(!available ? "agentUnavailable" : on ? "agentOnStatus" : "agentOffStatus");
}

async function startAgent(tab) {
  const toggle = document.getElementById("agent-toggle");
  const answer = await agentRequest("status").catch(() => null);
  showAgent(answer && answer.status, tab);
  toggle.addEventListener("change", () => {
    if (!toggle.checked) {
      agentRequest("off").then((reply) => showAgent(reply && reply.status, tab));
      return;
    }
    // the browser's own permission prompt must open inside this click: no await before it
    api.permissions.request(globalThis.CarlEgidAgent.PAGE_ORIGINS).then((granted) => {
      if (!granted) {
        toggle.checked = false;
        showAgent(null, tab, G.message("agentPermissionDenied"));
        return null;
      }
      return agentRequest("on").then((reply) => showAgent(reply && reply.status, tab));
    }).catch(() => { toggle.checked = false; showAgent(null, tab, G.message("agentPermissionDenied")); });
  });
  document.getElementById("agent-stop").addEventListener("click", () => {
    agentRequest("off").then((reply) => showAgent(reply && reply.status, tab));
  });
  document.getElementById("agent-share").addEventListener("click", (event) => {
    const op = event.target.dataset.shared ? "unshare" : "share";
    agentRequest(op, tab.id).then((reply) => showAgent(reply && reply.status, tab));
  });
}

start().then(async () => {
  const [tab] = await api.tabs.query({ active: true, currentWindow: true });
  await startAgent(tab);
});
