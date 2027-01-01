// @ts-check
/**
 * Settings > Security (SR26-38, the owner's only): one status of what protects the data on this computer, read now by
 * the engine (engine/maintenance/security_status.py), never a secret value. Each line keeps apart OK, off, not
 * available here, unknown and failed, says why in plain words and, where there is one, how to fix it. The problems
 * come first. Loaded with its translations (i18n/pages/security) and its stylesheet (css/security_status.css) when
 * Settings opens: nothing at start-up.
 *
 *   GET  /api/system/security                    the lines
 *   POST /api/system/security/sandbox-test       the sandbox's self-test now: its line
 *   POST /api/system/security/private-files      {token}: the previewed fix (after the owner confirms it)
 *   POST /api/system/security/audit-checkpoint   {accept: true}: the audit log as it is now becomes its checkpoint
 *
 *  renderSecurityStatus(place, client)   fills `place` (mounted by settings_panel.js for the owner)
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { formatTime } from "../utils/dates.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BASE = "/api/system/security";
const STYLE_ID = "security-status-style";
const ORDER = ["failed", "unknown", "unavailable", "off", "ok"];
const STATE_WORD = { ok: mark("OK"), off: mark("off"), unavailable: mark("not available here"), unknown: mark("unknown"),
  failed: mark("failed") };
const STATE_ICON = { ok: "✓", off: "○", unavailable: "–", unknown: "?", failed: "✕" };
const TITLES = {
  sandbox: mark("Sandbox, as it really runs"), local_proof: mark("Local owner proof"),
  seal: mark("Saved credentials"), backups: mark("Backups"), disk: mark("Disk encryption"),
  private_files: mark("Private files"), signature: mark("Release signature"), web: mark("WEB button"),
  trap: mark("Network trap"), audit: mark("Audit log"),
};
const CHECKS = [["network", mark("No network inside")], ["resolver", mark("Resolver sockets hidden")],
  ["ipc", mark("Host sockets hidden")], ["abstract", mark("Host abstract sockets unreachable")],
  ["seccomp", mark("Seccomp filter loaded")], ["home", mark("HOME hidden")]];
const CHECK_ICON = { pass: "✓", fail: "✕", unknown: "?", off: "○" };
const FINDINGS = {
  older_copy: mark("The log is an older copy than its checkpoint of {when}: the actions recorded after it are gone."),
  cut_tail: mark("The last lines of the chain were cut after its checkpoint of {when}."),
  rewritten: mark("The chain was rewritten after its checkpoint of {when}."),
  checkpoint_altered: mark("The checkpoint file was changed: it no longer opens with its key."),
};

/** @param {number | null | undefined} seconds */
const when = (seconds) => (seconds ? formatTime(new Date(Number(seconds) * 1000).toISOString()) : "?");

function loadStyle() {
  if (document.getElementById(STYLE_ID)) return;
  document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/security_status.css" }));
}

/** The state as a pill: an icon (hidden from screen readers) and a word. @param {string} state */
const pill = (state) => el("span.security-pill", { "data-state": state }, [
  el("span", { "aria-hidden": "true", text: STATE_ICON[state] || "?" }), el("span", { text: t(STATE_WORD[state] || STATE_WORD.unknown) })]);

/** The sandbox line: what the test found, the four checks, configured / available. @param {any} line */
function sandboxText(line) {
  const data = line.data || {};
  const result = data.result || {};
  if (line.state === "ok") return t("Tested {when}: no network inside, resolver sockets and HOME hidden, seccomp filter loaded ({ms} ms).", { when: when(result.checked_at), ms: result.duration_ms ?? "?" });
  if (line.state === "failed") return t("Degraded: a protection does not hold here (see the checks).");
  if (line.state === "off") return t("The sandbox is off (agent.sandbox: off): the agent's code runs without isolation.");
  if (line.state === "unavailable") return line.reason === "backend_refused"
    ? t("The container sandbox is selected but not ready (no Podman / Docker, or its image is not downloaded yet): the agent's commands are refused until it is.")
    : t("No isolation on this computer: the agent's code runs with resource limits only.");
  if (line.reason === "not_run") return t("Not tested yet: run the test.");
  if (line.reason === "stale") return t("The sandbox settings changed since the last test, or the test is old: run it again.");
  return t("The test could not run or read its result ({reason}).", { reason: line.reason || result.reason || "?" });
}

