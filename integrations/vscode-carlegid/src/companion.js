/**
 * CarlEgid's companion window (the owner, 2026-11-21): a click on his face in the chat opens his animated photograph
 * with his voice, a small window of its own over VS Code, and while it is open his answers here are read aloud.
 *
 *  - openCompanion(app): the interface's page companion.html (owner only, interface/js/components/
 *    carlegid_companion.js) in a small app window of a Chromium browser (Chrome, Chromium, Edge, Brave: --app, its
 *    size and place), else the default browser; carlegid.companionBrowser names one by hand. The page floats over
 *    every window from its first click (Document Picture-in-Picture: always on top, the system moves it)
 *  - CompanionRelay: the text of every CarlEgid turn of this window's panels to the engine (POST
 *    /api/companion-feed/say, engine/integrations/companion_feed.py), in small ordered batches. One request per turn
 *    while no companion window listens (its answer says 0: the rest of the turn is not sent)
 *
 * browserCandidates() / defaultFirst() / chooseBrowser() / companionArgs() are pure (tested with `node --test`).
 */

"use strict";

const childProcess = require("child_process");
const fs = require("fs");
const path = require("path");
const vscode = require("vscode");
const { onTopPossible, openOwnWindow } = require("./companion_window");

const WINDOW = { width: 320, height: 440 };
const SEND_MS = 250;                     // the pieces of an answer go out together at most this often
const OPEN_GRACE_MS = 20000;             // just opened: a window still starting may not listen yet (asked again)

/** Chromium browsers that open a page as an app window (--app), in the order tried on this system. */
function browserCandidates(platform = process.platform, env = process.env) {
  if (platform === "darwin") {
    return ["Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser"]
      .map((name) => `/Applications/${name}.app/Contents/MacOS/${name}`);
  }
  if (platform === "win32") {
    const roots = [env.PROGRAMFILES, env["PROGRAMFILES(X86)"], env.LOCALAPPDATA].filter(Boolean);
    const apps = ["Google\\Chrome\\Application\\chrome.exe", "Chromium\\Application\\chrome.exe",
      "Microsoft\\Edge\\Application\\msedge.exe", "BraveSoftware\\Brave-Browser\\Application\\brave.exe"];
    return roots.flatMap((root) => apps.map((app) => path.win32.join(root, app)));
  }
  const dirs = String(env.PATH || "/usr/bin:/usr/local/bin:/snap/bin").split(":").filter(Boolean);
  const names = ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge",
    "microsoft-edge-stable", "brave-browser"];
  return names.flatMap((name) => dirs.map((dir) => path.posix.join(dir, name)));
}

/** Linux: the system's default browser first when it is one of them (xdg-settings: "google-chrome.desktop"), so the
 *  window opens where the owner is signed in to CarlEgid and its certificate is trusted. */
function defaultFirst(candidates, desktop) {
  const name = String(desktop || "").trim().replace(/\.desktop$/, "").toLowerCase();
  if (!name) return candidates;
  const isDefault = (file) => path.basename(file).toLowerCase().startsWith(name);
  return [...candidates.filter(isDefault), ...candidates.filter((file) => !isDefault(file))];
}

function systemDefault(platform = process.platform) {
  if (platform !== "linux") return "";
  try {
    return childProcess.execFileSync("xdg-settings", ["get", "default-web-browser"], { timeout: 1500, encoding: "utf8" });
  } catch (_) {
    return "";
  }
}

/** The browser to use: the setting when it exists, else the first candidate found; "" = the default browser. */
function chooseBrowser(setting, candidates, exists = (file) => fs.existsSync(file)) {
  const chosen = String(setting || "").trim();
  if (chosen) return exists(chosen) ? chosen : "";
  return candidates.find((file) => exists(file)) || "";
}

/**
 * The page's address (the extension's language passed on; with server.local_owner_proof on, the one-time code of
 * app.localSignInCode after "#", as the launchers do: the page trades it, interface/js/companion_page.js) and the app
 * window's arguments (the system places it).
 */
function companionUrl(interfaceBase, language, code = null) {
  const page = `${String(interfaceBase).replace(/\/+$/, "")}/companion.html?lang=${encodeURIComponent(language || "en")}`;
  return code ? `${page}#local_code=${code}` : page;
}

function companionArgs(url) {
  return [`--app=${url}`, `--window-size=${WINDOW.width},${WINDOW.height}`];
}

