"use strict";

// The engine's address (auto), HTTPS with CarlEgid's local authority pinned on first use, the sign-in and its token
// (live 2026-11-06: the engine served HTTPS only and every chat belonged to its account; the extension asked
// http://127.0.0.1:8780 without a session and saw nothing).

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const https = require("node:https");
const { execFileSync } = require("node:child_process");

const { EngineLocator, explicit } = require("../lib/engine_detect");
const { createLocalFetch, isLoopback } = require("../lib/local_fetch");
const { Session, withToken, TOKEN_KEY } = require("../lib/session");
const { EngineClient } = require("../lib/engine_client");

const ok = (body = {}) => ({ ok: true, status: 200, statusText: "", json: async () => body, text: async () => JSON.stringify(body) });

test("auto finds the HTTPS engine, falls back to HTTP, a set address wins, a failure detects again", async () => {
  let up = new Set(["https://127.0.0.1:8780"]);
  const asked = [];
  const fetchImpl = async (url) => {
    asked.push(url);
    if ([...up].some((base) => url.startsWith(base))) return ok({ engine: "ok" });
    throw new Error("ECONNREFUSED");
  };
  let setting = "auto";
  const locator = new EngineLocator({ fetchImpl, engineSetting: () => setting, interfaceSetting: () => "" });
  assert.equal(await locator.detect(), "https://127.0.0.1:8780");
  assert.equal(locator.interfaceBase(), "https://127.0.0.1:8781");
  asked.length = 0;
  await locator.detect();
  assert.equal(asked.length, 0);                                     // detected once, kept
  up = new Set(["http://127.0.0.1:8780"]);
  locator.forget();
  assert.equal(await locator.detect(), "http://127.0.0.1:8780");
  assert.equal(locator.interfaceBase(), "http://127.0.0.1:8781");
  setting = "https://192.168.1.10:8780/";
  assert.equal(await locator.detect(), "https://192.168.1.10:8780");
  assert.equal(explicit("AUTO"), "");
});

function openssl(...args) {
  execFileSync("openssl", args, { stdio: "ignore" });
}

function authority() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "carlegid-ca-"));
  const file = (name) => path.join(dir, name);
  openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", file("ca.key"), "-out", file("ca.pem"),
    "-subj", "/CN=test authority", "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign");
  openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", file("server.key"), "-out", file("server.csr"), "-subj", "/CN=CarlEgid");
  fs.writeFileSync(file("ext"), "subjectAltName=IP:127.0.0.1,DNS:localhost\nextendedKeyUsage=serverAuth\n");
  openssl("x509", "-req", "-in", file("server.csr"), "-CA", file("ca.pem"), "-CAkey", file("ca.key"), "-CAcreateserial",
    "-days", "2", "-extfile", file("ext"), "-out", file("server.pem"));
  return { dir, read: (name) => fs.readFileSync(file(name), "utf8") };
}

let hasOpenssl = true;
try { execFileSync("openssl", ["version"], { stdio: "ignore" }); } catch (_) { hasOpenssl = false; }

