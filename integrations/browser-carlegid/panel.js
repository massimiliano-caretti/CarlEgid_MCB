/**
 * Answer view (side panel, Firefox sidebar or small popup window).
 *
 * Takes the request queued by the context menu or the toolbar popup, sends it to the engine
 * (POST /api/browser/ask) and shows the answer while it is streamed, rendered as Markdown.
 * Follow-up questions continue the same CarlEgid chat; "Continue in CarlEgid" opens it in the
 * full interface. Permission requests (sensitive actions after external content) can be
 * allowed once or denied here.
 */

const G = globalThis.CarlEgid;
const { api, message } = G;

const ACTION_LABELS = {
  explain: "labelExplain", summarize: "labelSummarize", translate: "labelTranslate", ask: "labelAsk",
  describe_image: "labelDescribeImage", summarize_page: "labelSummarizePage", page_question: "labelPageQuestion",
  followup: "labelFollowup", annotate: "labelAnnotate",
};
const SNIPPET_CHARS = 400;
const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

const $ = (id) => document.getElementById(id);
let settings = null;
let conversationId = null;
let controller = null;
let lastAnswer = "";
let pendingAsk = null;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function setStatus(text) {
  $("status").textContent = text || "";
}

function setBusy(busy) {
  $("stop").classList.toggle("hidden", !busy);
  $("followup").disabled = busy || !conversationId;
  $("followup-send").disabled = busy || !conversationId;
  $("continue").disabled = !conversationId;
  $("copy").disabled = busy || !lastAnswer;
  if (!busy) setStatus("");
}

function scrollToEnd() {
  const main = $("main");
  main.scrollTop = main.scrollHeight;
}

// ---------------------------------------------------------------------------
// Requests
// ---------------------------------------------------------------------------

function requestCard(request) {
  const card = node("div", "request");
  card.append(node("div", "request-label", message(ACTION_LABELS[request.action] || "labelAsk")));
  const shown = request.question || request.text || request.link_url || request.image_url || "";
  if (request.question && request.text) {
    card.append(node("div", "request-snippet", request.question));
    card.append(node("div", "request-snippet muted", `“${request.text.slice(0, SNIPPET_CHARS)}${request.text.length > SNIPPET_CHARS ? "…" : ""}”`));
  } else if (shown) {
    card.append(node("div", "request-snippet", shown.slice(0, SNIPPET_CHARS) + (shown.length > SNIPPET_CHARS ? "…" : "")));
  }
  if (request.page_title || request.page_url) card.append(node("div", "request-page", request.page_title || request.page_url));
  if (request.page_text) {
    card.append(node("div", "request-page muted",
      message(request.page_text_kind === "selection" ? "panelSelectionSent" : "panelPageTextSent")));
  }
  return card;
}

/** The image itself when the browser lets the extension read it (otherwise only its address is sent). */
async function imageData(url) {
  if (!url || !settings.sendImageData) return null;
  if (url.startsWith("data:image/")) return url.length <= MAX_IMAGE_BYTES * 1.4 ? url : null;
  try {
    const response = await fetch(url);
    if (!response.ok) return null;
    const blob = await response.blob();
    if (!blob.type.startsWith("image/") || blob.size > MAX_IMAGE_BYTES) return null;
    return await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => resolve(null);
      reader.readAsDataURL(blob);
    });
  } catch (_) {
    return null;                      // cross-origin image without permission: the engine gets the address
  }
}

function handleRequest(request) {
  if (!request) return;
  if (request.action === "ask" && !request.question) {
    showAskForm(request);
    return;
  }
  send(request);
}

function showAskForm(request) {
  pendingAsk = request;
  $("empty").classList.add("hidden");
  const context = $("ask-context");
  context.replaceChildren(requestCard(request));
  $("ask-form").classList.remove("hidden");
  $("ask-input").value = "";
  $("ask-input").focus();
}

// True from the first instruction of send() to its end: two clicks while the settings (or an image) load
// must not start two streams (controller is set only after those awaits)
let sending = false;

async function send(request) {
  if (sending || controller) {
    setStatus(message("panelBusy"));
    return;
  }
  sending = true;
  try {
    await sendNow(request);
  } finally {
    sending = false;
  }
}

