/**
 * Project trust ("/trust", D4): the projects whose own programs (node_modules/.bin, vendor/bin, the project's lint
 * tools) the owner allowed or denied, from engine/coding/workspace/project_trust.py. Each answer can be changed or
 * forgotten (the next use asks again); before 2026-11-14 only by editing data/project_trust.json.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export async function openProjectTrust(client) {
  const dialog = openDialog({ title: t("Project trust"), wide: true });
  const show = (data) => {
    const projects = data.projects || [];
    const intro = el("p.muted", { text: t("Programs found inside a project run outside the sandbox only when you allowed that project. Change an answer, or forget it to be asked again.") });
    if (!projects.length) {
      dialog.body.replaceChildren(intro, el("p.muted", { text: t("No project answered yet.") }));
      return;
    }
    const rows = projects.map((project) => el("div.changes-file", {}, [
      el("div", {}, [
        el("code", { text: project.root }),
        el("span.muted", { text: ` ${project.allowed ? t("allowed") : t("denied")} · ${new Date(project.at * 1000).toLocaleString()}` }),
      ]),
      el("div.choice-chips", {}, [
        el("button.choice-chip", { text: project.allowed ? t("Deny") : t("Allow"),
          onclick: () => act("/api/project-trust", { root: project.root, allowed: !project.allowed }) }),
        el("button.choice-chip", { text: t("Forget"), onclick: () => act("/api/project-trust/forget", { root: project.root }) }),
      ]),
    ]));
    dialog.body.replaceChildren(intro, ...rows);
  };
  const act = async (path, body) => {
    try {
      show(await client.request(path, { method: "POST", body }));
    } catch (error) {
      showToast(error.message, { error: true });
    }
  };
  dialog.body.append(el("p.muted", { text: t("Loading...") }));
  try {
    show(await client.request("/api/project-trust"));
  } catch (error) {
    dialog.body.replaceChildren(el("p.error-text", { text: error.message }));
  }
}