/** @param {any} line */
function sandboxChecks(line) {
  const data = line.data || {};
  const checks = (data.result || {}).checks || {};
  const configured = data.configured || {};
  const rows = Object.keys(checks).length ? el("ul.security-checks", { "aria-label": t("Checks") }, CHECKS.map(([key, label]) => {
    const check = checks[key] || { state: "unknown", detail: "" };
    return el("li.security-check", { "data-state": check.state, title: String(check.detail || "") }, [
      el("span", { "aria-hidden": "true", text: CHECK_ICON[check.state] || "?" }), el("span", { text: t(label) })]);
  })) : null;
  const facts = el("p.security-facts.muted", { text: t("Configured: profile {profile}, seccomp {seccomp}. Available: bubblewrap {bubblewrap}.", {
    profile: configured.profile || "?", seccomp: configured.seccomp ? t("on") : t("off"),
    bubblewrap: (data.available || {}).namespaces ? t("on") : t("off") }) });
  return [rows, facts];
}

/** [text, fix] of every other line. @param {any} line @returns {[string, string]} */
function explain(line) {
  const data = line.data || {};
  switch (line.id) {
    case "local_proof":
      if (line.state === "ok") return [t("On: a request from this computer is the owner only with the local key or a local session."), ""];
      if (line.state === "failed") return [t("On, but the local key is missing."), t("Restart CarlEgid: it makes the key at start.")];
      return [line.reason === "auto_off" ? t("Off by design: only this computer can reach CarlEgid. It turns on by itself with network access or a trusted proxy.")
        : t("Off (server.local_owner_proof: off): every program of this computer acts as the owner."), ""];
    case "seal":
      if (line.state === "failed") return [t("{count} sealed credentials, but the key {path} is missing: they cannot be opened.", { count: data.sealed_files, path: data.key_path }), t("Put the key file back where it was.")];
      if (line.state === "ok") return [t("On: the saved credentials are encrypted with the key {path}. Keep a copy of that file.", { path: data.key_path }), ""];
      return [t("Off: the saved credentials are files readable only by you, in clear."), t("Turn it on in Settings > Backups and keep a copy of the key {path}: without it they cannot be read.", { path: data.key_path })];
    case "backups":
      if (line.state === "ok") return [data.source === "env" ? t("Encrypted: the passphrase comes from the environment variable {name}.", { name: data.env_var })
        : t("Encrypted: the passphrase comes from the file {path}.", { path: data.file }), ""];
      if (line.state === "failed") return [t("Encryption is on but no passphrase is configured: set the environment variable {variable} or the passphrase file", { variable: data.env_var }), ""];
      return [t("Not encrypted: a copy of your chats and settings in clear"), t("Write a passphrase in a file only you can read, outside the data folder (e.g. ~/.config/carlegid/backup.key, chmod 600), then set backup.encrypt: true and backup.passphrase_file in config/settings.local.yaml (or use the environment variable {name}).", { name: data.env_var })];
    case "disk":
      if (line.state === "ok") return [t("The data folder is on an encrypted volume ({method}).", { method: data.method || "?" }), ""];
      if (line.state === "off") return [t("The data folder is not on an encrypted volume ({device}): chats, memories, indexes and attachments can be read from the disk.", { device: data.device || "?" }), t("Turn on full-disk encryption (LUKS on Linux, FileVault on macOS, BitLocker on Windows): CarlEgid does not encrypt its database itself.")];
      return [t("It cannot be told whether the data folder is on an encrypted volume ({reason}).", { reason: line.reason || "?" }), t("Turn on full-disk encryption (LUKS on Linux, FileVault on macOS, BitLocker on Windows): CarlEgid does not encrypt its database itself.")];
    case "private_files":
      if (line.state === "unavailable") return [t("Not checked on this system: look at the folder's sharing in its properties."), ""];
      if (line.state === "failed") return [t("Readable by other users of this computer:"), ""];
      return [line.reason === "covered" ? t("Readable by you only: the data folder is yours alone, so the {count} entries inside it with wider modes are covered.", { count: data.entries_open })
        : t("Readable by you only"), ""];
    case "signature":
      if (line.state === "ok") return [t("The installed version is signed by a release key ({fingerprint}).", { fingerprint: data.fingerprint || "?" }), ""];
      if (line.state === "off") return [t("Not checked: config/allowed_signers lists no release key yet, so updates are installed without a signature check (docs/UPDATES.md, Signed releases)"), ""];
      if (line.state === "failed") return [t("The installed version is not signed by a listed release key ({reason}).", { reason: line.reason }), ""];
      return [t("The signature could not be checked: it needs git 2.34 or newer and ssh-keygen."), ""];
    case "web":
      return [data.blocked ? t("Red: the Internet is blocked for your CarlEgid.") : t("Not pressed: your CarlEgid may use the Internet. Press the WEB button to block it."), ""];
    case "trap":
      if (line.state === "ok") return [t("Ready: while WEB is red, the programs your work starts run in a trap with no way out, and every attempt is recorded."), ""];
      if (line.state === "unavailable") return [t("Not available here (unshare, ip or a nested bubblewrap is missing): while WEB is red those programs are refused instead."), ""];
      return [t("Not set up in this engine."), ""];
    case "audit": {
      if (line.state === "unknown") return [t("Not verified: {error}", { error: line.reason || "?" }), ""];
      const unchained = data.unchained ? t("{count} older actions, written before the chain began, are not covered.", { count: data.unchained }) : "";
      if (FINDINGS[line.reason]) return [t(FINDINGS[line.reason], { when: when((data.checkpoint || {}).written_at) }), t("If you restored a backup on purpose, accept the log as it is now.")];
      if (line.state === "failed") return [t("Altered after it was written: {problems}", { problems: (data.problems || []).join("; ") }), unchained];
      return [t("{count} actions chained and verified; the checkpoint outside the data folder is up to date.", { count: data.lines || 0 }), unchained];
    }
    default:
      return ["", ""];
  }
}

