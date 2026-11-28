/**
 * Code project of the chat (button in the top bar, owner only):
 *   - shows the open folder CarlEgid works on (or "Project" when there is none)
 *   - opens / closes a folder of the computer for the current chat
 *   - undoes the file changes made by the agent, going back to before a turn
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { askConfirm, openDialog } from "./dialog.js";
import { renderBackgroundTasks } from "./background_tasks_section.js";
import { renderEnvironments } from "./environments_section.js";
import { renderProposalCard } from "./proposal_card.js";
import { renderRemoteWorkspace } from "./remote_workspace.js";
import { showToast } from "./toast.js";

export class CodeProject {
  /**
   * @param {EngineClient} client
   * @param {Function} ensureConversation creates the chat if it does not exist yet (returns the id)
   */
  constructor(client, ensureConversation) {
    this.client = client;
    this.ensureConversation = ensureConversation;
    this.button = document.getElementById("code-project");
    this.button.addEventListener("click", () => this.open());
    appState.on("currentConversation", () => this.render());
    appState.on("config", () => this.render());
  }

  folder() {
    return appState.get("currentConversation")?.code_folder || null;
  }

  remoteUrl() {
    return appState.get("currentConversation")?.remote_workspace?.url || "";
  }

  render() {
    const owner = appState.get("config")?.access?.owner !== false;
    this.button.hidden = !owner;
    const folder = this.folder();
    const remote = this.remoteUrl();
    const name = remote ? remote.replace(/^ssh:\/\//, "").replace(/\/.*\//, ":") : folder ? folder.split("/").filter(Boolean).pop() : t("Project");
    this.button.classList.toggle("on", Boolean(folder || remote));
    this.button.replaceChildren(icon(ICONS.folder), el("span.chip-label", { text: name }));
    this.button.title = remote ? t("Remote folder: {url}", { url: remote })
      : folder ? t("Code project open: {folder}", { folder }) : t("Open a code project for this chat");
  }

  /** The chat's binding changed (remote_workspace.js): the chip and the chat follow it. */
  remoteChanged(state) {
    const conversation = appState.get("currentConversation") || {};
    const binding = state.url ? { url: state.url, bound_at: state.bound_at } : {};
    appState.set({ currentConversation: { ...conversation, remote_workspace: binding,
      code_folder: state.url ? null : conversation.code_folder } });
  }

  async setFolder(folder) {
    const conversationId = await this.ensureConversation();
    const conversation = await this.client.updateConversation(conversationId, { code_folder: folder });
    appState.set({ currentConversation: { ...appState.get("currentConversation"), ...conversation } });
  }

  open() {
    const { close, body, footer } = openDialog({ title: t("Code project"), wide: true });
    const folder = this.folder();
    const path = el("input", { value: folder || "", placeholder: t("Project folder, e.g. ~/code/my_project") });
    body.append(
      el("p.muted", { text: t("With a project open CarlEgid works in that folder: paths, searches and tests start from there and it can change its files without asking every time. Every change can be undone below.") }),
      el("label.form-field", {}, [t("Folder"), path]),
    );
    const remote = el("div.remote-workspace");
    body.append(el("h3", { text: t("Remote folder (SSH)") }), remote);
    renderRemoteWorkspace(this.client, remote, this.ensureConversation, (state) => this.remoteChanged(state));
    const checkpoints = el("div");
    body.append(el("h3", { text: t("Undo file changes") }), checkpoints);
    this.renderCheckpoints(checkpoints);
    if (folder) {
      const git = el("div.git-section");
      body.append(el("h3", { text: t("Git") }), git);
      this.renderGit(git);
      const knowledge = el("div.knowledge-section");
      body.append(el("h3", { text: t("Engineering knowledge") }), knowledge);
      this.renderKnowledge(knowledge);
      const lint = el("div.instructions-lint");
      body.append(el("h3", { text: t("Instruction check") }), lint);
      this.renderInstructionsLint(lint);
      // Reusable environments of the container tasks (.carlegid/environment.yaml) and the chat's background tasks
      const environments = el("div.environments-section");
      body.append(el("h3", { text: t("Environments") }), environments);
      renderEnvironments(environments, this.client, appState.get("currentConversationId"));
    }
    const conversationId = appState.get("currentConversationId");
    if (conversationId) {
      const tasks = el("div.background-tasks-section");
      body.append(el("h3", { text: t("Background tasks") }), tasks);
      renderBackgroundTasks(tasks, this.client, conversationId);
    }

    const openButton = el("button.button.primary", {
      text: folder ? t("Change folder") : t("Open project"),
      onclick: async () => {
        try {
          await this.setFolder(path.value.trim());
          showToast(t("Project opened"));
          close();
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    });
    footer.append(
      folder ? el("button.button", {
        text: t("Close project"),
        onclick: async () => {
          try { await this.setFolder(""); } catch (error) { showToast(error.message, { error: true }); return; }
          showToast(t("Project closed"));
          close();
        },
      }) : null,
      openButton,
    );
    path.addEventListener("keydown", (event) => { if (event.key === "Enter") openButton.click(); });
    path.focus();
  }

  /**
   * Engineering knowledge of the project (.carlegid/knowledge.md or a CarlEgid.md section): what is confirmed now and
   * "Propose an update" (architecture, commands, conventions, critical modules from the code), shown as a diff that is
   * written only when the user confirms it.
   */
  async renderKnowledge(section) {
    const conversationId = appState.get("currentConversationId");
    section.replaceChildren(el("p.muted", { text: t("Loading...") }));
    let state;
    try {
      state = await this.client.projectKnowledge(conversationId);
    } catch (error) {
      section.replaceChildren(el("p.muted", { text: error.message }));
      return;
    }
    const proposalHost = el("div");
    const propose = el("button.button.small", {
      text: state.text ? t("Propose an update") : t("Generate it"),
      onclick: async () => {
        propose.disabled = true;
        proposalHost.replaceChildren(el("p.muted", { text: t("Reading the project...") }));
        try {
          const model = appState.get("preferences").model;      // the model chosen in the selector (null = default)
          const { proposal } = await this.client.proposeKnowledge(conversationId, model && model !== "auto" ? model : "");
          if (!proposal) {
            proposalHost.replaceChildren(el("p.muted", { text: t("The knowledge is already up to date.") }));
          } else {
            proposalHost.replaceChildren(renderProposalCard({ proposal_id: proposal.id, proposal_kind: "knowledge",
              text: proposal.text, diff: proposal.diff, target_label: proposal.target_label }, this.client,
            () => this.renderKnowledge(section)));
          }
        } catch (error) {
          proposalHost.replaceChildren();
          showToast(error.message, { error: true });
        } finally {
          propose.disabled = false;
        }
      },
    });
    section.replaceChildren(
      el("p.muted", { text: state.text
        ? t("Confirmed knowledge in {file}: CarlEgid reads it in every coding turn.", { file: state.file })
        : t("No engineering knowledge yet: CarlEgid can draft it from the code ({file}); nothing is written until you confirm the diff.", { file: state.file }) }),
      state.text ? el("details", {}, [el("summary", { text: t("Show") }), el("pre.knowledge-preview", { text: state.text })]) : null,
      propose,
      proposalHost,
    );
  }

  /**
   * Check of the project's instruction files (CarlEgid.md / CLAUDE.md / AGENTS.md / .cursorrules): paths, scripts and
   * make targets they mention that do not exist now, files longer than what CarlEgid is shown.
   */
  async renderInstructionsLint(section) {
    const conversationId = appState.get("currentConversationId");
    section.replaceChildren(el("p.muted", { text: t("Loading...") }));
    let state;
    try {
      state = await this.client.instructionsLint(conversationId);
    } catch (error) {
      section.replaceChildren(el("p.muted", { text: error.message }));
      return;
    }
    if (!state.files.length) {
      section.replaceChildren(el("p.muted", { text: t("No instruction files (CarlEgid.md, CLAUDE.md, AGENTS.md) in this project.") }));
      return;
    }
    if (!state.findings.length) {
      section.replaceChildren(el("p.muted", { text: t("The instruction files ({count}) match the project: every path, script and target they mention exists.", { count: state.files.length }) }));
      return;
    }
    const labels = {
      missing_path: t("missing file or folder"), missing_script: t("missing script"),
      missing_target: t("missing make target"), truncated: t("cut: CarlEgid sees only the start"),
      blocked_import: t("import not read"),
    };
    section.replaceChildren(
      el("p.muted", { text: t("CarlEgid is warned about these in its project notes.") }),
      el("ul.instructions-lint-list", {}, state.findings.map((finding) => el("li", {}, [
        el("code", { text: finding.subject }), " ",
        el("span.muted", { text: `${labels[finding.kind] || finding.kind} · ${finding.file}:${finding.line}${finding.detail ? ` · ${finding.detail}` : ""}` }),
      ]))),
    );
  }

  /** Git section: branch, changes, remote, forge CLI (detected, never installed), branch naming convention. */
  async renderGit(section) {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId) return;
    section.replaceChildren(el("p.muted", { text: t("Loading...") }));
    let state;
    try { state = await this.client.gitState(conversationId); } catch (error) {
      section.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    if (!state.repo) {
      section.replaceChildren(el("p.muted", { text: t("The project folder is not a git repository.") }));
      return;
    }
    const forge = state.forge || {};
    let forgeText = t("Plain git only (no GitHub/GitLab remote recognised)");
    if (forge.kind === "github" || forge.kind === "gitlab") {
      const name = forge.kind === "github" ? "GitHub" : "GitLab";
      if (!forge.available) forgeText = t("{forge}: the {cli} command is not installed (issues, PRs and CI unavailable; plain git works)", { forge: name, cli: forge.kind === "github" ? "gh" : "glab" });
      else if (state.authenticated === false) forgeText = t("{forge}: {cli} is installed but not signed in (run {command} in a terminal)", { forge: name, cli: forge.cli_name, command: `${forge.cli_name} auth login` });
      else forgeText = t("{forge} via {cli}", { forge: name, cli: forge.cli_name });
    }
    const facts = el("div.git-facts", {}, [
      el("span", { text: t("Branch") }), el("code", { text: state.branch || t("(detached)") }),
      el("span", { text: t("Default branch") }), el("code", { text: state.default_branch || "" }),
      el("span", { text: t("Remote") }), el("span", { text: forge.url || t("none") }),
      el("span", { text: t("Forge") }), el("span", { text: forgeText }),
      el("span", { text: t("Uncommitted changes") }), el("span", { text: String(state.change_count || 0) }),
    ]);
    const changes = el("div.git-changes", {}, (state.changes || []).slice(0, 50).map((change) => el("div", {}, [
      el("code", { text: `${change.status} ${change.path}` })])));
    const template = el("input", { value: state.branch_template || "", placeholder: state.settings_template || "" });
    const save = el("button.button.small", {
      text: t("Save"),
      onclick: async () => {
        try {
          await this.client.setGitSettings(conversationId, { branch_template: template.value.trim() });
          showToast(t("Branch convention saved for this repository"));
          this.renderGit(section);
        } catch (error) {
          showToast(error.message, { error: true });
        }
      },
    });
    section.replaceChildren(
      facts, changes,
      el("div.git-template", {}, [
        el("label.form-field", {}, [t("Branch names (placeholders: {list})", { list: "{type} {issue} {slug} {user}" }), template]), save]),
      el("p.muted", { text: t("Pushes, pull requests, comments and merges always ask for your permission. Pull requests are opened as drafts.") }),
    );
  }

  async renderCheckpoints(section) {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId) {
      section.replaceChildren(el("p.muted", { text: t("No changes in this chat.") }));
      return;
    }
    let list = [];
    try { list = await this.client.checkpoints(conversationId); } catch (error) {
      section.replaceChildren(el("p.error-box", { text: error.message }));
      return;
    }
    clear(section);
    if (!list.length) section.append(el("p.muted", { text: t("No file changes to undo in this chat.") }));
    for (const checkpoint of list) {
      const files = checkpoint.files.map((f) => f.split("/").pop()).join(", ");
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: checkpoint.label || t("Turn {id}", { id: checkpoint.id }) }),
          el("span.muted", { text: checkpoint.created_at.replace("T", " ") }),
          el("div.memory-item-actions", {}, [el("button.button.small.danger", {
            title: t("Bring the files back to before this message (later changes are undone too)"),
            onclick: async () => {
              if (!(await askConfirm(t("Bring {count} files back to before this turn? The changes of the later turns are undone too.", { count: checkpoint.files.length }), { label: t("Restore"), danger: true }))) return;
              try {
                const { restored } = await this.client.restoreCheckpoint(conversationId, checkpoint.id);
                showToast(t("{count} files restored", { count: restored.length }));
                this.renderCheckpoints(section);
              } catch (error) {
                showToast(error.message, { error: true });
              }
            },
          }, [icon(ICONS.undo), t("Undo from here")])]),
        ]),
        el("div.memory-item-description", { text: files }),
      ]));
    }
  }
}
