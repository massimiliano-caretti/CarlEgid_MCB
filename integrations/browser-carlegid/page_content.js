/**
 * The content of the page in the tab, read ONLY on the user's click (the toolbar popup's question,
 * the "Summarize the page" menu item) and never in the background: the "activeTab" permission lets
 * the extension run one function in the tab the user acted on, until it navigates elsewhere.
 *
 *   readablePageText()  injected with scripting.executeScript: the selection when there is one,
 *                       otherwise the readable text of the page (the main article when the page marks
 *                       it; menus, scripts and hidden parts left out), capped at MAX_PAGE_CHARS
 *   readPageContent()   runs it in the tab and, when asked, captures the visible part of the tab
 *                       (tabs.captureVisibleTab) for the vision model; a page the browser protects
 *                       (settings, the web store, PDF viewer) gives nothing: the question goes as before
 *   buildAskBody()      the JSON body of POST /api/browser/ask for a queued request
 *
 * Classic script shared by the background script, the popup and the panel; exported for the node tests.
 */

(function () {
  const MAX_PAGE_CHARS = 200000;

  /**
   * Runs INSIDE the page (serialized by executeScript): it must not use anything from this file.
   * Returns {kind: "selection" | "page", text, truncated}.
   */
  function readablePageText(maxChars) {
    const limit = maxChars || 200000;
    const tidy = (value) => String(value || "")
      .replace(/\r/g, "")
      .split("\n").map((line) => line.replace(/[ \t ]+/g, " ").trim()).join("\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
    const selection = tidy(typeof window.getSelection === "function" ? String(window.getSelection() || "") : "");
    let kind = "selection";
    let text = selection;
    if (!text) {
      kind = "page";
      const root = document.querySelector("article, main, [role=main]") || document.body;
      text = tidy(root ? (root.innerText || root.textContent || "") : "");
      // A marked main part with almost no text (e.g. an empty <main>): the whole page instead
      if (root !== document.body && document.body && text.length < 200) {
        text = tidy(document.body.innerText || document.body.textContent || "");
      }
    }
    const truncated = text.length > limit;
    return { kind, text: truncated ? text.slice(0, limit) : text, truncated };
  }

  /**
   * The page content of a tab for a request: {page_text, page_text_kind, page_image_data?}, or {} when the
   * browser does not allow reading it. options.screenshot: also a capture of the visible part of the tab.
   */
  async function readPageContent(api, tab, options = {}) {
    const content = {};
    if (!tab || tab.id === undefined || !api.scripting) return content;
    try {
      const [result] = await api.scripting.executeScript({
        target: { tabId: tab.id }, func: readablePageText, args: [MAX_PAGE_CHARS],
      });
      const value = result && result.result;
      if (value && value.text) {
        content.page_text = value.text;
        content.page_text_kind = value.kind === "selection" ? "selection" : "page";
      }
    } catch (_) {
      return content;                     // protected page: only the title and the address are sent
    }
    if (options.screenshot && content.page_text && api.tabs.captureVisibleTab) {
      try {
        content.page_image_data = await api.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 80 });
      } catch (_) { /* not allowed on this page: the text alone */ }
    }
    return content;
  }

  /** The body of POST /api/browser/ask for a queued request (the page fields only when they were read). */
  function buildAskBody(request, settings, uiLanguage, conversationId) {
    const body = {
      action: request.action, text: request.text || "", question: request.question || "",
      page_title: request.page_title || "", page_url: request.page_url || "",
      link_url: request.link_url || "", image_url: request.image_url || "",
      language: settings.language && settings.language !== "auto" ? settings.language : null,
      fallback_language: uiLanguage,
      conversation_id: request.action === "followup" ? conversationId : null,
    };
    if (request.page_text) {
      body.page_text = String(request.page_text).slice(0, MAX_PAGE_CHARS);
      body.page_text_kind = request.page_text_kind === "selection" ? "selection" : "page";
      if (request.page_image_data) body.page_image_data = request.page_image_data;
    }
    if (request.action === "annotate" && request.element) body.element = request.element;   // annotate_page.js
    return body;
  }

  const exported = { MAX_PAGE_CHARS, readablePageText, readPageContent, buildAskBody };
  globalThis.CarlEgidPage = exported;
  if (typeof module !== "undefined" && module.exports) module.exports = exported;
})();
