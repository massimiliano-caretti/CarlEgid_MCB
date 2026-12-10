"use strict";

/**
 * Review round 13 (integrations): message ordering of a panel that opens during a turn, a message sent while the
 * first turn of a new chat is still creating it, the answer stream closed when a handler fails, agent suggestions
 * matched without case, the webview nonces.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("fs");
const path = require("path");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");
const { readEventStream } = require("../lib/sse");

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

function deferred() {
  let resolve;
  const promise = new Promise((r) => { resolve = r; });
  return { promise, resolve };
}

test("chat panel: events queued while it opens are drawn after its history, in their order", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const history = deferred();
    const app = {
      conversationId: "c1", busy: true, activity: null, language: "en", context: fakeContext(),
      t: (text) => text, on: () => ({ dispose() {} }), options: () => ({ planMode: false }), setOptions: async (o) => o,
      workspaceFolder: () => "", agentsEvent: () => null, pendingPermissions: new Map(),
      conversation(id) { return this.client.request(`/api/conversations/${id}`); },   // src/app.js
      client: {
        capabilities: async () => ({ features: [] }),
        url: (p) => `http://127.0.0.1:8780${p}`,
        request: (p) => {
          if (p === "/api/models") return Promise.resolve([]);
          if (p === "/api/conversations/c1") return history.promise;
          return new Promise(() => {});                                   // memory clock: never answers here
        },
      },
    };
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    panel.post({ type: "event", event: { type: "token", text: "early" } });   // before the webview is ready
    const starting = panel.init();
    await tick();
    panel.post({ type: "event", event: { type: "token", text: "live" } });    // while the history loads
    history.resolve({ id: "c1", title: "t", messages: [{ id: "m1", role: "user", content: "hi" }] });
    await starting;
    const order = posted.map((m) => (m.type === "event" ? m.event.text : m.type));
    assert.deepEqual(order.filter((item) => ["init", "history", "early", "live"].includes(item)),
      ["init", "history", "early", "live"], JSON.stringify(order));
    assert.equal(panel.ready, true);
    panel.post({ type: "event", event: { type: "token", text: "after" } });
    assert.equal(posted[posted.length - 1].event.text, "after");              // ready: sent at once
  });
});

test("chat panel: a panel closed while it starts posts nothing and stays not ready", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { ChatPanel } = require("../src/chat_panel");
    const models = deferred();
    const app = {
      conversationId: null, busy: false, language: "en", context: fakeContext(), t: (text) => text,
      on: () => ({ dispose() {} }), options: () => ({}), workspaceFolder: () => "", agentsEvent: () => null,
      pendingPermissions: new Map(),
      client: { capabilities: async () => ({ features: [] }), url: (p) => p, request: () => models.promise },
    };
    const panel = new ChatPanel(app, {});
    const posted = [];
    panel.panel = { webview: { postMessage: (m) => posted.push(m) }, visible: true };
    const starting = panel.init();
    panel.panel = null;                                                       // disposed
    models.resolve([]);
    await starting;
    assert.deepEqual(posted, []);
    assert.equal(panel.ready, false);
  });
});

test("app: a message sent while the first turn is still creating the chat becomes the next turn", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const app = new CarlEgidApp(fakeContext());
    let finish;
    const running = { promise: new Promise((resolve) => { finish = resolve; }), controller: new AbortController() };
    running.promise.then(() => { app.turn = null; });
    app.turn = running;                                       // a turn runs, but the chat has no id yet
    const started = [];
    app.runTurn = async (text) => { started.push(text); };
    const requests = [];
    app.client.request = async (p) => { requests.push(p); return {}; };
    const pending = app.send("and also the tests");
    await tick();
    assert.deepEqual(started, []);
    assert.ok(!requests.some((p) => p.endsWith("/interject")));
    finish();
    await pending;
    assert.deepEqual(started, ["and also the tests"]);
  });
});

test("sse: the stream is cancelled when an event handler throws", async () => {
  let cancelled = false;
  const body = new ReadableStream({
    start(controller) { controller.enqueue(new TextEncoder().encode('data: {"type":"token"}\n\n')); },
    cancel() { cancelled = true; },
  });
  await assert.rejects(readEventStream(body, () => { throw new Error("handler failed"); }), /handler failed/);
  assert.equal(cancelled, true);
});

test("mentions: @agent suggestions ignore case and skip agents without a name", async () => {
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { MentionResolver } = require("../src/mentions");
    const app = {
      conversationId: null, workspaceFolder: () => "",
      client: { request: async () => ({ agents: [{ name: "Reviewer" }, { description: "no name" }, { name: "coder" }] }) },
    };
    const resolver = new MentionResolver(app);
    const items = await resolver.suggest("agent", "REV");
    assert.deepEqual(items.map((item) => item.label), ["Reviewer"]);
    resolver.dispose();
  });
});

test("render: a link address with ** keeps its characters; a NUL cannot forge a placeholder", () => {
  const R = require("../lib/render");
  const html = R.markdownLite("Read [the doc](https://h/a**b**c) and **this**, `x**y**z`");
  assert.ok(html.includes('data-href="https://h/a**b**c"'), html);
  assert.ok(!/data-href="[^"]*<strong>/.test(html), html);
  assert.ok(html.includes("<strong>this</strong>"), html);
  assert.ok(html.includes("<code>x**y**z</code>"), html);
  assert.ok(!R.markdownLite("\u00000\u0000 `a`").includes("\u0000"));
});

test("webview: the Ollama switch poller is started once, even if init repeats", () => {
  const source = require("../lib/webview_scripts").CHAT_SCRIPTS.map((name) => fs.readFileSync(path.join(__dirname, "..", "media", name), "utf8")).join("\n");
  const pollers = source.match(/setInterval\(\(\) => \{ if \(!document\.hidden\) vscode\.postMessage\(\{ type: "ollamaPower" \}\)/g) || [];
  assert.equal(pollers.length, 1);
  assert.ok(source.includes('if (!powerPoller) powerPoller = setInterval('));
  assert.ok(!source.includes("selfPoller") && !source.includes('type: "personality"'));   // no P button: no poller
  assert.ok(source.includes('if (!remotePoller) remotePoller = setInterval('));    // and the R button's
});

test("webview nonces come from the secure random source", () => {
  for (const file of ["src/chat_panel.js", "src/run_page.js"]) {
    const source = fs.readFileSync(path.join(__dirname, "..", file), "utf8");
    assert.ok(!/Math\.random/.test(source), file);
    assert.ok(/crypto\.randomBytes\(16\)/.test(source), file);
  }
});
