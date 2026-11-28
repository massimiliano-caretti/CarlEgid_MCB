"use strict";

// Node tests of agent_control.js ("Let CarlEgid use this browser") with a fake browser API and a fake engine: off by
// default and nothing works while off; the agent works in the tabs it opened, others only once shared; never browser
// pages or CarlEgid's own pages; a committing action the page refuses comes back as a refusal; the indicator and the
// one-click stop; the long poll posts each result under its command's id.

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");

require(path.join(__dirname, "..", "agent_page.js"));               // the page functions run in the main world
const { createAgent, STATE_KEY } = require(path.join(__dirname, "..", "agent_control.js"));

function fakeBrowser({ tabs = {}, pageAnswer = () => ({ ok: true }) } = {}) {
  const calls = { created: [], scripts: [], badge: [], alarms: [], removed: [], fetches: [], captured: [] };
  const session = {};
  let nextTab = 100;
  const api = {
    tabs: {
      get: async (id) => {
        if (!tabs[id]) throw new Error("No tab with id");
        return { id, status: "complete", active: true, windowId: 1, title: "", ...tabs[id] };
      },
      query: async () => Object.keys(tabs).map((id) => ({ id: Number(id) })),
      create: async ({ url }) => { const id = nextTab++; tabs[id] = { url, title: "New" }; calls.created.push(url); return { id }; },
      update: async (id, { url }) => { tabs[id].url = url; },
      goBack: async () => {},
      captureVisibleTab: async () => { calls.captured.push(true); return "data:image/jpeg;base64,AAAA"; },
    },
    scripting: {
      executeScript: async (details) => {
        calls.scripts.push(details);
        if (details.files) return [];
        const [name, values] = details.args || [];
        if (name === "act") return [{ result: pageAnswer(...values) }];
        if (name === "snapshot") return [{ result: { url: tabs[details.target.tabId].url, elements: [], text: "hi" } }];
        return [{ result: [] }];
      },
    },
    action: {
      setBadgeText: async ({ text }) => calls.badge.push(text),
      setBadgeBackgroundColor: async () => {},
      setTitle: async () => {},
    },
    alarms: { create: (name) => calls.alarms.push(["create", name]), clear: (name) => calls.alarms.push(["clear", name]) },
    permissions: { remove: async (what) => { calls.removed.push(what); return true; } },
  };
  let answers = [];
  const G = {
    sessionArea: () => ({
      get: async (key) => ({ [key]: session[key] }),
      set: async (value) => Object.assign(session, value),
    }),
    loadSettings: async () => ({ engineUrl: "https://127.0.0.1:8780", interfaceUrl: "", token: "gbx_t" }),
    engineBase: (settings) => settings.engineUrl,
    message: (name) => name,
    engineFetch: async (settings, route, options) => {
      calls.fetches.push([route, options.body]);
      const answer = route.endsWith("/poll") && answers.length ? answers.shift() : { commands: [], available: true };
      return { json: async () => answer };
    },
  };
  const agent = createAgent(api, G, { sleep: async () => {}, manual: true });
  return { agent, api, calls, session, setAnswers: (list) => { answers = list; } };
}

test("off by default: nothing is polled and every command is refused", async () => {
  const { agent, calls } = fakeBrowser({ tabs: { 7: { url: "https://mail.example/" } } });
  await agent.load();
  assert.equal(agent.status().enabled, false);
  assert.deepEqual(calls.fetches, []);
  const result = await agent.handle({ command: "open_tab", url: "https://example.org/" });
  assert.match(result.error, /switched off/);
  assert.match((await agent.handle({ command: "snapshot", tab: 7 })).error, /switched off/);
  assert.deepEqual(calls.created, []);
  assert.deepEqual(calls.scripts, []);
});

test("switched on: the red ON badge; the agent opens its own tab and reads it; the user's tabs stay private", async () => {
  const { agent, calls, session } = fakeBrowser({ tabs: { 7: { url: "https://mail.example/", title: "Mail" } } });
  await agent.setEnabled(true);
  assert.equal(calls.badge.at(-1), "ON");
  assert.deepEqual(calls.alarms[0], ["create", "carlegid-agent"]);
  const opened = await agent.handle({ command: "open_tab", url: "https://example.org/" });
  assert.equal(opened.tab, 100);
  assert.deepEqual(session[STATE_KEY].agentTabs, [100]);
  const shot = await agent.handle({ command: "snapshot", tab: 100, max_elements: 80, max_text: 3000 });
  assert.equal(shot.url, "https://example.org/");
  assert.equal(shot.snapshot.text, "hi");
  // the user's own tab: refused until they share it, and not described in the tab list
  assert.match((await agent.handle({ command: "snapshot", tab: 7 })).error, /not shared/);
  const listed = await agent.handle({ command: "list_tabs" });
  assert.deepEqual(listed.tabs.map((tab) => tab.id), [100]);
  assert.equal(listed.other_tabs, 1);
  await agent.share(7, true);
  assert.equal((await agent.handle({ command: "attach", tab: 7 })).url, "https://mail.example/");
  assert.deepEqual((await agent.handle({ command: "list_tabs" })).tabs.map((tab) => [tab.id, tab.shared]), [[100, false], [7, true]]);
});

