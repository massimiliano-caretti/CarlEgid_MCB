/**
 * Library page: custom agents, saved prompts and recipes (engine/api/routes/integrations/agents.py).
 *
 *   Agents   the custom assistants and the agent files (.agents/agents, .claude/agents, .goose/agents of the open
 *            project and of the home folder; owner only), with what they may use; "Use" writes "@name " in the box,
 *            "Export" saves the agent file, "Import" turns an agent file into a custom assistant (owner)
 *   Prompts  the user's saved prompts with {{variables}}: a form fills them and the text goes in the box (nothing is
 *            sent before Send); every change is a version, earlier versions can be restored. "/name" opens the form
 *   Recipes  a recipe file (YAML, goose-compatible): "Check" shows what CarlEgid uses and what it ignores, the
 *            parameters form, then "Run in a new chat" (the chat opens and follows the run)
 *
 * The pure helpers (variables, filling, the "/" and "@" menu entries) are exported for the tests.
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, downloadBlob, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { confirmDialog, openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const VARIABLE = /\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,39})\s*(?:\|([^{}]*))?\}\}/g;

/** [{name, default, required}] of the {{variables}} of a saved prompt (the same rule as the engine). */
export function promptVariables(text) {
  const found = new Map();
  for (const match of String(text || "").matchAll(VARIABLE)) {
    if (found.has(match[1])) continue;
    found.set(match[1], { name: match[1], default: (match[2] || "").trim(), required: match[2] === undefined });
  }
  return [...found.values()];
}

/** The text with the values filled (defaults for the empty ones); {missing: [...]} when a required one is empty. */
export function fillPrompt(text, values) {
  const missing = promptVariables(text).filter((v) => v.required && !String(values[v.name] || "").trim()).map((v) => v.name);
  if (missing.length) return { missing };
  return { text: String(text || "").replace(VARIABLE, (_, name, fallback) => String(values[name] || "").trim() || (fallback || "").trim()) };
}

/** "/" menu entries of the saved prompts (a name taken by a built-in command is left out). */
export function promptCommands(prompts, reservedIds, openForm) {
  const reserved = new Set(reservedIds);
  return (prompts || []).filter((prompt) => !reserved.has(prompt.name)).map((prompt) => ({
    id: prompt.name, label: prompt.title || prompt.name,
    description: prompt.description || prompt.title || mark("Saved prompt"),
    run: () => openForm(prompt),
  }));
}

/** "@" menu entries of the custom agents: choosing one writes "@name " at the start of the box. */
export function agentMentions(agents, setText) {
  return (agents || []).map((agent) => ({
    id: agent.name, label: agent.label || agent.name,
    description: [agent.emoji, agent.description || agent.label].filter(Boolean).join(" ") || mark("Custom agent"),
    run: () => setText(`@${agent.name} `),
  }));
}

/**
 * "@" menu entries of CarlEgid's built-in domain agents (GET /api/agents `domain_agents`: only the ones this user may
 * use, disabled ones out), after the custom agents; a custom agent with the same name wins (it is the one "@name"
 * gives the turn to). Choosing one writes "@name " in the box: the turn then offers that agent alone.
 */
export function domainAgentMentions(domainAgents, customAgents, setText) {
  const taken = new Set((customAgents || []).map((agent) => agent.name));
  return (domainAgents || []).filter((agent) => agent && agent.name && !taken.has(agent.name)).map((agent) => ({
    id: agent.name, label: agent.label || agent.name,
    description: [t("Domain agent"), [agent.label, agent.description].filter(Boolean).join(": ")].filter(Boolean).join(" · "),
    run: () => setText(`@${agent.name} `),
  }));
}

/**
 * "@" menu entries of CarlEgid's callable roles (GET /api/agents `roles`, PC-7.3: planner, tester, reviewer...), after
 * the domain agents; a custom agent with the same name wins. Choosing one writes "@name " in the box.
 */
