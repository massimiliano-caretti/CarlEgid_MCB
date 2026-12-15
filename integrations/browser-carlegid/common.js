/**
 * Shared helpers of the "Explain with CarlEgid" extension (classic script: it is loaded by the
 * background script, the side panel, the popup and the options page).
 *
 * Privacy: the extension sends to CarlEgid ONLY what the user explicitly chose (the selected
 * text, the title and address of the page, a link, an image) and never interacts with pages. The
 * text of the page in the tab is read only on the user's click (page_content.js), when sendPageText
 * is on; the capture of the visible tab only when sendScreenshot is on too (off by default).
 */

(function () {
  const api = globalThis.browser || globalThis.chrome;

  const MENU_ITEMS = ["explain", "summarize", "translate", "ask", "describe_image", "summarize_page", "summarize_tab",
    "annotate"];
  const OFF_BY_DEFAULT = new Set(["annotate"]);     // "Annotate an element": the user switches it on in the options
  const DEFAULTS = {
    engineUrl: "https://127.0.0.1:8780",   // the engine serves HTTPS (its own local authority: docs/LOCAL_CERTIFICATE.md)
    interfaceUrl: "",                 // empty = engine host + interface port reported by the engine
    token: "",
    language: "auto",                 // auto = the language of the CarlEgid interface
    sendImageData: true,
    sendPageText: true,               // a question about the page sends its text, read on the click
    sendScreenshot: false,            // ... and a capture of the visible part of the tab (vision model)
    menus: Object.fromEntries(MENU_ITEMS.map((item) => [item, !OFF_BY_DEFAULT.has(item)])),
  };
  // Answer languages (names in their own language: they need no translation)
  const LANGUAGES = [
    ["en", "English"], ["it", "Italiano"], ["fr", "Français"], ["es", "Español"], ["de", "Deutsch"],
    ["pt", "Português"], ["ru", "Русский"], ["zh", "中文"], ["ja", "日本語"],
  ];
  const PENDING_KEY = "pendingRequest";
  const PANEL_WINDOW_KEY = "panelWindowId";

  /** Session storage (cleared when the browser closes); local storage on browsers without it. */
  const sessionArea = () => api.storage.session || api.storage.local;

  function message(name, substitutions) {
    return api.i18n.getMessage(name, substitutions) || name;
  }

  /** Translates the static page: data-i18n (text), data-i18n-placeholder, data-i18n-title. */
  function localizePage(root = document) {
    root.querySelectorAll("[data-i18n]").forEach((node) => { node.textContent = message(node.dataset.i18n); });
    root.querySelectorAll("[data-i18n-placeholder]").forEach((node) => { node.placeholder = message(node.dataset.i18nPlaceholder); });
    root.querySelectorAll("[data-i18n-title]").forEach((node) => { node.title = message(node.dataset.i18nTitle); });
    document.documentElement.lang = api.i18n.getUILanguage();
  }

  async function loadSettings() {
    const stored = await api.storage.local.get(Object.keys(DEFAULTS));
    return { ...DEFAULTS, ...stored, menus: { ...DEFAULTS.menus, ...(stored.menus || {}) } };
  }

  function saveSettings(values) {
    return api.storage.local.set(values);
  }

  // the default of before, saved by older versions: the engine of this computer now answers only over HTTPS
  const LEGACY_DEFAULT = "http://127.0.0.1:8780";

  function engineBase(settings) {
    const base = (settings.engineUrl || DEFAULTS.engineUrl).trim().replace(/\/+$/, "");
    return base === LEGACY_DEFAULT ? DEFAULTS.engineUrl : base;
  }

  /** Error text of a failed engine response (the engine sends {"detail": ...}). */
  async function errorText(response) {
    try {
      const body = await response.json();
      if (body && body.detail) return String(body.detail);
    } catch (_) { /* not JSON */ }
    return `${response.status} ${response.statusText}`;
  }

  /** Request to the engine with the pairing token. Throws an Error with a readable message. */
  async function engineFetch(settings, path, options = {}) {
    if (!settings.token) throw new Error(message("errorNotPaired"));
    const headers = { Authorization: `Bearer ${settings.token.trim()}`, ...(options.headers || {}) };
    if (options.body !== undefined && typeof options.body !== "string") {
      headers["Content-Type"] = "application/json";
      options = { ...options, body: JSON.stringify(options.body) };
    }
    let response;
    try {
      response = await fetch(`${engineBase(settings)}${path}`, { ...options, headers });
    } catch (error) {
      if (error.name === "AbortError") throw error;
      // a browser says nothing more than "failed to fetch": over HTTPS the usual cause is CarlEgid's local
      // authority not installed yet, so the message tells how (an extension cannot trust a certificate itself)
      const base = engineBase(settings);
      throw new Error(base.startsWith("https:") ? message("errorUnreachableTls", [base, `${base}/api/tls/authority.crt`])
        : message("errorUnreachable", [base]));
    }
    if (!response.ok) throw new Error(await errorText(response));
    return response;
  }

  /**
   * Reads a Server-Sent Events stream and calls onEvent for each JSON event (the parser is sse_stream.js,
   * globalThis.CarlEgidSse, loaded by the pages that stream: the same file as the web interface's).
   */
  async function readEvents(response, onEvent) {
    await globalThis.CarlEgidSse.readStream(response.body, async (message) => {
      let event;
      try { event = JSON.parse(message.data); } catch (_) { return; }
      await onEvent(event);
    });
  }

  /** Address of the CarlEgid interface (for "Continue in CarlEgid"). */
  async function interfaceBase(settings) {
    if (settings.interfaceUrl) return settings.interfaceUrl.trim().replace(/\/+$/, "");
    const engine = new URL(engineBase(settings));
    let port = 8781;
    let https = engine.protocol === "https:";
    try {
      const info = await (await engineFetch(settings, "/api/browser/ping")).json();
      port = info.interface_port || port;
      https = Boolean(info.interface_https);
    } catch (_) { /* engine not reachable: default port */ }
    return `${https ? "https" : "http"}://${engine.hostname}:${port}`;
  }

  /**
   * Shows the answer view: the side panel (Chrome), the sidebar (Firefox) or a small popup window.
   * Must be called directly in the user gesture handler (no await before it).
   */
  function openAnswerView(tab) {
    try {
      if (api.sidePanel && api.sidePanel.open && tab) {
        // One panel per window: it stays open while the user changes tab
        return api.sidePanel.open({ windowId: tab.windowId }).catch(() => openPanelWindow());
      }
      if (api.sidebarAction && api.sidebarAction.open) {
        return api.sidebarAction.open().catch(() => openPanelWindow());
      }
    } catch (_) { /* fall back to the window */ }
    return openPanelWindow();
  }

  async function openPanelWindow() {
    const stored = await sessionArea().get(PANEL_WINDOW_KEY);
    const existing = stored[PANEL_WINDOW_KEY];
    if (existing !== undefined) {
      try {
        await api.windows.update(existing, { focused: true });
        return;
      } catch (_) { /* window closed */ }
    }
    const created = await api.windows.create({ url: api.runtime.getURL("panel.html?window=1"), type: "popup", width: 440, height: 680 });
    await sessionArea().set({ [PANEL_WINDOW_KEY]: created.id });
  }

  /** Hands a request to the answer view (it picks it up from the session storage). */
  function queueRequest(request) {
    return sessionArea().set({ [PENDING_KEY]: { ...request, id: `${Date.now()}-${Math.random().toString(36).slice(2)}` } });
  }

  /** The queued request, if it is meant for this view (accept(request) decides); it is then removed. */
  async function takePendingRequest(accept = () => true) {
    const stored = await sessionArea().get(PENDING_KEY);
    const request = stored[PENDING_KEY];
    if (!request || !accept(request)) return null;
    await sessionArea().remove(PENDING_KEY);
    return request;
  }

  globalThis.CarlEgid = {
    api, MENU_ITEMS, DEFAULTS, LANGUAGES, PENDING_KEY,
    message, localizePage, loadSettings, saveSettings, engineBase, engineFetch, readEvents, interfaceBase,
    openAnswerView, queueRequest, takePendingRequest, sessionArea,
  };
})();
