"use strict";

// SEC-16b: every "open in the browser" of the extension goes through app.openInterface(route). With the engine's
// server.local_owner_proof on, the browser of this computer cannot read the key: the extension asks for a one-time code
// (POST /api/auth/local/code with the key, as the launchers do) and opens <interface>/#local_code=<code>&next=<route>
// (interface/js/api/local_session.js). Without a proof to ask, a key, a loopback engine, or on any failure: the plain
// address, exactly as before.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { HEADER, LocalKey, interfaceAddress } = require("../lib/local_proof");
const { isLoopback } = require("../lib/local_fetch");
const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");

const KEY = "K".repeat(43);
const CODE = "c0de_C0DE-c0de_C0DE";
const UI = "https://127.0.0.1:8781";
const ENGINE = "https://127.0.0.1:8780";
const answer = (body, ok = true) => ({ ok, status: ok ? 200 : 403, json: async () => body });

function recorder(reply) {
  const calls = [];
  const fetchImpl = async (url, options) => { calls.push({ url, options }); return typeof reply === "function" ? reply() : reply; };
  return { calls, fetchImpl };
}

function address(fetchImpl, extra = {}) {
  return interfaceAddress({ interfaceBase: UI, engineBase: ENGINE, key: () => KEY, isLoopback, fetchImpl, ...extra });
}

test("proof asked: a one-time code with the key header, then the interface at the code and the route", async () => {
  const { calls, fetchImpl } = recorder(answer({ required: true, code: CODE, expires_in: 60 }));
  assert.equal(await address(fetchImpl, { route: "/c/abc_1-2" }), `${UI}/#local_code=${CODE}&next=/c/abc_1-2`);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, `${ENGINE}/api/auth/local/code`);
  assert.equal(calls[0].options.method, "POST");
  assert.equal(calls[0].options.headers[HEADER], KEY);
  assert.equal(calls[0].options.headers.Authorization, undefined);               // the key only, never an account's token
  assert.equal(await address(fetchImpl, { route: "/c/c1/command/stats" }), `${UI}/#local_code=${CODE}&next=/c/c1/command/stats`);
  assert.equal(await address(fetchImpl, { route: "/board" }), `${UI}/#local_code=${CODE}&next=/board`);
  assert.equal(await address(fetchImpl), `${UI}/#local_code=${CODE}`);          // home: the launchers' own form
});

test("the plain address, exactly as before, whenever there is no code to give", async () => {
  const plain = (route) => (route ? `${UI}/#${route}` : UI);
  const cases = [
    ["proof not asked", recorder(answer({ required: false })), {}],
    ["refused (a stale key)", recorder(answer({ detail: "no" }, false)), {}],
    ["engine down", recorder(() => { throw new Error("ECONNREFUSED"); }), {}],
    ["not JSON", recorder({ ok: true, status: 200, json: async () => { throw new SyntaxError("x"); } }), {}],
    ["a code that is not one", recorder(answer({ required: true, code: "../../x" })), {}],
  ];
  for (const [name, { fetchImpl }] of cases) {
    assert.equal(await address(fetchImpl, { route: "/c/c1" }), plain("/c/c1"), name);
    assert.equal(await address(fetchImpl), plain(""), name);
  }
  const none = recorder(answer({ required: true, code: CODE }));
  assert.equal(await address(none.fetchImpl, { route: "/board", key: () => null }), plain("/board"));          // no key
  assert.equal(await address(none.fetchImpl, { route: "/board", key: () => { throw new Error("EACCES"); } }), plain("/board"));
  assert.equal(await address(none.fetchImpl, { route: "/board", engineBase: "https://192.168.1.10:8780" }), plain("/board"));
  assert.equal(none.calls.length, 0, "no key, or an engine of another host: nothing asked (the key never leaves)");
});

test("a route the interface would refuse gets no code (the page would open at home)", async () => {
  const { calls, fetchImpl } = recorder(answer({ required: true, code: CODE }));
  for (const route of ["//evil.example/x", "/c/x?y=1", "/c/x#y", "/javascript:alert(1)", "/c/%2F", "c/x"]) {
    assert.equal(await address(fetchImpl, { route }), `${UI}/#${route}`, route);
  }
  assert.equal(calls.length, 0);
});

test("app.openInterface: the locator's addresses, the key file, the client's fetch, one openExternal", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "carlegid-open-interface-"));
  const file = path.join(dir, "local_owner.key");
  fs.writeFileSync(file, `${KEY}\n`, { mode: 0o600 });
  const fake = createFakeVscode({ settings: { engineUrl: "http://127.0.0.1:8780", interfaceUrl: "" } });
  const opened = [];
  fake.vscode.env.openExternal = async (uri) => { opened.push(String(uri)); return true; };
  fake.vscode.Uri = { parse: (value) => value };
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const app = new CarlEgidApp(fakeContext());
    app.localKey = new LocalKey(file);
    const asked = [];
    let reply = { required: true, code: CODE };
    app.client.fetchImpl = async (url, options = {}) => { asked.push([url, options.headers[HEADER]]); return answer(reply); };
    await app.openInterface("/c/c9");
    reply = { required: false };
    await app.openInterface("/board");
    await app.separateSession().openInterface("/command/remote");     // a separate chat panel: the same way
    assert.deepEqual(asked, [["http://127.0.0.1:8780/api/auth/local/code", KEY], ["http://127.0.0.1:8780/api/auth/local/code", KEY],
      ["http://127.0.0.1:8780/api/auth/local/code", KEY]]);
    assert.deepEqual(opened, [`http://127.0.0.1:8781/#local_code=${CODE}&next=/c/c9`, "http://127.0.0.1:8781/#/board",
      "http://127.0.0.1:8781/#/command/remote"]);
  });
});

test("every place that opens the interface in the browser goes through app.openInterface", () => {
  const root = path.join(__dirname, "..");
  const files = ["extension.js", ...fs.readdirSync(path.join(root, "src")).filter((n) => n.endsWith(".js")).map((n) => `src/${n}`)];
  for (const name of files) {
    const source = fs.readFileSync(path.join(root, name), "utf8");
    assert.doesNotMatch(source, /interfaceUrl\(\s*[`"']\/#/, `${name}: a hash route of the interface outside app.openInterface`);
    assert.doesNotMatch(source, /openExternal\([^)]*interfaceUrl/, `${name}: openExternal of the interface without the sign-in code`);
  }
  const uses = files.map((name) => (fs.readFileSync(path.join(root, name), "utf8").match(/\.openInterface\(/g) || []).length);
  assert.ok(uses.reduce((a, b) => a + b, 0) >= 6, "extension.js, chat_commands (2), chat_links, chat_panel, project_view");
});

test("app.localSignInCode (the companion window): the same code, or null", async () => {
  const fake = createFakeVscode({ settings: { engineUrl: "http://127.0.0.1:8780", interfaceUrl: "" } });
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const app = new CarlEgidApp(fakeContext());
    app.localKey = { current: () => KEY };
    let reply = answer({ required: true, code: CODE });
    app.client.fetchImpl = async () => reply;
    assert.equal(await app.localSignInCode(), CODE);
    reply = answer({ required: false });
    assert.equal(await app.localSignInCode(), null);
    app.localKey = { current: () => null };
    assert.equal(await app.localSignInCode(), null);
  });
});