async function sendNow(request) {
  settings = await G.loadSettings();
  $("empty").classList.add("hidden");
  if (request.action !== "followup") conversationId = null;     // every new request is a new chat

  const exchange = node("div", "exchange");
  exchange.append(requestCard(request));
  const answer = node("div", "answer cursor");
  exchange.append(answer);
  $("thread").append(exchange);
  scrollToEnd();

  const body = globalThis.CarlEgidPage.buildAskBody(request, settings, api.i18n.getUILanguage(), conversationId);
  if (request.action === "describe_image") body.image_data = await imageData(request.image_url);

  controller = new AbortController();
  lastAnswer = "";
  let text = "";
  let segmentStart = 0;                 // where the message being streamed starts (message_withdrawn drops it)
  let renderScheduled = false;
  const render = () => {
    renderScheduled = false;
    answer.innerHTML = globalThis.renderMarkdown(text);      // escaped by the renderer
    scrollToEnd();
  };
  const note = (content, className = "event") => {
    const line = node("div", className, content);
    exchange.insertBefore(line, answer);
    scrollToEnd();
    return line;
  };
  setBusy(true);
  setStatus(message("panelThinking"));
  try {
    const response = await G.engineFetch(settings, "/api/browser/ask", { method: "POST", body, signal: controller.signal });
    await G.readEvents(response, async (event) => {
      switch (event.type) {
        case "conversation":
          if (event.conversation && event.conversation.id) conversationId = event.conversation.id;
          $("continue").disabled = !conversationId;
          break;
        case "message_start":
          segmentStart = text.length;
          if (text) text += "\n\n";
          break;
        case "message_withdrawn":
          // The engine dropped the answer being written (a copy, a false claim about itself): it is written again
          text = text.slice(0, segmentStart);
          if (!renderScheduled) { renderScheduled = true; requestAnimationFrame(render); }
          break;
        case "token":
          text += event.text || "";
          if (!renderScheduled) { renderScheduled = true; requestAnimationFrame(render); }
          break;
        case "status":
          setStatus(event.text);
          break;
        case "tool_call":
          setStatus(message("panelUsingTool", [event.name]));
          break;
        case "permission_request":
          exchange.insertBefore(permissionCard(event), answer);
          scrollToEnd();
          break;
        case "permission_resolved": {
          const card = exchange.querySelector(`[data-request-id="${CSS.escape(event.request_id || "")}"]`);
          if (card) card.remove();
          break;
        }
        case "error":
          note(`${message("panelErrorPrefix")} ${event.text || ""}`, "event error");
          break;
        default:
          break;
      }
    });
  } catch (error) {
    if (error.name !== "AbortError") note(`${message("panelErrorPrefix")} ${error.message}`, "event error");
  } finally {
    controller = null;
    render();
    answer.classList.remove("cursor");
    if (!text.trim()) answer.remove();
    lastAnswer = text;
    exchange.querySelectorAll(".permission").forEach((card) => card.remove());
    setBusy(false);
  }
}

function permissionCard(event) {
  const card = node("div", "card permission");
  card.dataset.requestId = event.request_id;
  card.append(node("strong", "", message("panelPermission")));
  card.append(node("div", "summary", event.summary || event.tool || ""));
  if (event.warning) card.append(node("div", "summary", event.warning));
  const row = node("div", "row");
  const decide = async (decision) => {
    row.querySelectorAll("button").forEach((button) => { button.disabled = true; });
    try {
      await G.engineFetch(settings, `/api/browser/permissions/${encodeURIComponent(event.request_id)}`,
        { method: "POST", body: { decision } });
      card.remove();
    } catch (error) {
      card.append(node("div", "error", error.message));
    }
  };
  const allow = node("button", "primary", message("panelAllow"));
  allow.type = "button";
  allow.addEventListener("click", () => decide("allow_once"));
  const deny = node("button", "", message("panelDeny"));
  deny.type = "button";
  deny.addEventListener("click", () => decide("deny"));
  row.append(allow, deny);
  card.append(row);
  return card;
}

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

async function stop() {
  const id = conversationId;
  if (controller) controller.abort();
  if (id) {
    try { await G.engineFetch(settings, `/api/browser/stop/${encodeURIComponent(id)}`, { method: "POST" }); } catch (_) { /* already finished */ }
  }
}

async function copyAnswer() {
  try {
    await navigator.clipboard.writeText(lastAnswer);
  } catch (_) {
    const area = node("textarea");
    area.value = lastAnswer;
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  const button = $("copy");
  button.textContent = message("panelCopied");
  setTimeout(() => { button.textContent = message("panelCopy"); }, 1500);
}

async function continueInCarlEgid() {
  if (!conversationId) return;
  const base = await G.interfaceBase(settings);
  api.tabs.create({ url: `${base}/#/c/${encodeURIComponent(conversationId)}` });
}

function submitOnEnter(textarea, form) {
  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
}

// ---------------------------------------------------------------------------
// Start
// ---------------------------------------------------------------------------

async function start() {
  G.localizePage();
  settings = await G.loadSettings();
  if (!settings.token) {
    $("empty").textContent = message("panelNotPaired");
  }
  $("options").addEventListener("click", () => api.runtime.openOptionsPage());
  $("stop").addEventListener("click", stop);
  $("copy").addEventListener("click", copyAnswer);
  $("continue").addEventListener("click", continueInCarlEgid);
  $("ask-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const question = $("ask-input").value.trim();
    if (!question || !pendingAsk) return;
    const request = { ...pendingAsk, question };
    pendingAsk = null;
    $("ask-form").classList.add("hidden");
    send(request);
  });
  $("ask-cancel").addEventListener("click", () => {
    pendingAsk = null;
    $("ask-form").classList.add("hidden");
    if (!$("thread").children.length) $("empty").classList.remove("hidden");
  });
  $("followup-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const question = $("followup").value.trim();
    if (!question || !conversationId) return;
    $("followup").value = "";
    send({ action: "followup", question });
  });
  submitOnEnter($("ask-input"), $("ask-form"));
  submitOnEnter($("followup"), $("followup-form"));

  // Requests queued while the view was opening, and the ones that arrive while it is open.
  // A side panel/sidebar takes only the requests of its own window; the popup window takes them all.
  const windowMode = new URLSearchParams(location.search).has("window");
  let ownWindowId = null;
  try { ownWindowId = (await api.windows.getCurrent()).id; } catch (_) { /* not available */ }
  const accept = (request) => windowMode || request.window_id == null || ownWindowId == null || request.window_id === ownWindowId;
  api.storage.onChanged.addListener((changes) => {
    if (changes[G.PENDING_KEY] && changes[G.PENDING_KEY].newValue) G.takePendingRequest(accept).then(handleRequest);
  });
  handleRequest(await G.takePendingRequest(accept));

  if (windowMode) {
    window.addEventListener("beforeunload", () => { G.sessionArea().remove("panelWindowId"); });
  }
}

start();