test("HTTPS with the local authority: pinned once from this computer, then every connection verified",
  { skip: !hasOpenssl && "openssl is needed" }, async () => {
    const ca = authority();
    const seen = [];
    const server = https.createServer({ key: ca.read("server.key"), cert: ca.read("server.pem") }, (request, response) => {
      seen.push(`${request.method} ${request.url} ${request.headers.authorization || "-"}`);
      if (request.url === "/api/tls/authority.crt") { response.end(ca.read("ca.pem")); return; }
      if (request.url === "/api/stream") {
        response.writeHead(200, { "Content-Type": "text/event-stream" });
        response.write("data: {\"type\":\"token\",\"text\":\"ciao\"}\n\n");
        response.end();
        return;
      }
      let body = "";
      request.on("data", (chunk) => { body += chunk; });
      request.on("end", () => { response.setHeader("Content-Type", "application/json"); response.end(JSON.stringify({ echo: body })); });
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const base = `https://127.0.0.1:${server.address().port}`;
    try {
      let pinned = null;
      const fetchImpl = createLocalFetch({ getPinned: () => pinned, setPinned: (pem) => { pinned = pem; } });
      const answer = await fetchImpl(`${base}/api/x`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{\"a\":1}" });
      assert.equal(answer.status, 200);
      assert.deepEqual(await answer.json(), { echo: "{\"a\":1}" });
      assert.ok(pinned.includes("BEGIN CERTIFICATE") && !pinned.includes("PRIVATE"));
      const sent = https.request;
      const agents = [];
      https.request = (url, options, callback) => { agents.push(options.agent); return sent(url, options, callback); };
      let connections = 0;
      server.on("secureConnection", () => { connections += 1; });
      try {
        const stream = await fetchImpl(`${base}/api/stream`);
        assert.match(await stream.text(), /"ciao"/);                  // a web ReadableStream body: SSE reads it
        await (await fetchImpl(`${base}/api/x`, { method: "POST", body: "{}" })).json();
      } finally {
        https.request = sent;
      }
      // PC-2.4: one keep-alive agent with the trust store built once, not a new one at every new connection
      assert.equal(agents.length, 2);
      assert.ok(agents[0] && agents[0] === agents[1] && agents[0].options.secureContext && agents[0].keepAlive);
      assert.equal(connections, 0);               // the first request's connection kept alive for the next ones
      assert.equal(seen.filter((line) => line.includes("authority.crt")).length, 1);   // pinned once
      // a wrong authority given by hand is never bypassed
      const other = authority();
      const wrongFile = path.join(other.dir, "ca.pem");
      const strict = createLocalFetch({ caFile: () => wrongFile });
      await assert.rejects(strict(`${base}/api/x`), (error) => /certificate|self.signed|verify/i.test(String(error.code || error.message)));
    } finally {
      server.close();
    }
  });

test("only loopback addresses may pin an authority", () => {
  assert.ok(isLoopback("https://127.0.0.1:8780/api/health") && isLoopback("https://localhost:8780") && isLoopback("https://[::1]:8780"));
  assert.ok(!isLoopback("https://192.168.178.22:8780") && !isLoopback("https://carlegid.example.org"));
});

function stores() {
  const secrets = new Map();
  const state = new Map();
  return {
    secrets: { get: async (k) => secrets.get(k), store: async (k, v) => { secrets.set(k, v); }, delete: async (k) => { secrets.delete(k); } },
    state: { get: (k) => state.get(k), update: async (k, v) => { if (v === undefined) state.delete(k); else state.set(k, v); } },
    raw: { secrets, state },
  };
}

test("sign-in with the authenticator code: the token only in the secret store, sent as a bearer", async () => {
  const s = stores();
  const session = new Session(s);
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, init });
    const body = init.body ? JSON.parse(init.body) : {};
    if (url.endsWith("/api/auth/login")) {
      return body.code === "123456" ? ok({ token: "tok-secret", user: { id: "u1", username: "alex", display_name: "Alex Example" } })
        : ok({ totp_required: true });
    }
    return ok([]);
  };
  const client = new EngineClient({ baseUrl: () => "https://127.0.0.1:8780", fetchImpl, token: () => session.current() });
  const user = await session.signIn(client, { credentials: async () => ({ username: "alex", password: "pw" }), code: async () => "123456" });
  assert.equal(user.id, "u1");
  assert.equal(s.raw.secrets.get(TOKEN_KEY), "tok-secret");
  assert.ok(![...s.raw.state.values()].some((value) => JSON.stringify(value).includes("tok-secret")));   // never in state
  assert.equal(session.label(), "Alex Example");
  assert.equal(calls[0].init.headers.Authorization, undefined);       // the sign-in itself carries no token
  await client.request("/api/conversations");
  assert.equal(calls.at(-1).init.headers.Authorization, "Bearer tok-secret");
  assert.equal(withToken("https://x/api/files/1", "a b"), "https://x/api/files/1?token=a%20b");
  await session.signOut(client);
  assert.ok(calls.at(-1).url.endsWith("/api/auth/logout") && !s.raw.secrets.has(TOKEN_KEY) && session.label() === "");
});

test("a 401 clears the session and asks again; an unreachable engine is detected again; no token in errors", async () => {
  let unauthorized = 0;
  let unreachable = 0;
  const client = new EngineClient({
    baseUrl: () => "https://127.0.0.1:8780",
    token: () => "tok-never-shown",
    onUnauthorized: () => { unauthorized += 1; },
    onUnreachable: () => { unreachable += 1; },
    fetchImpl: async (url) => {
      if (url.endsWith("/down")) throw new Error("ECONNREFUSED");
      return { ok: false, status: 401, statusText: "Unauthorized", json: async () => ({ detail: "Sign-in required" }) };
    },
  });
  await assert.rejects(client.request("/api/conversations"), (error) => error.status === 401 && !error.message.includes("tok-never-shown"));
  assert.equal(unauthorized, 1);
  await assert.rejects(client.request("/down"), (error) => error.status === 0 && !error.message.includes("tok-never-shown"));
  assert.equal(unreachable, 1);
});

test("an expired session (the engine reads it as a guest) is cleared and the sign-in offered", async () => {
  const { createFakeVscode, withFakeVscode, fakeContext } = require("./fake_vscode");
  const fake = createFakeVscode();
  await withFakeVscode(fake.vscode, async () => {
    const { CarlEgidApp } = require("../src/app");
    const context = fakeContext();
    const app = new CarlEgidApp(context);
    await app.session.save("tok-expired", { id: "u1", username: "alex", display_name: "Alex" });
    app.client.fetchImpl = async (url) => (url.endsWith("/api/auth/me") ? ok({ user: null }) : ok([]));
    await app.offerSignIn();
    assert.equal(app.session.current(), null);
    assert.equal(await app.session.secrets.get(TOKEN_KEY), undefined);
    assert.ok(fake.messages.some((item) => String(item[1]).includes("Sign in")));
  });
});
