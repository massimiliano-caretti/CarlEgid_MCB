/**
 * Settings > Updates, the owner's only (docs/UPDATES.md): CarlEgid asks its own GitHub repository what is new and, on a
 * click, updates this copy. Loaded with its translations (i18n/pages/updates) when Settings opens: nothing at start-up;
 * GitHub is asked when the button is pressed, or once a day by the engine when the owner turns on the notice
 * (updates.notify, off by default: update_notice.js shows it), and the page polls only while an update is under way.
 *
 *   GET    /api/system/updates          this version, the last check, the last update, updates.notify,
 *                                        signature_note (no release key)
 *   PUT    /api/system/updates/notify   {on}: the daily check and its notice (FEAT-2)
 *   POST   /api/system/updates/check    asks GitHub now
 *   POST   /api/system/updates/apply    {target}: the update (safety backup, waits until nobody chats, restarts,
 *                                       undoes itself when the new version does not start)
 *   POST   /api/system/updates/back     {target}: back to the version before the last update, by the same steps
 *   DELETE /api/system/updates/apply    cancels an update still waiting
 */

import { mark, t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { formatTime } from "../utils/dates.js";
import { clear, el } from "../utils/dom.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const BASE = "/api/system/updates";
const POLL_MS = 4000;
const RELOAD_DELAY_MS = 2500;
const ACTIVE = new Set(["waiting", "stopping", "updating", "starting"]);
const APPLY_STATES = {
  waiting: mark("Update waiting: it starts as soon as nobody chats."),
  stopping: mark("Stopping CarlEgid for the update..."),
  updating: mark("Updating the files..."),
  starting: mark("Update installed. Restarting CarlEgid..."),
  done: mark("Update complete. CarlEgid restarted on version {version}."),
  rolled_back: mark("The update was undone: CarlEgid is running the version it had."),
  failed: mark("The update failed."),
  gave_up: mark("Not updated: somebody was still chatting after 12 hours."),
  cancelled: mark("Update cancelled."),
  not_running: mark("Not updated: CarlEgid was not running."),
};

/** The same states while CarlEgid goes back to the version before (apply.back), where the words differ. */
const BACK_STATES = {
  waiting: mark("Going back starts as soon as nobody chats."),
  done: mark("CarlEgid is back on version {version}."),
  failed: mark("CarlEgid did not go back."),
};

/** A text of the engine ({text, key, params}) in the page's language. */
function said(item) {
  if (!item) return "";
  if (typeof item === "string") return item;
  return item.key ? t(item.key, item.params || {}) : String(item.text || "");
}

function when(seconds) {
  return seconds ? formatTime(new Date(Number(seconds) * 1000).toISOString()) : "";
}

function notesBlock(notes) {
  return (notes || []).map((note) => el("div.memory-item", {}, [
    el("div.memory-item-header", {}, [el("strong", { text: note.version }), note.title ? el("span.muted", { text: ` ${note.title}` }) : null].filter(Boolean)),
    note.lines.length ? el("ul", {}, note.lines.map((line) => el("li", { text: line }))) : null,
    note.actions.length ? el("div.error-box", {}, [el("strong", { text: t("To do after this update:") }),
      el("ul", {}, note.actions.map((line) => el("li", { text: line })))]) : null,
  ].filter(Boolean)));
}

function commitsBlock(commits) {
  if (!commits?.length) return null;
  return el("details", { style: "margin:6px 0" }, [
    el("summary", { text: t("The {count} changes, newest first", { count: commits.length }) }),
    el("ul", {}, commits.map((row) => el("li", {}, [el("code", { text: row.sha.slice(0, 9) }), ` ${row.subject}`]))),
  ]);
}

/** GitHub's history rewritten (engine/app/updates_rewrite.py): what following it means, the files it removes. */
function rewriteBlock(check) {
  const rows = [el("p.muted", { text: said(check.rewrite_note) })];
  const removed = check.rewrite?.removed || [];
  const more = (check.rewrite?.removed_count || 0) - removed.length;
  if (removed.length) {
    rows.push(el("p.muted", { text: t("It removes from this folder the files GitHub no longer has: {files}", { files: removed.join(", ") + (more > 0 ? ` (+${more})` : "") }) }));
  }
  return rows;
}

function checkBlock(check, onApply) {
  if (!check?.state) return el("p.muted", { text: t("Not checked yet.") });
  const rows = [];
  const checked = check.checked_at ? t("Checked {when}.", { when: when(check.checked_at) }) : "";
  if (check.error) rows.push(el("p.error-box", { text: said(check.error) }));
  else if (check.state === "up_to_date") rows.push(el("p", { text: t("CarlEgid is up to date ({version}).", { version: check.version }) }));
  else if (check.state === "ahead") rows.push(el("p", { text: t("This copy has {count} changes that are not on GitHub yet (the development copy): there is nothing to update.", { count: check.ahead }) }));
  else {
    const headline = check.rewritten && !check.behind ? t("No new changes: only GitHub's history was rewritten")
      : t("{count} new changes on GitHub", { count: check.behind });
    rows.push(el("p", {}, [el("strong", { text: headline }),
      ` · ${t("from {current} to {next}", { current: check.version, next: check.remote_version || "?" })}`]));
    if (check.rewritten) rows.push(...rewriteBlock(check));
    rows.push(...notesBlock(check.notes));
    if (!check.notes?.length) rows.push(el("p.muted", { text: t("No notes were written for these changes.") }));
    rows.push(commitsBlock(check.commits));
    const changed = check.requirements?.changed || [];
    if (changed.length) rows.push(el("p.muted", { text: t("Requirement files changed: {files}", { files: changed.join(", ") }) }));
    if (check.signature?.verified) rows.push(el("p.muted", { text: t("Signed with the release key {fingerprint}.", { fingerprint: check.signature.fingerprint }) }));
    (check.blockers || []).forEach((item) => rows.push(el("p.error-box", { text: said(item) })));
    if (check.state === "available") {
      const button = el("button.button.primary", { text: t("Update now"), onclick: () => onApply(check) });
      if (!check.can_update) { button.disabled = true; button.setAttribute("disabled", ""); }
      rows.push(el("div.form-row", { style: "gap:8px;margin-top:6px" }, [button]));
    }
  }
  if (checked) rows.push(el("p.muted", { text: checked }));
  return el("div", {}, rows.filter(Boolean));
}

function applyBlock(apply, onCancel, back, onBack) {
  const state = apply?.state || "";
  if (!APPLY_STATES[state]) return null;
  const words = (apply.back && BACK_STATES[state]) || APPLY_STATES[state];
  const rows = [el("p", { role: "status", text: t(words, { version: apply.running_version || apply.version || "" }) })];
  if (state === "waiting" && apply.waiting_for?.length) rows.push(el("p.muted", { text: apply.waiting_for.join("; ") }));
  if (apply.error) rows.push(el("p.error-box", { text: said(apply.error) }));
  if (apply.log?.length) rows.push(el("details", {}, [el("summary", { text: t("The engine's last log lines") }), el("pre", { text: apply.log.join("\n") })]));
  if (state === "waiting") rows.push(el("button.button.small", { text: t("Cancel the update"), onclick: onCancel }));
  if (state === "done") rows.push(el("button.button.primary", { text: t("Reload the page"), onclick: () => location.reload() }));
  if (state === "done" && back?.migrated) {
    rows.push(el("p.muted", { text: t("This update also converted your data: to go back to version {version}, follow \"Going back by hand\" in docs/UPDATES.md.", { version: back.version }) }));
  } else if (state === "done" && back?.target) {
    rows.push(" ", el("button.button", { text: t("Go back to version {version}", { version: back.version }), onclick: () => onBack(back) }));
  }
  return el("div.memory-item", {}, rows);
}

function introText(status) {
  const version = status.version || "?";
  return status.notify
    ? t("Version {version}. CarlEgid asks its GitHub repository for new versions once a day, and when you press the button.", { version })
    : t("Version {version}. CarlEgid asks its GitHub repository for new versions only when you press the button.", { version });
}

function render(container, client, status, followingUpdate = false) {
  clear(container);
  let timer = 0;
  const poll = () => {
    clearTimeout(timer);
    timer = window.setTimeout(async () => {
      if (!container.isConnected) return;              // Settings closed: no more requests
      try {
        render(container, client, await client.request(BASE), true);
      } catch (_) {
        if (status.apply?.state !== "waiting") {
          progress.querySelector('[role="status"]').textContent = t("The update has started; this page reconnects by itself.");
        }
        poll();
      }
    }, POLL_MS);
  };
  const check = async (button) => {
    button.disabled = true;
    button.textContent = t("Asking GitHub...");
    try { render(container, client, { ...status, check: await client.request(`${BASE}/check`, { method: "POST" }) }); } catch (error) { showToast(error.message, { error: true }); render(container, client, status); }
  };
  const apply = async (found) => {
    const text = t("CarlEgid first saves a backup of your data, then waits until nobody chats, restarts on version {version} and checks that it starts. If it does not start, the update is undone by itself. Your chats and settings are not touched.", { version: found.remote_version || "?" });
    const rewritten = found.rewritten ? ` ${t("This copy moves onto GitHub's rewritten history; its old history stays saved in git.")}` : "";
    const ok = await confirmDialog(t("Update CarlEgid"), text + rewritten, t("Update now"));
    if (!ok) return;
    try {
      const answer = await client.request(`${BASE}/apply`, { method: "POST", body: { target: found.remote_head } });
      if (ACTIVE.has(answer.state)) showToast(t("The update has started; this page reconnects by itself."));
      render(container, client, { ...status, apply: answer }, true);
    } catch (error) { showToast(error.message, { error: true }); }
  };
  const goBack = async (back) => {
    const title = t("Go back to version {version}", { version: back.version });
    const ok = await confirmDialog(title, t("CarlEgid first saves a backup of your data, then waits until nobody chats and restarts on the version it had before the last update. Your chats and settings stay as they are now. You can update again whenever you want."), title);
    if (!ok) return;
    try {
      render(container, client, { ...status, apply: await client.request(`${BASE}/back`, { method: "POST", body: { target: back.target } }) }, true);
    } catch (error) { showToast(error.message, { error: true }); }
  };
  const cancel = async () => {
    try { render(container, client, { ...status, apply: await client.request(`${BASE}/apply`, { method: "DELETE" }) }); } catch (error) { showToast(error.message, { error: true }); }
  };
  const button = el("button.button", { text: t("Check for updates"), onclick: () => check(button) });
  const intro = el("p.muted", { text: introText(status) });
  const notify = el("input", { type: "checkbox", checked: Boolean(status.notify) });
  notify.addEventListener("change", async () => {
    notify.disabled = true;
    try {
      const answer = await client.request(`${BASE}/notify`, { method: "PUT", body: { on: notify.checked } });
      status.notify = Boolean(answer.notify);
      intro.textContent = introText(status);
    } catch (error) {
      notify.checked = !notify.checked;
      showToast(error.message, { error: true });
    }
    notify.disabled = false;
  });
  const applying = ACTIVE.has(status.apply?.state || "");
  const progress = applyBlock(status.apply, cancel, status.back, goBack);
  const lastCheck = status.check?.version && status.check.version !== status.version ? null : status.check;
  if (applying) { button.disabled = true; button.setAttribute("disabled", ""); }
  container.append(...[
    intro,
    // no release key in config/allowed_signers: the signature is not checked, said here (a note, it blocks nothing)
    status.signature_note ? el("p.muted", { text: said(status.signature_note) }) : null,
    el("div.form-row", { style: "gap:8px" }, [button]),
    el("label.form-row", { style: "gap:8px" }, [notify, t("Tell me when a new version is out (CarlEgid asks GitHub once a day)")]),
    progress,
    applying ? null : checkBlock(lastCheck, apply),
  ].filter(Boolean));
  if (applying) poll();
  else if (followingUpdate && status.apply?.state === "done") {
    showToast(t(status.apply.back ? BACK_STATES.done : APPLY_STATES.done, { version: status.apply.running_version || status.apply.version }));
    window.setTimeout(() => { if (container.isConnected) window.location.reload(); }, RELOAD_DELAY_MS);
  }
}

/** Fills `container`: the page's translations first, then the engine's answer. */
export async function renderUpdatesSettings(container, client) {
  await loadPageCatalog("updates");
  const body = el("div.updates-settings-body");
  container.append(el("h3", { text: t("Updates") }), body);
  try {
    render(body, client, await client.request(BASE));
  } catch (error) {
    body.append(el("p.error-box", { text: error.message }));
  }
}