/**
 * Opens his window: on Linux with an X server his own app window kept over the others (companion_window.js, ONE
 * window: clicked again, the same one comes forward); elsewhere an app window of a Chromium browser, else the default
 * browser (the page works there too, its float button keeps him on top). His spoken requests are listened to from now
 * on (`asks`, companion_asks.js).
 */
async function openCompanion(app, { spawn = childProcess.spawn, exists, defaultBrowser = systemDefault, asks = null,
  run, pinned, platform = process.platform, env = process.env } = {}) {
  await app.locator.detect().catch(() => {});
  const url = companionUrl(app.interfaceUrl(""), app.language, await app.localSignInCode());   // SEC-16b: its own profile too
  const setting = vscode.workspace.getConfiguration("carlegid").get("companionBrowser");
  const browser = chooseBrowser(setting, defaultFirst(browserCandidates(), setting ? "" : defaultBrowser()), exists);
  app.companionRelay?.opened();
  if (asks) asks.start();
  if (browser && onTopPossible(platform, env)) {
    const opened = await openOwnWindow(app, browser, url, WINDOW, { spawn, run, pinned });
    if (opened) return opened;
  }
  if (browser) {
    try {
      const child = spawn(browser, companionArgs(url), { detached: true, stdio: "ignore" });
      child.on("error", () => vscode.env.openExternal(vscode.Uri.parse(url)));
      child.unref();
      return "app";
    } catch (_) { /* not started: the default browser below */ }
  }
  await vscode.env.openExternal(vscode.Uri.parse(url));
  return "browser";
}

/**
 * The text of each turn to the companion windows, in order. Every session (the workspace's panel and the separate
 * ones) relays its own turns: their events arrive through observe(name, payload, session) from CarlEgidApp.emit.
 */
class CompanionRelay {
  constructor(app, { sendMs = SEND_MS } = {}) {
    this.app = app;
    this.sendMs = sendMs;
    this.turns = new WeakMap();          // session -> {listening: null | boolean, pending, chain, timer}
  }

  /** His window was just opened here: the turn in progress is relayed from now on (once the page listens). */
  opened() {
    this.openedAt = Date.now();
  }

  /** Nobody listens to this turn, and no window was opened here a moment ago. */
  silent(turn) {
    return turn.listening === false && Date.now() - (this.openedAt || 0) > OPEN_GRACE_MS;
  }

  observe(name, payload, session) {
    if (name === "turnStart") return this.begin(session);
    const turn = this.turns.get(session);
    if (!turn) return undefined;
    if (name === "event") return this.onEvent(turn, payload || {});
    if (name === "turnEnd") {
      this.queue(turn, { kind: "end" });
      this.send(turn);
      this.turns.delete(session);
    }
    return undefined;
  }

  begin(session) {
    const turn = { listening: null, pending: [{ kind: "start" }], chain: Promise.resolve(), timer: null };
    this.turns.set(session, turn);
    this.send(turn);                     // asks at once whether a window listens
  }

  onEvent(turn, event) {
    if (event.type === "token" && event.text) this.queue(turn, { kind: "text", text: String(event.text) });
    else if (event.type === "message_withdrawn") this.queue(turn, { kind: "withdraw" });
    else if (event.type === "message_end") this.queue(turn, { kind: "flush" });
    else return;
    if (!turn.timer) turn.timer = setTimeout(() => this.send(turn), this.sendMs);
  }

  queue(turn, event) {
    if (this.silent(turn)) return;                        // nobody listens: nothing kept
    const last = turn.pending[turn.pending.length - 1];
    if (event.kind === "text" && last && last.kind === "text") last.text += event.text;   // one piece per batch
    else turn.pending.push(event);
  }

  /** The pending events in one request, after the previous one (their order kept); a 0 answer ends the turn's relay. */
  send(turn) {
    clearTimeout(turn.timer);
    turn.timer = null;
    if (this.silent(turn) || !turn.pending.length) return turn.chain;
    const events = turn.pending.splice(0);
    turn.chain = turn.chain.then(async () => {
      if (this.silent(turn)) return;
      try {
        const reply = await this.app.client.request("/api/companion-feed/say", { method: "POST", body: { events } });
        turn.listening = Boolean(reply && reply.listening > 0);
      } catch (_) {
        turn.listening = false;                           // not the owner, an older engine, the engine away
      }
      if (!turn.listening) turn.pending.length = 0;
    });
    return turn.chain;
  }
}

module.exports = { CompanionRelay, browserCandidates, chooseBrowser, companionArgs, companionUrl, defaultFirst, openCompanion };
