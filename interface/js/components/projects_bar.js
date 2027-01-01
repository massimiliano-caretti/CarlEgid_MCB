/**
 * Projects (like Claude's Projects) in the sidebar.
 *
 * A project gathers chats with shared instructions and, optionally, an
 * associated folder of documents. Inside a project the history shows
 * only its chats and new chats are created inside the project.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { renderPermissionRules } from "./permission_rules.js";
import { renderProjectMemory } from "./project_memory.js";
import { projectHooksFields } from "./project_hooks_settings.js";
import { projectToolboxFields } from "./project_toolbox.js";
import { verificationLevelField } from "./verification_card.js";
import { neverLeavesField } from "./cloud_step_settings.js";
import { showToast } from "./toast.js";

const FOLDER_ICON = '<path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>';

export class ProjectsBar {
  /** @param {{ onEnter: Function, onLeave: Function }} handlers */
  constructor(client, handlers) {
    this.client = client;
    this.handlers = handlers;
    this.root = document.getElementById("project-list");
    this.banner = document.getElementById("project-banner");
    appState.on("projects", () => this.render());
    appState.on("currentProjectId", () => this.render());
  }

  async reload() {
    try {
      appState.set({ projects: await this.client.projects() });
    } catch (error) {
      showToast(t("Projects not available: {error}", { error: error.message }), { error: true });
    }
  }

  currentProject() {
    return appState.get("projects").find((p) => p.id === appState.get("currentProjectId")) || null;
  }

  render() {
    clear(this.root);
    const current = this.currentProject();
    this.root.append(el("div.conversation-group-title.projects-title", {}, [
      t("Projects"),
      el("button.icon-button.small-icon", { title: t("New project"), onclick: () => this.edit(null) }, [icon(ICONS.plus)]),
    ]));
    for (const project of appState.get("projects")) {
      const active = current && current.id === project.id;
      this.root.append(el(`div.conversation-item${active ? ".active" : ""}`, {}, [
        el("button.conversation-title", {
          title: project.shared ? t("{name} (shared by {owner})", { name: project.name, owner: project.owner_name }) : project.name,
          onclick: () => (active ? this.handlers.onLeave() : this.handlers.onEnter(project.id)),
        }, [icon(FOLDER_ICON), ` ${project.name}`, project.shared || project.member_count ? el("span.shared-mark", { text: " ⇄", title: t("Shared project") }) : null]),
        el("span.muted.project-count", { text: String(project.chat_count || 0) }),
      ]));
    }
    this.renderBanner(current);
  }

  /** Header above the history while inside a project. */
  renderBanner(project) {
    clear(this.banner);
    this.banner.hidden = !project;
    if (!project) return;
    this.banner.append(
      el("div.project-banner-title", {}, [icon(FOLDER_ICON), el("strong", { text: project.name })]),
      el("div.project-banner-actions", {}, [
        el("button.button.small", { text: t("Settings"), onclick: () => this.edit(project) }),
        el("button.button.small", { text: t("Exit"), onclick: () => this.handlers.onLeave() }),
      ]),
    );
  }

  /** A project shared with me by its owner: I can read it and leave it, not change it. */
  showSharedProject(project) {
    const { close, body, footer } = openDialog({ title: project.name });
    body.append(
      el("p.muted", { text: t("Project shared with you by {owner}. You can read its chats and create your own, which follow the project instructions.", { owner: project.owner_name }) }),
      project.instructions ? el("div.memory-item-content", { text: project.instructions }) : null,
    );
    renderProjectMemory(body, this.client, project);    // shared project memory (read, or edit as an editor)
    footer.append(
      el("button.button.danger", {
        text: t("Leave the project"),
        onclick: async () => {
          try {
            await this.client.removeProjectMember(project.id, appState.get("user").id);
          } catch (error) {
            showToast(error.message, { error: true });
            return;
          }
          close();
          this.handlers.onLeave();
          this.reload();
        },
      }),
      el("button.button", { text: t("Close"), onclick: close }),
    );
  }

  /** People the project is shared with (owner only): add by user name, remove. */
  async renderMembers(project, section) {
    const list = el("div");
    const username = el("input", { placeholder: t("User name of the person to add") });
    const refresh = (members) => {
      clear(list);
      if (!members.length) list.append(el("p.muted", { text: t("Not shared with anyone.") }));
      members.forEach((member) => list.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: `${member.display_name} (@${member.username})` }),
        el("div.memory-item-actions", {}, [el("button.icon-button", {
          title: t("Remove"),
          onclick: async () => {
            try { refresh(await this.client.removeProjectMember(project.id, member.id)); } catch (error) { showToast(error.message, { error: true }); }
          },
        }, [icon(ICONS.trash)])]),
      ])])));
    };
    const add = el("button.button.small", {
      text: t("Share"),
      onclick: async () => {
        try {
          refresh(await this.client.addProjectMember(project.id, username.value.trim()));
          username.value = "";
          this.reload();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    });
    section.append(el("h3", { text: t("Shared with") }),
      el("p.muted", { text: t("The people you add read the chats of the project and create their own; they cannot change yours.") }),
      list, el("div.form-row", {}, [username, add]));
    try { refresh(await this.client.projectMembers(project.id)); } catch (_) { /* accounts not in use */ }
  }

  edit(project) {
    if (project?.shared) return this.showSharedProject(project);
    const { close, body, footer } = openDialog({ title: project ? t("Project: {name}", { name: project.name }) : t("New project") });
    const name = el("input", { value: project?.name || "", placeholder: t("Name, e.g. PhD thesis") });
    const instructions = el("textarea", { value: project?.instructions || "", placeholder: t("Instructions valid for all the chats of the project (context, style, goals)") });
    const folder = el("input", { placeholder: project?.knowledge_source_id ? t("Folder already associated (enter another one to change it)") : t("Documents folder of the project (optional)") });
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Project instructions"), instructions]),
      el("label.form-field", {}, [t("Documents folder"), folder]),
    ]));
    if (project && appState.get("user")) {
      const members = el("div");
      body.append(members);
      this.renderMembers(project, members);
    }
    if (project) renderProjectMemory(body, this.client, project);   // shared project assistant
    if (project && appState.get("config")?.access?.owner !== false) {
      renderPermissionRules(body, this.client, { projectId: project.id });   // folder permissions of the project
    }
    // Project hooks (commands after each edit / before finishing): owner only, they run on this computer
    const hooks = appState.get("config")?.access?.owner !== false ? projectHooksFields(project) : null;
    if (hooks) body.append(hooks.element);
    // Verification of the coding turns of this project (overrides the choice in Settings > Programming)
    const verification = verificationLevelField(project?.verification_level || "", { inherit: true });
    body.append(verification.element);
    // "Never leaves this computer": no cloud step, expert call or remote model for its chats (PC-2.1)
    const local = neverLeavesField(project);
    body.append(local.element);
    // Permission preset and allowed / forbidden tool groups of the project (engine/agents/tool_choice/toolbox.py)
    const toolbox = projectToolboxFields(this.client, project);
    body.append(toolbox.element);
    if (project) {
      footer.append(el("button.button.danger", {
        text: t("Delete project"),
        onclick: async () => {
          if (!(await confirmDialog(t("Delete the project?"), t("Its chats are not deleted: they go back to the normal history."), t("Delete"), true))) return;
          try {
            await this.client.deleteProject(project.id);
          } catch (error) {
            showToast(error.message, { error: true });
            return;
          }
          close();
          this.handlers.onLeave();
          this.reload();
        },
      }));
    }
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: project ? t("Save") : t("Create"),
      onclick: async () => {
        const fields = { name: name.value.trim(), instructions: instructions.value, knowledge_path: folder.value.trim() || null };
        if (hooks) fields.hooks = hooks.value();
        fields.verification_level = verification.value();
        fields.never_leaves = local.value();
        const permissions = toolbox.value();
        if (permissions) Object.assign(fields, permissions);
        if (!fields.name) return showToast(t("A name is needed"), { error: true });
        try {
          const saved = project ? await this.client.updateProject(project.id, fields) : await this.client.createProject(fields);
          close();
          await this.reload();
          if (!project) this.handlers.onEnter(saved.id);
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    }));
  }
}