/** The preview of the private files' fix, applied only on the owner's confirmation. @param {any} line @param {any} client @param {() => void} refresh */
function previewFix(line, client, refresh) {
  const changes = (line.data || {}).changes || [];
  const { close, body, footer, dialog } = openDialog(/** @type {any} */ ({ title: t("Make the files private") }));
  dialog.classList.add("confirm-dialog");
  body.append(el("p", { text: t("Only these modes change, never what is inside the folders:") }),
    el("ul.security-preview", {}, changes.map((change) => el("li", {}, [el("code", { text: change.path }),
      el("span.security-modes", { text: ` ${change.mode} → ${change.target}` })]))),
    el("p.muted", { text: t("To undo, run:") }), el("pre.security-rollback", { text: changes.map((change) => change.rollback).join("\n") }));
  footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }),
    el("button.button.primary", { text: t("Make private"), onclick: async () => {
      close();
      try {
        const done = await client.request(`${BASE}/private-files`, { method: "POST", body: { token: line.data.token } });
        showToast(t("Made private: {count}", { count: done.changed.length }), done.failed.length ? { error: true } : undefined);
      } catch (error) { showToast(error.message, { error: true }); }
      refresh();
    } }));
}

/** @param {any} line @param {any} client @param {() => void} refresh @param {(line: any) => void} replace */
function actions(line, client, refresh, replace) {
  const buttons = [];
  if (line.id === "sandbox" && line.state !== "off") {
    const run = el("button.button", { text: t("Run the test now"), onclick: async () => {
      run.disabled = true;
      try { replace(await client.request(`${BASE}/sandbox-test`, { method: "POST" })); } catch (error) { showToast(error.message, { error: true }); run.disabled = false; }
    } });
    buttons.push(run);
  }
  if (line.id === "private_files" && ((line.data || {}).changes || []).length) {
    buttons.push(el("button.button.primary", { text: t("Make private…"), onclick: () => previewFix(line, client, refresh) }));
  }
  if (line.id === "audit" && FINDINGS[line.reason]) {
    buttons.push(el("button.button", { text: t("Accept the log as it is now"), onclick: async () => {
      const yes = await confirmDialog(t("Accept the log as it is now"), t("The audit log as it is now becomes its new checkpoint. Do it only if you know why it changed (a backup you restored)."), t("Accept"));
      if (!yes) return;
      try { await client.request(`${BASE}/audit-checkpoint`, { method: "POST", body: { accept: true } }); } catch (error) { showToast(error.message, { error: true }); }
      refresh();
    } }));
  }
  return buttons.length ? el("div.security-actions", {}, buttons) : null;
}

