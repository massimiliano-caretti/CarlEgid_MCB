/**
 * "Let CarlEgid use this browser": the opt-in control of the user's real browser by CarlEgid (the browser tool, target
 * user_browser). Loaded by the background script.
 *
 *   - OFF by default and per browser session (session storage: closing the browser switches it off). The user switches
 *     it on in the toolbar popup, which first asks the browser for access to the pages (an optional permission, removed
 *     again when it is switched off). While it is on the toolbar icon shows a red "ON" badge; one click on "Stop" in
 *     the popup switches it off and every pending command ends.
 *   - CarlEgid works in the tabs IT opened; an existing tab only after the user shares it in the popup.
 *   - Communication: only while on, a long poll to the local engine with the pairing token (POST
 *     /api/browser/agent/poll, results to /api/browser/agent/result), the same channel as the other requests: nothing
 *     listens in the browser, and nothing is done in a page that CarlEgid did not open or the user did not share.
 *   - Never CarlEgid's own pages, never browser pages (only http/https); committing actions and secret fields only
 *     with the confirmed flag CarlEgid sends after the user's explicit confirmation (agent_page.js).
 *
 * createAgent(api, G) is exported for the node tests (fake browser API; options.manual: no automatic poll loop).
 */

(function () {
  const STATE_KEY = "carlegidAgent";
  const ALARM = "carlegid-agent";
  const PAGE_ORIGINS = { origins: ["<all_urls>"] };
  const RETRY_MS = 3000;
  const LOAD_TIMEOUT_MS = 15000;

  function createAgent(api, G, options = {}) {
    const sleep = options.sleep || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    const state = { enabled: false, agentTabs: new Set(), sharedTabs: new Set(), polling: false, available: true };

    // ---------------------------------------------------------------------------------------------------------- //
    // State, indicator
    // ---------------------------------------------------------------------------------------------------------- //

    async function load() {
      const stored = (await G.sessionArea().get(STATE_KEY))[STATE_KEY] || {};
      state.enabled = Boolean(stored.enabled);
      state.agentTabs = new Set(stored.agentTabs || []);
      state.sharedTabs = new Set(stored.sharedTabs || []);
      await indicate();
      if (state.enabled && !options.manual) loop();
    }

    function save() {
      return G.sessionArea().set({ [STATE_KEY]: { enabled: state.enabled, agentTabs: [...state.agentTabs], sharedTabs: [...state.sharedTabs] } });
    }

    async function indicate() {
      const action = api.action || api.browserAction;
      if (!action) return;
      try {
        await action.setBadgeText({ text: state.enabled ? "ON" : "" });
        if (state.enabled) await action.setBadgeBackgroundColor({ color: "#c62828" });
        await action.setTitle({ title: G.message(state.enabled ? "agentBadgeTitle" : "actionTitle") });
      } catch (_) { /* the indicator is best effort; the popup shows the state too */ }
    }

    function status() {
      return { enabled: state.enabled, available: state.available, agentTabs: [...state.agentTabs], sharedTabs: [...state.sharedTabs] };
    }

    async function setEnabled(on) {
      state.enabled = Boolean(on);
      if (!state.enabled) {
        state.agentTabs.clear();
        state.sharedTabs.clear();
        if (api.alarms) api.alarms.clear(ALARM);
        if (api.permissions) api.permissions.remove(PAGE_ORIGINS).catch(() => {});
        report(false).catch(() => {});                 // pending commands end at once in the engine
      } else if (api.alarms) {
        api.alarms.create(ALARM, { periodInMinutes: 0.5 });      // wakes the worker to keep asking
      }
      await save();
      await indicate();
      if (state.enabled && !options.manual) loop();
      return status();
    }

    async function share(tabId, on) {
      if (!state.enabled || typeof tabId !== "number") return status();
      if (on) state.sharedTabs.add(tabId); else state.sharedTabs.delete(tabId);
      await save();
      return status();
    }

    // ---------------------------------------------------------------------------------------------------------- //
    // Tabs CarlEgid may use
    // ---------------------------------------------------------------------------------------------------------- //

    const allowed = (tabId) => state.agentTabs.has(tabId) || state.sharedTabs.has(tabId);

    async function tabsReport() {
      const tabs = [];
      for (const id of new Set([...state.agentTabs, ...state.sharedTabs])) {
        try {
          const tab = await api.tabs.get(id);
          tabs.push({ id, title: tab.title || "", url: tab.url || "", active: Boolean(tab.active),
            agent: state.agentTabs.has(id), shared: state.sharedTabs.has(id) });
        } catch (_) {                                  // closed by the user: forgotten
          state.agentTabs.delete(id);
          state.sharedTabs.delete(id);
        }
      }
      return tabs;
    }

    /** Why CarlEgid may not act on this address ("" = it may): web pages only, never CarlEgid itself. */
    async function refused(url) {
      let parsed;
      try { parsed = new URL(String(url || "")); } catch (_) { return "not a web address"; }
      if (!["http:", "https:"].includes(parsed.protocol)) return "CarlEgid uses only web pages (http/https), never browser pages";
      const settings = await G.loadSettings();
      const own = [G.engineBase(settings), settings.interfaceUrl].filter(Boolean).map((base) => {
        try { return new URL(base).hostname; } catch (_) { return ""; }
      });
      return own.includes(parsed.hostname) ? "CarlEgid never uses its own pages" : "";
    }

    async function loaded(tabId) {
      const until = Date.now() + LOAD_TIMEOUT_MS;
      for (;;) {
        const tab = await api.tabs.get(tabId);
        if (tab.status === "complete" || Date.now() > until) return tab;
        await sleep(200);
      }
    }

    async function inPage(tabId, name, args) {
      await api.scripting.executeScript({ target: { tabId }, files: ["agent_page.js"] });
      const [result] = await api.scripting.executeScript({
        target: { tabId }, func: (fn, values) => globalThis.CarlEgidAgentPage[fn](...values), args: [name, args],
      });
      return result ? result.result : undefined;
    }

    async function inMainWorld(tabId, func) {
      const [result] = await api.scripting.executeScript({ target: { tabId }, world: "MAIN", func });
      return result ? result.result : undefined;
    }

    async function watch(tabId) {
      try { await inMainWorld(tabId, globalThis.CarlEgidAgentPage.watchConsole); } catch (_) { /* protected page */ }
    }

    // ---------------------------------------------------------------------------------------------------------- //
    // Commands of the engine
    // ---------------------------------------------------------------------------------------------------------- //

    async function handle(command) {
      if (!state.enabled) return { error: "the user switched off \"Let CarlEgid use this browser\"" };
      const name = command.command;
      if (name === "list_tabs") {
        const tabs = await tabsReport();
        const all = await api.tabs.query({});
        return { tabs, other_tabs: Math.max(0, all.length - tabs.length) };
      }
      if (name === "open_tab") {
        const why = await refused(command.url);
        if (why) return { error: why };
        const tab = await api.tabs.create({ url: command.url, active: true });
        state.agentTabs.add(tab.id);
        await save();
        const ready = await loaded(tab.id);
        await watch(tab.id);
        return { tab: tab.id, url: ready.url || command.url };
      }
      const tabId = command.tab;
      if (!allowed(tabId)) return { error: "this tab is not shared with CarlEgid: the user shares a tab from the extension's popup" };
      if (name === "release") {
        state.agentTabs.delete(tabId);
        state.sharedTabs.delete(tabId);
        await save();
        return { ok: true };
      }
      if (name === "navigate") {
        const why = await refused(command.url);
        if (why) return { error: why };
        await api.tabs.update(tabId, { url: command.url });
        await sleep(300);
      } else if (name === "back") {
        await api.tabs.goBack(tabId);
        await sleep(300);
      }
      let tab = await loaded(tabId);
      const why = await refused(tab.url);
      if (why) return { error: why, url: tab.url };
      if (name === "attach" || name === "navigate" || name === "back") {
        await watch(tabId);
        return { url: tab.url };
      }
      if (name === "snapshot") {
        await watch(tabId);
        return { url: tab.url, snapshot: await inPage(tabId, "snapshot", [command.max_elements, command.max_text]) };
      }
      if (name === "screenshot") {
        if (!tab.active) return { error: "the tab is not in front: CarlEgid does not bring tabs forward on its own; ask the user", url: tab.url };
        return { url: tab.url, image: await api.tabs.captureVisibleTab(tab.windowId, { format: "jpeg", quality: 80 }) };
      }
      if (name === "console") {
        return { url: tab.url, errors: (await inMainWorld(tabId, globalThis.CarlEgidAgentPage.readConsole)) || [] };
      }
      if (name === "scroll") {
        await api.scripting.executeScript({ target: { tabId }, func: (up) => window.scrollBy(0, up ? -700 : 700), args: [command.direction === "up"] });
        return { url: tab.url };
      }
      if (["click", "type", "select", "press"].includes(name)) {
        const value = name === "type" ? command.text : name === "select" ? command.option : command.key;
        const outcome = (await inPage(tabId, "act", [command.ref || "", name, value, command.confirmed === true])) || {};
        if (outcome.needs_confirmation) {
          return { error: `${outcome.reason}: take a new snapshot; CarlEgid asks the user before doing it`, url: tab.url };
        }
        if (outcome.error) return { error: outcome.error, url: tab.url };
        await sleep(300);
        tab = await loaded(tabId);
        return { url: tab.url, chosen: outcome.chosen };
      }
      return { error: `unknown command ${name}` };
    }

    // ---------------------------------------------------------------------------------------------------------- //
    // The long poll (only while on)
    // ---------------------------------------------------------------------------------------------------------- //

    async function report(enabled) {
      const settings = await G.loadSettings();
      return G.engineFetch(settings, "/api/browser/agent/poll", { method: "POST", body: { enabled, tabs: [], wait: false } });
    }

    async function pollOnce() {
      const settings = await G.loadSettings();
      const response = await G.engineFetch(settings, "/api/browser/agent/poll",
        { method: "POST", body: { enabled: true, tabs: await tabsReport(), wait: true } });
      const data = await response.json();
      if (data.available === false) {                  // the owner turned it off, or this pairing is not the owner's
        await setEnabled(false);
        state.available = false;
        return true;
      }
      state.available = true;
      for (const command of data.commands || []) {
        let result;
        try { result = await handle(command); } catch (error) { result = { error: String(error && error.message || error) }; }
        await G.engineFetch(settings, "/api/browser/agent/result", { method: "POST", body: { id: command.id, result } });
      }
      return true;
    }

    async function loop() {
      if (state.polling) return;
      state.polling = true;
      try {
        while (state.enabled) {
          let ok = false;
          try { ok = await pollOnce(); } catch (_) { ok = false; }
          if (!ok && state.enabled) await sleep(RETRY_MS);
        }
      } finally {
        state.polling = false;
      }
    }

    return { load, setEnabled, share, status, handle, tabsReport, pollOnce, loop, state };
  }

  const exported = { createAgent, STATE_KEY, ALARM, PAGE_ORIGINS };
  globalThis.CarlEgidAgent = exported;
  if (typeof module !== "undefined" && module.exports) module.exports = exported;
})();