test("never browser pages, never CarlEgid's own pages", async () => {
  const { agent, calls } = fakeBrowser();
  await agent.setEnabled(true);
  assert.match((await agent.handle({ command: "open_tab", url: "chrome://settings" })).error, /only web pages/);
  assert.match((await agent.handle({ command: "open_tab", url: "https://127.0.0.1:8781/" })).error, /its own pages/);
  assert.deepEqual(calls.created, []);
});

test("an action the page reads as committing, without the confirmation, comes back refused; confirmed it runs", async () => {
  const seen = [];
  const { agent } = fakeBrowser({
    tabs: {},
    pageAnswer: (ref, action, value, confirmed) => {
      seen.push([ref, action, confirmed]);
      return confirmed ? { ok: true } : { needs_confirmation: "login", reason: `clicking ${ref} needs the user's confirmation (login)` };
    },
  });
  await agent.setEnabled(true);
  const { tab } = await agent.handle({ command: "open_tab", url: "https://shop.example/login" });
  const refused = await agent.handle({ command: "click", tab, ref: "e3" });
  assert.match(refused.error, /confirmation \(login\).*CarlEgid asks the user/);
  const done = await agent.handle({ command: "click", tab, ref: "e3", confirmed: true });
  assert.equal(done.error, undefined);
  assert.deepEqual(seen, [["e3", "click", false], ["e3", "click", true]]);
  // a confirmed flag is only `true` itself, never a truthy string from somewhere else
  await agent.handle({ command: "type", tab, ref: "e2", text: "x", confirmed: "yes" });
  assert.deepEqual(seen.at(-1), ["e2", "type", false]);
});

test("a screenshot only of a tab in front: CarlEgid never brings tabs forward by itself", async () => {
  const { agent, calls } = fakeBrowser({ tabs: { 7: { url: "https://mail.example/", active: false } } });
  await agent.setEnabled(true);
  await agent.share(7, true);
  assert.match((await agent.handle({ command: "screenshot", tab: 7 })).error, /not in front/);
  assert.deepEqual(calls.captured, []);
});

test("one click on Stop: off, the badge cleared, page access given back, the engine told, the tabs forgotten", async () => {
  const { agent, calls, session } = fakeBrowser();
  await agent.setEnabled(true);
  await agent.handle({ command: "open_tab", url: "https://example.org/" });
  await agent.setEnabled(false);
  assert.equal(agent.status().enabled, false);
  assert.equal(calls.badge.at(-1), "");
  assert.deepEqual(calls.alarms.at(-1), ["clear", "carlegid-agent"]);
  assert.deepEqual(calls.removed, [{ origins: ["<all_urls>"] }]);
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert.deepEqual(calls.fetches.at(-1), ["/api/browser/agent/poll", { enabled: false, tabs: [], wait: false }]);
  assert.deepEqual(session[STATE_KEY], { enabled: false, agentTabs: [], sharedTabs: [] });
});

test("the long poll runs each command and posts its result under the command's id", async () => {
  const { agent, calls, setAnswers } = fakeBrowser();
  await agent.setEnabled(true);
  calls.fetches.length = 0;
  setAnswers([{ available: true, commands: [{ id: "c1", command: "open_tab", url: "https://example.org/" },
    { id: "c2", command: "snapshot", tab: 999 }] }]);
  assert.equal(await agent.pollOnce(), true);
  const posted = calls.fetches.filter(([route]) => route.endsWith("/result")).map(([, body]) => body);
  assert.deepEqual(posted.map((body) => body.id), ["c1", "c2"]);
  assert.equal(posted[0].result.tab, 100);
  assert.match(posted[1].result.error, /not shared/);
  // the owner turned it off in CarlEgid (or the pairing is not the owner's): the switch goes off
  setAnswers([{ available: false, commands: [] }]);
  await agent.pollOnce();
  assert.equal(agent.status().enabled, false);
  assert.equal(agent.status().available, false);
});
