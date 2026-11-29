// @ts-check
/**
 * FEAT-7: the History of an automation (GET /api/automations/{id}/history, POST .../restore): every change with who
 * made it and when, newest first; an older version restored through the normal edit (its checks included). While the
 * Git history is off the owner can turn it on here (PUT /api/automations/git: every automation is written once), and
 * send the commits to the remote set in the settings (POST /api/automations/git/push). Loaded on the first click.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const ACTIONS = /** @type {Record<string, string>} */ ({
  create: mark("created"), edit: mark("edited"), pause: mark("paused"), resume: mark("resumed"), delete: mark("deleted"),
  snapshot: mark("first version"),
});

/** "edit: Morning news" -> the translated action ("restore 0123abcd" -> restored from 0123abcd). @param {string} message */
export function actionOf(message) {
  const action = String(message || "").split(":")[0];
  if (action.startsWith("restore ")) return t("restored from {sha}", { sha: action.slice(8) });
  return t(ACTIONS[action] || action);
}

/** @param {any} client @param {string} taskId @param {string} title @param {(task: any) => void} restored */
export async function openAutomationHistory(client, taskId, title, restored) {
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("History of {name}", { name: title }), wide: true }));
  const draw = async () => {
    let history;
    try {
      history = await client.request(`/api/automations/${encodeURIComponent(taskId)}/history`);
    } catch (error) {
      body.replaceChildren(el("p.error-box", { text: /** @type {Error} */ (error).message }));
      return;
    }
    footer.replaceChildren();
    if (!history.enabled) {
      body.replaceChildren(el("p.muted", { text: t("The version history is off: no change is kept.") }),
        el("p.muted", { text: t("On, every change of every automation is saved in a Git repository on this computer, with who made it: an older version can be restored, and the repository can be sent to a remote of yours to review the changes by pull request.") }));
      if (history.owner) {
        footer.append(el("button.button.primary", { type: "button", text: t("Turn on the version history"), onclick: async () => {
          try {
            const state = await client.request("/api/automations/git", { method: "PUT", body: { enabled: true } });
            showToast(t("Version history on: {count} automations saved", { count: state.recorded }));
          } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
          draw();
        } }));
      }
      return;
    }
    const rows = history.versions.map((/** @type {any} */ version, /** @type {number} */ index) => el("div.memory-item", {}, [
      el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: actionOf(version.message) }),
        el("span.memory-type", { text: `${new Date(version.date).toLocaleString()} · ${version.author}` }),
        index > 0 && !version.message.startsWith("delete") ? el("button.button.small", { type: "button", text: t("Restore"), onclick: async () => {
          if (!await confirmDialog(t("Restore this version?"), t("The automation goes back to how it was on {date}. The current version stays in the history.", { date: new Date(version.date).toLocaleString() }), t("Restore"))) return;
          try {
            const task = await client.request(`/api/automations/${encodeURIComponent(taskId)}/restore`, { method: "POST", body: { sha: version.sha } });
            showToast(t("Version restored"));
            close();
            restored(task);
          } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
        } }) : el("span.muted", { text: index === 0 ? t("current") : "" }),
      ]),
      el("div.memory-item-meta", { text: version.sha.slice(0, 8) }),
    ]));
    body.replaceChildren(...(rows.length ? rows : [el("p.muted", { text: t("No version yet: the next change is the first.") })]));
    if (history.owner) {
      footer.append(el("button.button", { type: "button", text: t("Send to the remote"), title: t("integrations.automation_git.remote in the settings"), onclick: async () => {
        try {
          await client.request("/api/automations/git/push", { method: "POST" });
          showToast(t("Sent to the remote"));
        } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
      } }));
    }
  };
  await draw();
}
