/**
 * CarlEgid's companion window kept over every other window, ONE window (the owner, 2026-11-21: "la finestra non resta
 * in primo piano", "escono due finestre"). Measured on this laptop (GNOME Shell 50, Wayland, Chrome 158 native on
 * Wayland): a Wayland window cannot ask to stay above, and a Document Picture-in-Picture window is a second window; an
 * X11 window (XWayland) can: mutter applied _NET_WM_STATE_ABOVE to a Chrome app window started with
 * --ozone-platform=x11 --class=carlegid-companion, its size as asked.
 *
 * So on Linux with an X server (DISPLAY, XWayland included) the window is a Chrome-family app window in a browser
 * process of its own (its own profile under the extension's storage: a running browser would otherwise take the
 * window over on Wayland), drawn through X11, and lib/keep_on_top.py (python3, standard library) asks the window manager
 * to keep it above and brings it forward; clicking the face again brings the same window forward, never a second one.
 * The page is told (?ontop=1) and offers no float button. Its profile trusts only CarlEgid's own certificate authority
 * (the one the extension pinned, by its key: --ignore-certificate-errors-spki-list), and it is the owner at this
 * computer (nobody signed in in that profile: the engine's rule for this computer; with server.local_owner_proof on,
 * through the one-time code in its address, companion.js).
 *
 * Pure helpers (tested with `node --test`): onTopPossible(), ownWindowArgs(), authorityKeyHash(), withOnTop().
 */

"use strict";

const childProcess = require("child_process");
const crypto = require("crypto");
const fs = require("fs");
const os = require("os");
const path = require("path");

const WINDOW_CLASS = "carlegid-companion";
const KEEPER = path.join(__dirname, "..", "lib", "keep_on_top.py");

/** An X server is reachable (X11, or XWayland under a Wayland session): the window can be kept above. */
function onTopPossible(platform = process.platform, env = process.env) {
  return platform === "linux" && Boolean(String(env.DISPLAY || "").trim());
}

/** The base64 SHA-256 of the authority's public key (SPKI): what Chrome's SPKI list takes; "" when unreadable. */
function authorityKeyHash(pem) {
  try {
    const key = new crypto.X509Certificate(String(pem || "")).publicKey.export({ type: "spki", format: "der" });
    return crypto.createHash("sha256").update(key).digest("base64");
  } catch (_) {
    return "";
  }
}

function ownWindowArgs(url, profile, { width, height }, keyHash = "") {
  return [`--user-data-dir=${profile}`, "--ozone-platform=x11", `--class=${WINDOW_CLASS}`, "--no-first-run",
    "--no-default-browser-check", "--autoplay-policy=no-user-gesture-required",
    ...(keyHash ? [`--ignore-certificate-errors-spki-list=${keyHash}`] : []),
    `--app=${url}`, `--window-size=${width},${height}`];
}

function profileDir(context) {
  const base = context && context.globalStorageUri && context.globalStorageUri.fsPath
    ? context.globalStorageUri.fsPath : path.join(os.homedir(), ".cache", "carlegid-vscode");
  const dir = path.join(base, "companion-browser");
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

/** lib/keep_on_top.py: 0 done, 3 no such window, anything else: not possible here (no python3, no X server). */
function keeper(args, { run = childProcess.execFile, timeoutMs = 25000 } = {}) {
  return new Promise((resolve) => {
    try {
      run("python3", ["-I", KEEPER, "--class", WINDOW_CLASS, ...args], { timeout: timeoutMs },
        (error) => resolve(error ? (typeof error.code === "number" ? error.code : 2) : 0));
    } catch (_) {
      resolve(2);
    }
  });
}

/** The page told it is kept on top (?ontop=1), before the "#" of a sign-in code (companion.js companionUrl). */
function withOnTop(url) {
  const at = url.indexOf("#");
  return at < 0 ? `${url}&ontop=1` : `${url.slice(0, at)}&ontop=1${url.slice(at)}`;
}

/**
 * Opens (or brings forward) his own on-top window: "raised" (it was open), "ontop" (opened and kept above), "opened"
 * (opened, the window manager not asked: no python3) or "" (could not start: the caller falls back).
 */
async function openOwnWindow(app, browser, url, size, { spawn = childProcess.spawn, run, pinned } = {}) {
  if (await keeper(["--raise-only"], { run }) === 0) return "raised";
  const authority = pinned !== undefined ? pinned
    : (app.context && app.context.globalState ? app.context.globalState.get("carlegid.localAuthority") : "");
  let child;
  try {
    child = spawn(browser, ownWindowArgs(withOnTop(url), profileDir(app.context), size, authorityKeyHash(authority)),
      { detached: true, stdio: "ignore" });
    child.unref();
  } catch (_) {
    return "";
  }
  const failed = new Promise((resolve) => child.on("error", () => resolve("")));
  const kept = keeper(["--wait", "20"], { run }).then((code) => (code === 0 ? "ontop" : "opened"));
  return Promise.race([failed, kept]);
}

module.exports = { WINDOW_CLASS, authorityKeyHash, keeper, onTopPossible, openOwnWindow, ownWindowArgs, withOnTop };
