"use strict";

/**
 * CarlEgid's companion window from the editor (the owner, 2026-11-21): a click on his face opens his animated
 * photograph with his voice in a small window of its own, and while it is open his answers here are read aloud.
 *  - the face in the chat is a button (click, Enter, Space) that asks the extension for the "companion" command only;
 *  - the window: a Chromium browser's app window when one is found (the setting wins), else the default browser;
 *  - the relay: one request per turn while no window listens; with a window, the turn's text in ordered batches
 *    (start, text, withdraw, flush, end), each panel's turn its own.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const { loadWebview } = require("./support_webview");
const { createFakeVscode, withFakeVscode } = require("./fake_vscode");

const FACE = "vscode-webview://panel/media/carlegid.svg";
// A throwaway self-signed certificate (public part only), standing for CarlEgid's local authority
const TEST_AUTHORITY = "-----BEGIN CERTIFICATE-----\nMIIBkzCCATmgAwIBAgIUN4yCsO64pj96UfVfPxj+I7eeCrwwCgYIKoZIzj0EAwIw\nHzEdMBsGA1UEAwwUVGVzdCBsb2NhbCBhdXRob3JpdHkwHhcNMjYxMTIxMjEwMDMy\nWhcNMzYxMTE4MjEwMDMyWjAfMR0wGwYDVQQDDBRUZXN0IGxvY2FsIGF1dGhvcml0\neTBZMBMGByqGSM49AgEGCCqGSM49AwEHA0IABN2TTaa7gcFj/3JDaI5pvQ5eFBdc\nGmzX3tAK+VEMKMZN5hOoFeqkQCjDH/oEIpWqRUdEye7OZOLkp+KPemq25LqjUzBR\nMB0GA1UdDgQWBBS8LwMvHekkSJy+++iq73/xzhg3yzAfBgNVHSMEGDAWgBS8LwMv\nHekkSJy+++iq73/xzhg3yzAPBgNVHRMBAf8EBTADAQH/MAoGCCqGSM49BAMCA0gA\nMEUCIACzKjN4b3JcdmwoikuAvnQhrOROlaljD7El8mm6uzFhAiEA1umMhAli5iuA\nPFlATUFs8fIoqYMcnF2GULted9JThnA=\n-----END CERTIFICATE-----\n";

function load() {
  const fake = createFakeVscode({ language: "en" });
  return { fake, companion: withFakeVscode(fake.vscode, () => require("../src/companion")) };
}

test("his face in the chat opens his companion window, by click and by keyboard", () => {
  const chat = loadWebview({ face: FACE });
  chat.post({ type: "event", event: { type: "token", text: "Hello" } });
  const face = chat.log.querySelector(".assistant-avatar");
  assert.equal(face.getAttribute("role"), "button");
  assert.ok(face.title && face.getAttribute("aria-label") === face.title);
  face.click();
  const keys = ["Enter", " ", "a"].map((key) => ({ key, preventDefault() {} }));
  for (const event of keys) face.listeners.keydown.forEach((handler) => handler(event));
  const asked = JSON.parse(JSON.stringify(chat.posted.filter((m) => m.type === "command")));   // from the webview realm
  assert.deepEqual(asked, [{ type: "command", name: "companion" }, { type: "command", name: "companion" },
    { type: "command", name: "companion" }]);
});

test("a Chromium browser per system, the setting first, else the default browser", () => {
  const { companion } = load();
  const linux = companion.browserCandidates("linux", { PATH: "/usr/bin:/snap/bin" });
  assert.equal(linux[0], "/usr/bin/google-chrome");
  assert.ok(linux.includes("/snap/bin/chromium"));
  assert.ok(companion.browserCandidates("darwin", {})[0].endsWith("Google Chrome.app/Contents/MacOS/Google Chrome"));
  const windows = companion.browserCandidates("win32", { PROGRAMFILES: "C:\\Program Files" });
  assert.ok(windows.includes("C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe"));
  const there = new Set(["/snap/bin/chromium", "/opt/edge"]);
  assert.equal(companion.chooseBrowser("", linux, (file) => there.has(file)), "/snap/bin/chromium");
  assert.equal(companion.chooseBrowser("/opt/edge", linux, (file) => there.has(file)), "/opt/edge");
  assert.equal(companion.chooseBrowser("/missing", linux, (file) => there.has(file)), "");
  assert.equal(companion.chooseBrowser("", linux, () => false), "");
  const preferred = companion.defaultFirst(linux, "chromium.desktop\n");             // the system's default browser
  assert.deepEqual(preferred.slice(0, 2), ["/usr/bin/chromium", "/snap/bin/chromium"]);
  assert.equal(preferred.length, linux.length);
  assert.deepEqual(companion.defaultFirst(linux, ""), linux);
  const url = companion.companionUrl("https://127.0.0.1:8781/", "it");
  assert.equal(url, "https://127.0.0.1:8781/companion.html?lang=it");
  assert.equal(companion.companionUrl("https://127.0.0.1:8781", "it", "c0de_C0DE-c0de_C0DE"),
    "https://127.0.0.1:8781/companion.html?lang=it#local_code=c0de_C0DE-c0de_C0DE");      // SEC-16b: after "#", as the launchers
  assert.deepEqual(companion.companionArgs(url), [`--app=${url}`, "--window-size=320,440"]);
});

test("opening: an app window when a browser is found, else the default browser", async () => {
  const { fake, companion } = load();
  const opened = [];
  fake.vscode.env.openExternal = (uri) => { opened.push(String(uri)); return Promise.resolve(true); };
  fake.vscode.Uri = { parse: (value) => value };
  let relayOpened = 0;
  const app = { language: "it", locator: { detect: async () => "https://127.0.0.1:8780" },
    interfaceUrl: () => "https://127.0.0.1:8781", localSignInCode: async () => null, companionRelay: { opened: () => { relayOpened += 1; } } };
  const spawned = [];
  const spawn = (file, args, options) => {
    spawned.push({ file, args, options });
    return { on() {}, unref() {} };
  };
  const first = await withFakeVscode(fake.vscode, () => companion.openCompanion(app, { spawn,
    exists: (file) => file === "/usr/bin/google-chrome", defaultBrowser: () => "firefox.desktop", env: {} }));   // no X server
  assert.equal(first, "app");
  assert.equal(spawned[0].file, "/usr/bin/google-chrome");
  assert.equal(spawned[0].args[0], "--app=https://127.0.0.1:8781/companion.html?lang=it");
  assert.equal(spawned[0].options.detached, true);
  const second = await withFakeVscode(fake.vscode, () => companion.openCompanion(app, { spawn, exists: () => false, defaultBrowser: () => "", env: {} }));
  assert.equal(second, "browser");
  assert.deepEqual(opened, ["https://127.0.0.1:8781/companion.html?lang=it"]);
  assert.equal(relayOpened, 2);
});

function relayWith(listening) {
  const { companion } = load();
  const sent = [];
  const app = { client: { request: async (route, options) => {
    sent.push({ route, events: options.body.events });
    return { listening: typeof listening === "function" ? listening(sent.length) : listening };
  } } };
  return { relay: new companion.CompanionRelay(app, { sendMs: 5 }), sent };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

test("no window open: one request for the turn, nothing else is sent", async () => {
  const { relay, sent } = relayWith(0);
  const session = {};
  relay.observe("turnStart", {}, session);
  await settle();
  relay.observe("event", { type: "token", text: "Hello there." }, session);
  relay.observe("event", { type: "message_end" }, session);
  relay.observe("turnEnd", { ok: true }, session);
  await settle();
  assert.deepEqual(sent, [{ route: "/api/companion-feed/say", events: [{ kind: "start" }] }]);
});

test("a window open: the turn's text in ordered batches, each panel's turn its own", async () => {
  const { relay, sent } = relayWith(1);
  const panel = {}, other = {};
  relay.observe("turnStart", {}, panel);
  relay.observe("event", { type: "token", text: "Good " }, panel);
  relay.observe("event", { type: "token", text: "morning." }, panel);
  relay.observe("event", { type: "activity", phase: "writing" }, panel);       // not text: ignored
  await settle();
  relay.observe("event", { type: "message_withdrawn", id: "m1" }, panel);
  relay.observe("event", { type: "token", text: "Hello." }, panel);
  relay.observe("event", { type: "message_end" }, panel);
  relay.observe("event", { type: "token", text: "Not a turn of this relay" }, other);   // no turn started there
  relay.observe("turnEnd", { ok: true }, panel);
  await settle();
  const events = sent.flatMap((call) => call.events);
  assert.deepEqual(events, [{ kind: "start" }, { kind: "text", text: "Good morning." }, { kind: "withdraw" },
    { kind: "text", text: "Hello." }, { kind: "flush" }, { kind: "end" }]);
  assert.ok(sent.every((call) => call.route === "/api/companion-feed/say"));
});

test("opened during a turn: the rest of that turn reaches the window once it listens", async () => {
  const { relay, sent } = relayWith((count) => (count >= 3 ? 1 : 0));
  const session = {};
  relay.observe("turnStart", {}, session);
  await settle();
  relay.opened();                                              // the face clicked while he answers
  relay.observe("event", { type: "token", text: "Too early." }, session);    // the page is still starting
  await settle();
  relay.observe("event", { type: "token", text: "Now heard." }, session);
  await settle();
  relay.observe("event", { type: "token", text: " And this." }, session);
  relay.observe("turnEnd", { ok: true }, session);
  await settle();
  const events = sent.map((call) => call.events);
  assert.deepEqual(events.at(-1), [{ kind: "text", text: " And this." }, { kind: "end" }]);
  assert.ok(events.some((batch) => batch.some((event) => event.text === "Now heard.")));
});

test("an engine that refuses (not the owner, older engine): the turn is not relayed further", async () => {
  const { companion } = load();
  const sent = [];
  const app = { client: { request: async () => { sent.push(1); throw Object.assign(new Error("forbidden"), { status: 403 }); } } };
  const relay = new companion.CompanionRelay(app, { sendMs: 5 });
  const session = {};
  relay.observe("turnStart", {}, session);
  await settle();
  relay.observe("event", { type: "token", text: "Hello." }, session);
  relay.observe("turnEnd", { ok: true }, session);
  await settle();
  assert.equal(sent.length, 1);
});

test("the extension registers the command and the panel forwards only its own commands", () => {
  const manifest = require(path.join(__dirname, "..", "package.json"));
  assert.ok(manifest.contributes.commands.some((c) => c.command === "carlegid.openCompanion"));
  assert.equal(manifest.contributes.configuration.properties["carlegid.companionBrowser"].default, "");
  const source = require("fs").readFileSync(path.join(__dirname, "..", "src", "chat_panel.js"), "utf8");
  assert.match(source, /companion: "carlegid\.openCompanion"/);
  assert.match(source, /Object\.hasOwn\(OWN_COMMANDS, message\.name\)/);
});


test("with an X server: ONE own window kept on top, clicked again the same one comes forward", async () => {
  const { fake, companion } = load();
  const windowing = withFakeVscode(fake.vscode, () => require("../src/companion_window"));
  const pem = TEST_AUTHORITY;
  assert.match(windowing.authorityKeyHash(pem), /^[A-Za-z0-9+/]{43}=$/);
  assert.equal(windowing.authorityKeyHash("not a certificate"), "");
  assert.equal(windowing.onTopPossible("linux", { DISPLAY: ":0" }), true);
  assert.equal(windowing.onTopPossible("linux", {}), false);
  assert.equal(windowing.onTopPossible("darwin", { DISPLAY: ":0" }), false);
  assert.equal(windowing.withOnTop("https://h/companion.html?lang=en"), "https://h/companion.html?lang=en&ontop=1");
  assert.equal(windowing.withOnTop("https://h/companion.html?lang=en#local_code=abc"), "https://h/companion.html?lang=en&ontop=1#local_code=abc");
  const os = require("os");
  const storage = require("fs").mkdtempSync(path.join(os.tmpdir(), "companion-"));
  let open = false;
  const calls = [];
  const run = (program, args, options, done) => {               // lib/keep_on_top.py
    calls.push(args.slice(2).join(" "));
    const raiseOnly = args.includes("--raise-only");
    setImmediate(() => done(raiseOnly && !open ? Object.assign(new Error("none"), { code: 3 }) : null));
    if (!raiseOnly) open = true;
  };
  const spawned = [];
  const spawn = (file, args) => { spawned.push(args); return { on() {}, unref() {} }; };
  let code = null;                                              // SEC-16b: app.localSignInCode (null: proof not asked)
  const app = { language: "en", locator: { detect: async () => "" }, interfaceUrl: () => "https://127.0.0.1:8781",
    localSignInCode: async () => code, context: { globalStorageUri: { fsPath: storage }, globalState: { get: () => pem } } };
  let listening = 0;
  const asks = { start: () => { listening += 1; } };
  const options = { spawn, run, asks, exists: (file) => file === "/usr/bin/google-chrome", defaultBrowser: () => "",
    platform: "linux", env: { DISPLAY: ":0", PATH: "/usr/bin" } };
  const first = await withFakeVscode(fake.vscode, () => companion.openCompanion(app, options));
  assert.equal(first, "ontop");
  const args = spawned[0];
  assert.ok(args.includes("--ozone-platform=x11") && args.includes("--class=carlegid-companion"));
  assert.ok(args.some((arg) => arg.startsWith("--user-data-dir=") && arg.includes(path.join(storage, "companion-browser"))));
  assert.ok(args.some((arg) => arg.startsWith("--ignore-certificate-errors-spki-list=")));
  assert.ok(args.includes("--app=https://127.0.0.1:8781/companion.html?lang=en&ontop=1"));
  const second = await withFakeVscode(fake.vscode, () => companion.openCompanion(app, options));
  assert.equal(second, "raised");
  assert.equal(spawned.length, 1, "never a second window");
  assert.deepEqual(calls, ["--class carlegid-companion --raise-only", "--class carlegid-companion --wait 20",
    "--class carlegid-companion --raise-only"]);
  assert.equal(listening, 2);
  open = false;                                                 // closed; the proof asked now: its own profile gets a code
  code = "c0de_C0DE-c0de_C0DE";
  assert.equal(await withFakeVscode(fake.vscode, () => companion.openCompanion(app, options)), "ontop");
  assert.ok(spawned[1].includes("--app=https://127.0.0.1:8781/companion.html?lang=en&ontop=1#local_code=c0de_C0DE-c0de_C0DE"));
});

test("his spoken requests: sent as messages until no companion window has been open for a while", async () => {
  const { CompanionAsks } = require("../src/companion_asks");
  const { Readable } = require("stream");
  const asked = [];
  let streams = 0;
  const body = (lines) => Readable.toWeb(Readable.from(lines.map((line) => Buffer.from(`data: ${JSON.stringify(line)}\n\n`))));
  const app = { client: { raw: async () => {
    streams += 1;
    return { body: body(streams === 1 ? [{ windows: 1 }, { ask: "run the tests" }, { windows: 0 }] : [{ windows: 0 }]) };
  } } };
  const listener = new CompanionAsks(app, (text) => asked.push(text), { idleMs: 0, retryMs: [5] });
  listener.start();
  await new Promise((resolve) => setTimeout(resolve, 80));
  assert.deepEqual(asked, ["run the tests"]);
  assert.equal(listener.running, false, "no window open any more: it stopped listening");
  const refused = new CompanionAsks({ client: { raw: async () => { throw Object.assign(new Error("no"), { status: 403 }); } } },
    () => {}, { retryMs: [5] });
  refused.start();
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(refused.running, false, "not the owner: never asked again");
});