export function roleMentions(roles, customAgents, setText) {
  const taken = new Set((customAgents || []).map((agent) => agent.name));
  return (roles || []).filter((role) => role && role.name && !taken.has(role.name)).map((role) => ({
    id: role.name, label: role.label || role.name,
    description: [t("Role"), role.description].filter(Boolean).join(" · "),
    run: () => setText(`@${role.name} `),
  }));
}

/** Every "@" agent entry: the custom agents, then the domain agents, then the roles (appState holds the lists). */
export function allAgentMentions(state, setText) {
  const custom = state.get("agents");
  return agentMentions(custom, setText).concat(domainAgentMentions(state.get("domainAgents"), custom, setText),
    roleMentions(state.get("roleAgents"), custom, setText));
}

function download(name, text) {
  downloadBlob(new Blob([text], { type: "text/markdown" }), name);
}

function readFile(accept) {
  return new Promise((resolve) => {
    const input = el("input", { type: "file", accept, hidden: true });
    input.addEventListener("change", async () => { resolve(input.files[0] ? await input.files[0].text() : null); input.remove(); });
    document.body.append(input);
    input.click();
  });
}

/** The form of a saved prompt: one field per variable; "Insert" puts the filled text in the message box. */
export function openPromptForm(prompt, onInsert) {
  const variables = promptVariables(prompt.text);
  if (!variables.length) { onInsert(prompt.text); return; }
  const { close, body, footer } = openDialog({ title: prompt.title || `/${prompt.name}` });
  const inputs = {};
  body.append(el("div.form-grid", {}, variables.map((variable) => {
    inputs[variable.name] = el("input", { value: variable.default, placeholder: variable.required ? t("required") : "" });
    return el("label.form-field", {}, [variable.name, inputs[variable.name]]);
  })));
  footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
    text: t("Insert"),
    onclick: () => {
      const values = Object.fromEntries(Object.entries(inputs).map(([name, input]) => [name, input.value]));
      const filled = fillPrompt(prompt.text, values);
      if (filled.missing) return showToast(t("Missing values: {names}", { names: filled.missing.join(", ") }), { error: true });
      close();
      onInsert(filled.text);
    },
  }));
}

export class LibraryPanel {
  /** @param {{ client, composer, onOpenConversation: (id) => void, onChanged: () => void }} options */
  constructor({ client, composer, onOpenConversation, onChanged }) {
    this.client = client;
    this.composer = composer;
    this.onOpenConversation = onOpenConversation;
    this.onChanged = onChanged || (() => {});
    // The agents pill ("Agents-L" caret) asks for the library this way
    document.addEventListener("carlegid:open-library", (event) => this.open(event.detail?.tab || "agents"));
  }

  get owner() {
    return appState.get("config")?.access?.owner !== false;
  }

  open(tab = "agents") {
    const { close, body } = openDialog({ title: t("Library"), wide: true });
    this.close = close;
    const content = el("div");
    const tabs = [["agents", mark("Agents")], ["prompts", mark("Prompts")], ["recipes", mark("Recipes")]];
    const buttons = tabs.map(([id, label]) => el("button.button.small", {
      text: t(label), "aria-pressed": String(id === tab), onclick: () => show(id),
    }));
    const show = (id) => {
      buttons.forEach((button, index) => button.setAttribute("aria-pressed", String(tabs[index][0] === id)));
      clear(content);
      if (id === "agents") this.renderAgents(content);
      else if (id === "prompts") this.renderPrompts(content);
      else this.renderRecipes(content);
    };
    body.append(el("div.form-row", { role: "tablist" }, buttons), content);
    show(tab);
  }

