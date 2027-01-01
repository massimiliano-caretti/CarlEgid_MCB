"use strict";

// SEC-16b: the extension proves it runs on this computer (lib/local_proof.js): the key file is read (again only when
// it changes) and sent as X-CarlEgid-Local-Proof with every request, also upload and sign-in; never anything else.

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { EngineClient } = require("../lib/engine_client");
const { HEADER, LocalKey, keyFile } = require("../lib/local_proof");

const KEY = "A".repeat(43);

function folder() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "carlegid-local-proof-"));
}

test("the key file: the environment, then the engine's packaged path, then the engine folder's data", () => {
  assert.equal(keyFile({ env: { CARLEGID_LOCAL_KEY_FILE: "/x/key" }, packaged: "/p/key" }), "/x/key");
  assert.equal(keyFile({ env: {}, packaged: "/p/key" }), "/p/key");
  assert.equal(keyFile({ env: {}, packaged: "", extensionDir: "/repo/integrations/vscode-carlegid" }),
    path.join("/repo", "data", "run", "local_owner.key"));
});

test("the key is read once, again when the file changes, and only when it is a key", () => {
  const file = path.join(folder(), "local_owner.key");
  const key = new LocalKey(file);
  assert.equal(key.current(), null);                                  // no file: no proof
  fs.writeFileSync(file, `${KEY}\n`, { mode: 0o600 });
  let reads = 0;
  const counting = { statSync: (p) => fs.statSync(p), readFileSync: (...args) => { reads += 1; return fs.readFileSync(...args); } };
  const watched = new LocalKey(file, counting);
  assert.equal(watched.current(), KEY);
  assert.equal(watched.current(), KEY);
  assert.equal(reads, 1, "read again only when it changes");
  fs.writeFileSync(file, `${"B".repeat(44)}\n`);
  const later = new Date(Date.now() + 5000);
  fs.utimesSync(file, later, later);
  assert.equal(watched.current(), "B".repeat(44));
  fs.writeFileSync(file, "not a key");
  fs.utimesSync(file, new Date(Date.now() + 9000), new Date(Date.now() + 9000));
  assert.equal(watched.current(), null);
});

test("every request carries the proof beside the account's token, the sign-in call too", async () => {
  const seen = [];
  const client = new EngineClient({
    baseUrl: () => "http://127.0.0.1:8780", token: () => "session", localProof: () => KEY,
    fetchImpl: async (url, options) => {
      seen.push(options.headers || {});
      return { ok: true, status: 200, statusText: "OK", text: async () => "{}", json: async () => ({}) };
    },
  });
  await client.request("/api/auth/users");
  await client.request("/api/auth/login", { method: "POST", body: {}, anonymous: true });
  await client.upload("/api/speech/transcribe", "audio", new Uint8Array([1]), "a.webm");
  assert.equal(seen[0][HEADER], KEY);
  assert.equal(seen[0].Authorization, "Bearer session");
  assert.equal(seen[1][HEADER], KEY);
  assert.equal(seen[1].Authorization, undefined);
  assert.equal(seen[2][HEADER], KEY);
});

test("without a key (or to another host: app.js gives none) no proof header is sent", async () => {
  let headers = null;
  const client = new EngineClient({ baseUrl: () => "https://192.168.1.10:8780", localProof: () => null,
    fetchImpl: async (url, options) => { headers = options.headers; return { ok: true, status: 204 }; } });
  await client.request("/api/health");
  assert.equal(HEADER in headers, false);
});