/** The private files open to others, then how many entries inside data/ its fix covers. @param {any} data */
function openFiles(data) {
  const named = (data.open || []).filter((/** @type {any} */ entry) => entry.kind !== "entry");
  return [el("ul.security-open", {}, named.map((/** @type {any} */ entry) => el("li", {}, [el("code", { text: entry.path }),
    el("span.security-modes", { text: ` ${entry.mode}` })]))),
  data.entries_open ? el("p.muted", { text: t("{count} more entries inside the data folder: a private data folder covers them.", { count: data.entries_open }) }) : null];
}

/** One line of the status. @param {any} line @param {any} client @param {() => void} refresh */
function lineView(line, client, refresh) {
  const item = el("li.security-line", { "data-state": line.state, "data-id": line.id });
  const draw = (/** @type {any} */ current) => {
    item.setAttribute("data-state", current.state);
    const [text, fix] = current.id === "sandbox" ? [sandboxText(current), ""] : explain(current);
    const open = current.id === "private_files" && current.state === "failed" ? openFiles(current.data) : [];
    item.replaceChildren(el("div.security-line-head", {}, [pill(current.state), el("strong", { text: t(TITLES[current.id] || current.id) })]),
      el("p.security-text", { text }), ...open, ...(current.id === "sandbox" ? sandboxChecks(current) : []),
      fix ? el("p.security-fix", { text: fix }) : null, actions(current, client, refresh, draw));
  };
  draw(line);
  return item;
}

/** @param {any} status @param {any} client @param {() => void} refresh */
function statusView(status, client, refresh) {
  const counts = status.counts || {};
  const lines = [...(status.lines || [])].sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state));
  const summary = el("div.security-summary", { role: "status" }, ORDER.filter((state) => counts[state]).map((state) =>
    el("span.security-count", { "data-state": state }, [el("span", { "aria-hidden": "true", text: STATE_ICON[state] }),
      el("span", { text: `${counts[state]} ${t(STATE_WORD[state])}` })])));
  return el("div.security-status", {}, [summary,
    el("ul.security-lines", { "aria-label": t("Security") }, lines.map((line) => lineView(line, client, refresh))),
    el("div.security-footer", {}, [el("span.muted", { text: t("Read {when}. Nothing secret is shown.", { when: when(status.checked_at) }) }),
      el("button.button", { text: t("Check again"), onclick: refresh })])]);
}

/** @param {HTMLElement} place @param {any} client */
export function renderSecurityStatus(place, client) {
  loadStyle();
  const section = el("div", { "aria-busy": "true" });
  place.append(el("h3", { text: t("Security") }),
    el("p.muted", { text: t("What protects your data on this computer, read now.") }), section);
  const refresh = () => {
    section.setAttribute("aria-busy", "true");
    loadPageCatalog("security").then(() => client.request(BASE))
      .then((status) => section.replaceChildren(statusView(status, client, refresh)))
      .catch((error) => section.replaceChildren(el("p.error-box", { text: error.message })))
      .finally(() => section.removeAttribute("aria-busy"));
  };
  refresh();
  return place;
}