  // ------------------------------------------------------------------ agents
  async renderAgents(section) {
    const conversationId = appState.get("currentConversationId");
    let data;
    try { data = await this.client.agents(conversationId); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    appState.set({ agents: data.agents });
    section.append(el("p.muted", { text: t("Write @name at the start of a message to give it to a custom agent. An agent can only narrow the tools and raise the verification: it never gets a permission you do not have.") }));
    if (!data.enabled) section.append(el("p.error-box", { text: t("Custom agents are off (agent.custom_agents in the settings).") }));
    for (const agent of data.agents) {
      const score = el("div.memory-item-meta");             // the agent's evaluation (owner): the last mean, a run's progress
      const source = agent.source === "assistant" ? t("assistant") : `${agent.source === "project" ? t("project file") : t("home file")}: ${agent.path}`;
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: `${agent.emoji ? `${agent.emoji} ` : ""}@${agent.name}` }),
          el("span.memory-type", { text: source }),
          el("div.memory-item-actions", {}, [
            el("button.button.small", { text: t("Use"), onclick: () => { this.close(); this.composer.setText(`@${agent.name} `); } }),
            el("button.icon-button", { title: t("Export as an agent file"), onclick: async () => {
              try { download(`${agent.name}.md`, await this.client.exportAgent(agent.name, conversationId)); }
              catch (error) { showToast(error.message, { error: true }); }
            } }, [icon(ICONS.download)]),
            this.owner ? el("button.button.small", { text: t("Evaluate"), title: t("Runs the agent on the tasks of data/agent_evals/{name}.jsonl and scores its answers", { name: agent.name }),
              onclick: () => this.evaluate(agent.name, score) }) : null,
          ]),
        ]),
        el("div.memory-item-description", { text: agent.description || "" }),
        el("div.memory-item-meta", { text: [
          agent.model ? t("Model: {model}", { model: agent.model }) : "",
          agent.tools === null ? t("Tools: all of yours") : t("Tools: {tools}", { tools: agent.tools.join(", ") || t("none") }),
          agent.verification ? t("Verification at least: {level}", { level: t(agent.verification) }) : "",
          agent.collection ? t("Documents: {collection}", { collection: agent.collection }) : "",
        ].filter(Boolean).join(" · ") }),
        agent.ignored?.length ? el("div.memory-item-meta", { text: t("Not used: {items}", { items: agent.ignored.join(", ") }) }) : null,
        score,
      ]));
      if (this.owner) this.lastScore(agent.name, score);
    }
    if (!data.agents.length) section.append(el("p.muted", { text: t("No custom agents yet: create an assistant in Settings or add agent files to .agents/agents of a project.") }));
    for (const error of data.errors || []) {
      section.append(el("p.error-box", { text: t("Agent file not used: {path} ({error})", { path: error.path, error: error.error }) }));
    }
    if (this.owner) {
      section.append(el("button.button", { style: "margin-top:10px", onclick: async () => {
        const text = await readFile(".md,text/markdown,text/plain");
        if (!text) return;
        try {
          const result = await this.client.importAgent(text);
          showToast(t("Assistant created: {name}", { name: result.assistant.label }));
          this.onChanged();
          clear(section);
          this.renderAgents(section);
        } catch (error) { showToast(error.message, { error: true }); }
      } }, [icon(ICONS.plus), t("Import an agent file as an assistant")]));
    }
  }

  /** The last evaluation's mean of an agent (owner; nothing when it was never evaluated). */
  async lastScore(name, box) {
    try {
      const { evaluations } = await this.client.request(`/api/agents/${encodeURIComponent(name)}/evals`);
      if (evaluations.length) box.textContent = t("Last evaluation: {score} on {count} tasks ({when})", {
        score: `${Math.round(evaluations[0].mean * 100)}%`, count: evaluations[0].tasks.length, when: evaluations[0].started_at });
    } catch { /* no score shown */ }
  }

  /** An evaluation in the background, its progress in `box` until the mean. */
  async evaluate(name, box) {
    let job;
    try { ({ job } = await this.client.request(`/api/agents/${encodeURIComponent(name)}/eval`, { method: "POST" })); }
    catch (error) { showToast(error.message, { error: true }); return; }
    const poll = async () => {
      let state;
      try { state = await this.client.request(`/api/agents/eval/${encodeURIComponent(job)}`); } catch { return; }
      if (state.state === "running") {
        box.textContent = t("Evaluating: {done} of {total} tasks", { done: state.done, total: state.total || "?" });
        setTimeout(poll, 2000);
      } else if (state.state === "finished") {
        box.textContent = t("Evaluation: {score} on {count} tasks", { score: `${Math.round(state.result.mean * 100)}%`, count: state.result.tasks.length });
      } else {
        box.textContent = "";
        showToast(state.error || t("The evaluation failed"), { error: true });
      }
    };
    poll();
  }

  // ------------------------------------------------------------------ prompts
  async renderPrompts(section) {
    let prompts;
    try { prompts = await this.client.savedPrompts(); } catch (error) { section.append(el("p.error-box", { text: error.message })); return; }
    appState.set({ savedPrompts: prompts });
    const refresh = () => { clear(section); this.renderPrompts(section); };
    section.append(el("p.muted", { text: t("Saved prompts are yours only. Write {{name}} for a value to fill in, {{name|default}} for an optional one; type /name in the message box to use one.") }));
    for (const prompt of prompts) {
      section.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: `/${prompt.name}` }),
          el("span.memory-type", { text: t("version {version}", { version: prompt.version }) }),
          el("div.memory-item-actions", {}, [
            el("button.button.small", { text: t("Use"), onclick: () => { this.close(); openPromptForm(prompt, (text) => this.composer.setText(text)); } }),
            el("button.icon-button", { title: t("Edit"), onclick: () => this.editPrompt(prompt, refresh) }, [icon(ICONS.edit)]),
            el("button.icon-button", { title: t("Versions"), onclick: () => this.showVersions(prompt, refresh) }, [icon(ICONS.undo)]),
            el("button.icon-button", { title: t("Delete"), onclick: async () => {
              if (!await confirmDialog(t("Delete the prompt?"), `/${prompt.name}`, t("Delete"), true)) return;
              try { await this.client.deletePrompt(prompt.id); refresh(); } catch (error) { showToast(error.message, { error: true }); }
            } }, [icon(ICONS.trash)]),
          ]),
        ]),
        el("div.memory-item-description", { text: prompt.title || "" }),
        el("div.memory-item-content", { text: prompt.text }),
      ]));
    }
    section.append(el("button.button", { style: "margin-top:10px", onclick: () => this.editPrompt(null, refresh) },
      [icon(ICONS.plus), t("New prompt")]));
  }

  editPrompt(prompt, refresh) {
    const { close, body, footer } = openDialog({ title: prompt ? t("Edit prompt") : t("New prompt") });
    const name = el("input", { value: prompt?.name || "", placeholder: t("e.g. bug-report (used as /bug-report)") });
    const title = el("input", { value: prompt?.title || "" });
    const text = el("textarea", { value: prompt?.text || "", rows: 8, placeholder: t("e.g. Find the bug in {{file}} that causes {{symptom}}") });
    body.append(el("div.form-grid", {}, [
      el("label.form-field", {}, [t("Name"), name]),
      el("label.form-field", {}, [t("Title"), title]),
      el("label.form-field", {}, [t("Text"), text]),
    ]));
    footer.append(el("button.button", { text: t("Cancel"), onclick: close }), el("button.button.primary", {
      text: t("Save"),
      onclick: async () => {
        const payload = { name: name.value.trim() || title.value.trim(), title: title.value.trim(), text: text.value };
        try {
          if (prompt) await this.client.updatePrompt(prompt.id, payload);
          else await this.client.createPrompt(payload);
          close();
          refresh();
        } catch (error) { showToast(error.message, { error: true }); }
      },
    }));
  }

  async showVersions(prompt, refresh) {
    let full;
    try { full = await this.client.savedPrompt(prompt.id); } catch (error) { showToast(error.message, { error: true }); return; }
    const { close, body } = openDialog({ title: t("Versions of /{name}", { name: prompt.name }), wide: true });
    for (const version of full.versions) {
      body.append(el("div.memory-item", {}, [
        el("div.memory-item-header", {}, [
          el("span.memory-item-name", { text: t("version {version}", { version: version.version }) }),
          el("span.muted", { text: String(version.created_at || "").slice(0, 16).replace("T", " ") }),
          version.version === full.version ? el("span.memory-type", { text: t("current") }) : el("div.memory-item-actions", {}, [
            el("button.button.small", { text: t("Restore"), onclick: async () => {
              try { await this.client.restorePrompt(prompt.id, version.version); close(); refresh(); }
              catch (error) { showToast(error.message, { error: true }); }
            } }),
          ]),
        ]),
        el("div.memory-item-content", { text: version.text }),
      ]));
    }
  }

  // ------------------------------------------------------------------ recipes
  renderRecipes(section) {
    const text = el("textarea", { rows: 10, placeholder: t("Paste a recipe (YAML) or open a file") });
    const result = el("div");
    section.append(
      el("p.muted", { text: t("A recipe is a reusable task with parameters. Its extensions only narrow the tools you already have; its checks run in the sandbox after the work, and failed checks give CarlEgid another try.") }),
      text,
      el("div.form-row", {}, [
        el("button.button", { text: t("Open a file"), onclick: async () => { const value = await readFile(".yaml,.yml,.json"); if (value) text.value = value; } }),
        el("button.button.primary", { text: t("Check"), onclick: () => this.checkRecipe(text.value, result) }),
      ]),
      result,
    );
    // Owner: the recipe files of data/recipes (installed by the packages), one click puts one in the box
    if (this.owner) {
      this.client.recipeFiles().then((files) => {
        if (!files.length) return;
        section.insertBefore(el("div.form-row", {}, files.map((file) => el("button.button.small", {
          text: file.title || file.file, title: file.error || file.description || file.file, disabled: Boolean(file.error),
          onclick: () => { text.value = file.text; this.checkRecipe(file.text, result); },
        }))), text);
      }).catch(() => {});
    }
  }

  async checkRecipe(recipeText, result) {
    clear(result);
    let recipe;
    try { recipe = await this.client.validateRecipe(recipeText); } catch (error) { result.append(el("p.error-box", { text: error.message })); return; }
    result.append(el("h3", { text: recipe.title }), recipe.description ? el("p", { text: recipe.description }) : null);
    const facts = [];
    for (const extension of recipe.extensions) {
      facts.push(`${extension.status === "mapped" ? "✓" : "✗"} ${extension.name}: ${extension.detail}`);
    }
    for (const command of recipe.checks) facts.push(`${t("Check")}: ${command}`);
    if (recipe.on_failure) facts.push(`${t("Cleanup before a retry")}: ${recipe.on_failure}`);
    if (recipe.checks.length) facts.push(t("Retries: {count}", { count: recipe.max_retries }));
    if (facts.length) result.append(el("ul", {}, facts.map((fact) => el("li", { text: fact }))));
    if (recipe.report.length) {
      result.append(el("p.muted", { text: t("Not used by CarlEgid:") }), el("ul", {}, recipe.report.map((line) => el("li", { text: line }))));
    }
    const inputs = {};
    const fields = recipe.parameters.map((parameter) => {
      inputs[parameter.key] = parameter.input_type === "select"
        ? el("select", {}, parameter.options.map((option) => el("option", { value: option, text: option, selected: option === parameter.default })))
        : el("input", { value: parameter.default ?? "", type: parameter.input_type === "number" ? "number" : parameter.input_type === "date" ? "date" : "text",
          placeholder: parameter.required ? t("required") : "" });
      return el("label.form-field", { title: parameter.description }, [`${parameter.key}${parameter.description ? ` — ${parameter.description}` : ""}`, inputs[parameter.key]]);
    });
    if (fields.length) result.append(el("div.form-grid", {}, fields));
    result.append(el("button.button.primary", {
      text: t("Run in a new chat"),
      onclick: async () => {
        const params = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]));
        try {
          const { conversation_id: conversationId } = await this.client.startRecipe({ recipe: recipeText, params });
          this.close();
          this.onOpenConversation(conversationId);
        } catch (error) { showToast(error.message, { error: true }); }
      },
    }));
  }
}
