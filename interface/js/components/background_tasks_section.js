/**
 * Background tasks of the chat (Code project dialog; engine/api/routes/chat/background.py): terminal commands started
 * in the background, background sub-agents and container tasks, with their state and a Stop button (a container task:
 * its containers are removed and its copies of the project dropped). Refreshed while the dialog is open.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const REFRESH_MS = 3000;

function statusText(task) {
  const labels = { running: t("running"), exited: t("done"), failed: t("failed"), stopped: t("stopped") };
  return labels[task.status] || task.status;
}

/**
 * @param {HTMLElement} section where the list is drawn (the refresh stops when it leaves the page)
 * @param {EngineClient} client
 * @param {string} conversationId
 */
export async function renderBackgroundTasks(section, client, conversationId) {
  const base = `/api/chat/${encodeURIComponent(conversationId)}/background-tasks`;
  let state;
  try {
    state = await client.request(base);
  } catch (error) {
    section.replaceChildren(el("p.muted", { text: error.message }));
    return;
  }
  const tasks = state.tasks || [];
  section.replaceChildren(tasks.length
    ? el("ul.background-task-list", {}, tasks.map((task) => el("li", {}, [
      el("strong", { text: task.label }), " ",
      el("span.muted", { text: `${statusText(task)}${task.summary ? ` · ${task.summary}` : ""}` }), " ",
      task.status === "running" ? el("button.button.small", {
        text: t("Stop"),
        onclick: async () => {
          try {
            await client.request(`${base}/${encodeURIComponent(task.id)}/stop`, { method: "POST" });
            showToast(t("Stopped"));
          } catch (error) {
            showToast(error.message, { error: true });
          }
          renderBackgroundTasks(section, client, conversationId);
        },
      }) : null,
    ])))
    : el("p.muted", { text: t("No background tasks in this chat.") }));
  if (tasks.some((task) => task.status === "running")) {
    setTimeout(() => { if (section.isConnected) renderBackgroundTasks(section, client, conversationId); }, REFRESH_MS);
  }
}
