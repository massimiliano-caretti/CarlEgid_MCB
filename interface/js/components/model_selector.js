/**
 * Model selector (top left, like ChatGPT).
 * Shows the capabilities of each model and lets the owner import into Ollama
 * the GGUF files found in the models folder (paths.models_dir). Changing model does not lose the context.
 * The owner can also choose the context window of the model (auto / 8k ... / model max): the engine
 * decides the context once per load, so a change reloads the model at the next message.
 */

import { currentLocale, getAssistantName, mark, t, tEngine } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, formatBytes, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { relativeTime } from "./artifacts_api.js";
import { openDialog } from "./dialog.js";
import { prepareModel } from "./model_prepare.js";
import { showToast } from "./toast.js";

function capabilityBadges(model) {
  const badges = el("span.badges");
  if (model.vision) badges.append(el("span.badge.vision", { text: t("vision") }));
  if (model.tools) badges.append(el("span.badge.tools", { text: t("agent") }));
  if (model.thinking) badges.append(el("span.badge.thinking", { text: t("reasoning") }));
  // A LoRA on a base (an Ollama ADAPTER line, a llama.cpp alias with its adapter): engine/llm/catalogue/model_traits.py
  if (model.fine_tuned) badges.append(el("span.badge.finetuned", { text: t("fine-tuned"), title: t("Fine-tuned model ({how})", { how: model.fine_tuned }) }));
  if (model.source === "steered") badges.append(el("span.badge.steered", { text: t("steered"), title: t("Hugging Face model with directional steering (Settings > Steering)") }));
  // UNS-27: a remote model's conversation goes to its provider; an MLX folder runs here on Apple silicon
  if (model.source === "remote" && !model.stays_local) badges.append(el("span.badge.leaves", { text: t("leaves this computer"), title: t("The chat is sent to {provider}", { provider: model.name.split("@").pop() }) }));
  if (model.source === "mlx") badges.append(el("span.badge.mlx", { text: "MLX" }));
  return badges;
}

const TASK_KIND_LABELS = {
  coding: mark("Coding"), documents: mark("Documents"), research: mark("Web research"), tools: mark("Other tools"),
  chat: mark("Chat"),
};

const percent = (value) => (value === null || value === undefined ? "-" : `${Math.round(value * 100)}%`);
const whenText = (seconds) => (seconds ? relativeTime(new Date(seconds * 1000).toISOString(), currentLocale()) : t("last update unknown"));
const part = (value) => (!value || value === "unknown" ? t("unknown") : value);

/** One cell of the measured capability matrix (engine/llm/catalogue/model_tasks.py cell): its state kept apart, its
 * sample size and its freshness; an empty cell reads "untested", a missing count is never shown as zero. */
export function taskCellText(cell, minSamples) {
  if (!cell || cell.state === "untested") return t("untested");
  if (cell.state === "unsupported") return t("unsupported (the model declares no tool calls)");
  const head = cell.state === "verified"
    ? (cell.measured ? t("verified: {rate} success", { rate: percent(cell.success_rate) })
      : t("verified: not enough data for a rate ({n} of {min})", { n: cell.turns, min: minSamples }))
    : cell.state === "failed" ? t("failed") : t("unverified only");
  return `${head} · ${t("n = {n}", { n: cell.n })} · ${whenText(cell.updated_at)}`;
}

/** The matrix's rows (one per weights digest, runtime and context window, never summed) as label / value lines. */
export function taskMatrixRows(tasks) {
  return (tasks?.rows || []).flatMap((row) => [
    [t("Weights {digest}, {runtime}, context {context}", { digest: part(row.digest), runtime: part(row.runtime), context: part(row.context) }),
      whenText(row.updated_at)],
    ...Object.entries(row.cells || {}).map(([kind, cell]) => [`  ${TASK_KIND_LABELS[kind] ? t(TASK_KIND_LABELS[kind]) : kind}`,
      taskCellText(cell, tasks.min_samples)]),
  ]);
}

/** The sections of a measured card (engine/llm/catalogue/model_card.py build_card): a section without data says so. */
export function modelCardSections(card) {
  const section = (title, rows) => el("section.model-card-section", {}, [
    el("h3", { text: title }),
    ...(rows.length ? rows.map(([label, value]) => el("div.model-card-row", {}, [el("span", { text: label }), el("strong", { text: String(value) })]))
      : [el("p.muted", { text: t("Not measured yet") })]),
  ]);
  const calls = card.tool_calls || {};
  const profile = card.profile || {};
  const callRows = calls.calls ? [
    [t("Tool calls seen"), calls.calls],
    [t("Native"), percent(calls.native)], [t("Repaired"), percent(calls.repaired)], [t("Invalid"), percent(calls.invalid)],
    ...Object.entries(calls.outcomes || {}).sort().map(([outcome, count]) => [outcome, count]),
    ...Object.entries(calls.formats || {}).sort().map(([format, count]) => [t("text format {format}", { format }), count]),
    [t("Judgement"), !calls.measured ? t("too few calls (at least {n})", { n: calls.min_samples })
      : profile.weak ? t("weak at tool calls") : t("reliable at tool calls")],
  ] : [];
  // Of its last steps that offered tools, the share that called one (engine/llm/catalogue/tool_reliability.py)
  const reliability = card.tool_reliability || {};
  if (reliability.calls) {
    callRows.push([t("Tool-call reliability"), reliability.measured
      ? `${percent(reliability.reliability)} (${reliability.called}/${reliability.calls})`
      : t("too few calls (at least {n})", { n: reliability.min_calls })]);
  }
  const edits = card.edits || {};
  const editRows = (edits.accepted || edits.rejected) ? [
    [t("Edits accepted"), edits.accepted], [t("Edits rejected"), edits.rejected], [t("Rejected"), percent(edits.reject_rate)],
    ...Object.entries(edits.tools || {}).sort().map(([tool, [ok, failed]]) => [tool, `${ok} / ${failed}`]),
  ] : [];
  const speeds = card.speeds;
  const speedRows = speeds ? [
    [t("Prompt reading (tokens/s)"), speeds.prefill_tps ? Math.round(speeds.prefill_tps) : "-"],
    [t("Generation (tokens/s)"), speeds.gen_tps ? Math.round(speeds.gen_tps) : "-"],
    [t("Turns measured"), speeds.turns],
  ] : [];
  const context = card.context || {};
  const contextRows = [
    ...(context.decision?.num_ctx ? [[t("Context in use"), `${Math.round(context.decision.num_ctx / 1024)}k`]] : []),
    ...(context.decision?.cost_source ? [[t("Memory cost"), contextCostText(context.decision.cost_source, context.decision.cost_kb_per_token)]] : []),
    ...(context.calibrations || []).map((entry) => [entry.key, t("{n} calibration points", { n: entry.points })]),
  ];
  const benchRows = [
    ...(card.coding_bench ? [[t("Coding benchmark {run}", { run: card.coding_bench.label || card.coding_bench.run }),
      `${percent(card.coding_bench.pass_rate)} (${card.coding_bench.tasks})`],
    ...Object.entries(card.coding_bench.by_category || {}).map(([category, rate]) => [`  ${category}`, percent(rate)])] : []),
    ...(card.eval ? [[t("Capability eval {file}", { file: card.eval.file }), `${card.eval.passed}/${card.eval.total} (${percent(card.eval.pass_rate)})`]] : []),
  ];
  // Measured capability matrix (engine/llm/catalogue/model_tasks.py, EV-8): one block per weights / runtime / context
  const taskRows = taskMatrixRows(card.tasks);
  return [
    el("p.muted", { text: t("Measured on this computer ({machine}). These numbers are only used to adapt CarlEgid to the model.", { machine: card.machine }) }),
    section(t("Success per kind of task"), taskRows),
    section(t("Tool calls"), callRows),
    ...(profile.weak ? [el("p.model-warning", { text: profile.reasons.join("; ") })] : []),
    section(t("Edits"), editRows),
    section(t("Speed"), speedRows),
    section(t("Context"), contextRows),
    section(t("Benchmarks"), benchRows),
  ];
}

/** Models you can chat with: Ollama ones and the optional steered ones (engine/llm/activation_steering). */
/** How the memory cost of the context was obtained: measured on this computer, or estimated (engine/llm/context/context_calibration.py). */
export function contextCostText(source, kbPerToken) {
  return source === "calibrated"
    ? t("Memory cost of the context: measured on this computer ({kb} KB per token)", { kb: kbPerToken })
    : t("Memory cost of the context: estimated from the model (not measured yet)");
}

function isChatModel(model) {
  // llamacpp: a GGUF CarlEgid serves itself (llamacpp.local_models); remote: the owner's endpoints and providers; mlx: Apple silicon
  return ["ollama", "steered", "llamacpp", "remote", "mlx"].includes(model.source);
}

export class ModelSelector {
  constructor(client) {
    this.client = client;
    this.root = document.getElementById("model-selector");
    this.dropdown = null;
    this.contextOverrides = {};          // model (or "*") -> 8192 | ... | "max" (missing = auto)
    this.contextDecisions = {};          // model -> {num_ctx, limit, reason (+ _key/_params), note}: context in use and why
    this.measured = {};                  // model -> {weak, measured, calls, invalid, repaired, reasons} (GET /api/models/cards)
    appState.on("models", () => this.render());
    appState.on("preferences", () => this.render());
    appState.on("loadedModels", () => this.render());     // Auto names the model loaded now
    document.addEventListener("click", (event) => {
      if (this.dropdown && !this.root.contains(event.target)) this.closeDropdown();
    });
  }

  /** Model actually used: the preferred one if installed, otherwise the default or the first available. */
  currentModelName() {
    const router = appState.get("config")?.router;
    const preferred = appState.get("preferences").model;
    if (router && (preferred === "auto" || !preferred)) return "auto";
    const models = appState.get("models").filter(isChatModel);
    if (!models.length) return appState.get("preferences").model || appState.get("config")?.default_model;
    const candidates = [appState.get("preferences").model, appState.get("config")?.default_model];
    const chosen = candidates.find((name) => models.some((m) => m.name === name));
    return chosen || models[0].name;
  }

  isInstalled(name) {
    if (name === "auto") return Boolean(appState.get("config")?.router);
    return appState.get("models").some((m) => isChatModel(m) && m.name === name);
  }

  /** The installed models that can chat here (the "/model" command lists them). */
  chatModels() {
    return appState.get("models").filter(isChatModel);
  }

  /** The list was opened: a model pulled or removed outside CarlEgid shows up (the engine compares the names). */
  async checkInstalled() {
    try {
      const models = await this.client.models({ check: true });
      const names = (list) => (list || []).map((m) => m.name).sort().join("|");
      if (names(models) !== names(appState.get("models"))) appState.set({ models });
    } catch (_) { /* the list shown stays as it was */ }
  }

  async reload(refresh = false) {
    try {
      const owner = appState.get("config")?.access?.owner !== false;   // the full refresh belongs to the owner
      const models = refresh && owner ? await this.client.refreshModels() : await this.client.models();
      appState.set({ models });
    } catch (error) {
      showToast(t("Models not available: {error}", { error: error.message }), { error: true });
    }
  }

  /** The button's text: the chosen model, or with Auto the model loaded now ("Auto · qwen3.5:4b"). */
  shownName() {
    const name = this.currentModelName();
    if (name !== "auto") return name || t("no model");
    const loaded = appState.get("loadedModels") || [];
    return loaded.length ? `${t("Auto")} · ${loaded.join(", ")}` : t("Auto");
  }

  render() {
    clear(this.root);
    const shown = this.shownName();
    const button = el("button.model-selector-button", {
      title: t("Model: {name}", { name: shown }),
      onclick: (event) => { event.stopPropagation(); this.toggleDropdown(); } }, [
      el("span", { text: getAssistantName() }),
      el("span.model-name", { text: shown }),
      icon(ICONS.chevronDown),
    ]);
    this.root.append(button);
    if (this.dropdown) this.root.append(this.buildDropdown());
  }

  toggleDropdown() {
    if (this.dropdown) this.closeDropdown();
    else { this.dropdown = true; this.render(); this.loadContextChoices(); this.checkInstalled(); }
  }

  async loadContextChoices() {
    if (appState.get("config")?.engine_selector) {   // the model's engine (engines.selector): model_engine_choice.js, on demand
      import("./model_engine_choice.js").then(({ EngineChoice }) => (this.engines ||= new EngineChoice(this.client,
        () => this.dropdown && this.render())).load(this.currentModelName())).catch(() => {});
    }
    try {
      const { overrides, decisions } = await this.client.request("/api/models/context");
      this.contextOverrides = overrides || {};
      this.contextDecisions = decisions || {};
      if (this.dropdown) this.render();
    } catch {
      /* older engine: no context menu */
    }
    try {
      this.measured = (await this.client.request("/api/models/cards")) || {};
      if (this.dropdown) this.render();
    } catch {
      /* older engine: no measured cards */
    }
  }

  /** A model measured weak at tool calls on this computer (only after enough calls: before, nothing is shown). */
  weakBadge(name) {
    const profile = this.measured[name];
    if (!profile?.weak) return null;
    return el("span.badge.weak", {
      text: t("weak tool calls"),
      title: t("Measured on this computer over {calls} tool calls: {invalid}% invalid, {repaired}% repaired. CarlEgid adds examples and accepts more call formats for it.", {
        calls: profile.calls, invalid: Math.round(profile.invalid * 100), repaired: Math.round(profile.repaired * 100) }),
    });
  }

  /** The measured tool-call reliability of a model on this computer (shown only once enough steps were measured). */
  reliabilityLine(name) {
    const value = this.measured[name]?.tool_reliability;
    if (value === null || value === undefined) return null;
    return el("div.model-option-meta", { text: t("Tool-call reliability {percent}%", { percent: Math.round(value * 100) }) });
  }

  /** The "measured card" opener of a model (a span: a button cannot sit inside the option button). */
  cardOpener(name) {
    const open = (event) => { event.stopPropagation(); event.preventDefault(); this.openCard(name); };
    return el("span.model-card-open", {
      role: "button", tabindex: "0", title: t("Measured card"), "aria-label": t("Measured card"), text: "ⓘ",
      onclick: open, onkeydown: (event) => { if (event.key === "Enter" || event.key === " ") open(event); },
    });
  }

  /** What CarlEgid measured about the model on this computer (GET /api/models/card). */
  async openCard(name) {
    const { body } = openDialog({ title: t("Measured card: {model}", { model: name }), wide: true });
    body.append(el("p.muted", { text: t("Loading...") }));
    let card;
    try {
      card = await this.client.request(`/api/models/card?name=${encodeURIComponent(name)}`);
    } catch (error) {
      clear(body);
      body.append(el("p", { text: error.message }));
      return;
    }
    clear(body);
    body.append(...modelCardSections(card));
  }

  /** Context window of the current model ("Auto" model: the choice for every model). Owner only. */
  contextSection(current) {
    if (appState.get("config")?.access?.owner === false || !current) return null;
    const key = current === "auto" ? "*" : current;
    const model = appState.get("models").find((m) => m.name === current);
    const chosen = String(this.contextOverrides[key] ?? "auto");
    const options = [["auto", t("Automatic")], ["8192", "8k"], ["16384", "16k"], ["32768", "32k"], ["65536", "64k"],
      ["max", model?.context_length ? t("Model max ({size}k)", { size: Math.round(model.context_length / 1024) }) : t("Model max")]];
    const select = el("select.profile-select", { title: t("Context window: how much of the conversation the model reads at once. Larger = more memory (VRAM)") },
      options.map(([value, label]) => el("option", { value, text: label, selected: value === chosen })));
    select.addEventListener("change", () => this.setContext(key, select.value, select, chosen));
    return el("div.model-option", {}, [
      el("div.model-option-main", {}, [
        el("div.model-option-name", { text: current === "auto" ? t("Every model without its own choice") : current }),
        el("div.model-option-meta", { text: t("Decided once per load: a change reloads the model") }),
        ...this.contextDecisionLines(current),
      ]),
      select,
    ]);
  }

  /** The context the model uses now and why (adaptive window, YaRN warning), when the engine decided one. */
  contextDecisionLines(current) {
    const decision = this.contextDecisions[current];
    if (!decision?.num_ctx) return [];
    const reason = tEngine(decision.reason || "", decision.reason_key, decision.reason_params);
    const lines = [el("div.model-option-meta", {
      text: t("In use: {size}k tokens · {reason}", { size: Math.round(decision.num_ctx / 1024), reason }),
    })];
    if (decision.cost_source) lines.push(el("div.model-option-meta", { text: contextCostText(decision.cost_source, decision.cost_kb_per_token) }));
    if (decision.note) lines.push(el("div.model-option-meta", { text: tEngine(decision.note, decision.note_key, decision.note_params) }));
    return lines;
  }

  async setContext(key, value, select, previous) {
    if (!window.confirm(t("Changing the context window reloads the model at the next message (a few seconds, and its prompt cache is lost). Continue?"))) {
      select.value = previous;
      return;
    }
    try {
      const result = await this.client.request("/api/models/context", { method: "POST", body: { model: key, context: value } });
      if (result.context === "auto") delete this.contextOverrides[key];
      else this.contextOverrides[key] = result.context;
      for (const warning of result.warnings || []) showToast(warning, { error: result.fit?.fits === false });
      if (!(result.warnings || []).length) showToast(t("Context window: {value}", { value: select.selectedOptions[0]?.textContent || value }));
    } catch (error) {
      select.value = previous;
      showToast(error.message, { error: true });
    }
  }

  closeDropdown() {
    this.dropdown = null;
    this.render();
  }

  buildDropdown() {
    const models = appState.get("models");
    const ready = this.chatModels();
    const importable = models.filter((m) => m.source === "importable");
    const convertible = models.filter((m) => m.source === "convertible");     // model_folders.scan (UNS-27)
    const current = this.currentModelName();
    const dropdown = el("div.dropdown", { onclick: (event) => event.stopPropagation() });

    const router = appState.get("config")?.router;
    if (router) {
      dropdown.append(el("button.model-option", { onclick: () => this.select("auto") }, [
        el("div.model-option-main", {}, [
          el("div.model-option-name", {}, [t("Auto (recommended)"), el("span.badges", {}, [el("span.badge.tools", { text: "router" })])]),
          el("div.model-option-meta", {
            text: t("Conversation: {fast} · Complex tasks: {agent}", { fast: router.fast_model, agent: router.agent_model }),
          }),
          this.measured[router.agent_model]?.weak
            ? el("div.model-option-meta.model-warning", {
              text: t("Warning: {agent}, the model of complex tasks, is measured weak at tool calls on this computer ({invalid}% invalid). Consider another agent model in Settings.", {
                agent: router.agent_model, invalid: Math.round(this.measured[router.agent_model].invalid * 100) }),
            })
            : null,
        ]),
        current === "auto" ? el("span.check", {}, [icon(ICONS.check)]) : null,
      ]));
    }
    dropdown.append(el("div.dropdown-section-title", { text: t("Specific models - the context of the chat is kept") }));
    for (const model of ready) {
      const contextSize = model.context_length ? t("{size}k context", { size: Math.round(model.context_length / 1024) }) : null;
      const meta = [model.parameter_size, model.quantization, contextSize].filter(Boolean).join(" · ");
      dropdown.append(el("button.model-option", { onclick: () => this.select(model.name) }, [
        el("div.model-option-main", {}, [
          el("div.model-option-name", {}, [model.name, capabilityBadges(model), this.weakBadge(model.name)]),
          el("div.model-option-meta", { text: meta }),
          this.reliabilityLine(model.name),
        ]),
        model.source === "ollama" ? this.cardOpener(model.name) : null,
        model.name === current ? el("span.check", {}, [icon(ICONS.check)]) : null,
      ]));
    }

    // Importing models into Ollama is an operation of the owner
    if (importable.length && appState.get("config")?.access?.owner !== false) {
      dropdown.append(el("div.dropdown-section-title", { text: t("From the models folder (to be imported)") }));
      for (const model of importable) {
        const importButton = el("button.button.small", { text: t("Import") });
        importButton.addEventListener("click", () => this.importModel(model.name, importButton));
        dropdown.append(el("div.model-option", {}, [
          el("div.model-option-main", {}, [
            el("div.model-option-name", { text: model.name }),
            el("div.model-option-meta", { text: formatBytes(model.size_bytes) }),
          ]),
          importButton,
        ]));
      }
    }
    if (convertible.length && appState.get("config")?.access?.owner !== false) {
      dropdown.append(el("div.dropdown-section-title", { text: t("Hugging Face folders (converted once, with your consent)") }));
      for (const model of convertible) {
        dropdown.append(el("div.model-option", {}, [
          el("div.model-option-main", {}, [el("div.model-option-name", { text: model.name }),
            el("div.model-option-meta", { text: [model.parameter_size, model.quantization, formatBytes(model.size_bytes)].filter(Boolean).join(" · ") })]),
          el("button.button.small", { text: t("Convert..."), onclick: () => this.openConversion(model.name) }),
        ]));
      }
    }
    dropdown.append(...(this.engines?.section(current) || []));
    const context = this.contextSection(current);
    if (context) dropdown.append(el("div.dropdown-section-title", { text: t("Context window") }), context);
    // Preserve reasoning, sampling, the owner's base instructions and chat template (chat_options_dialog.js, loaded on demand)
    dropdown.append(el("button.model-option", { onclick: () => this.openChatOptions(current, ready) }, [icon(ICONS.sliders), t("Chat options")]));
    dropdown.append(el("button.model-option", { onclick: () => this.reload(true) }, [icon(ICONS.refresh), t("Refresh the list of models")]));
    return dropdown;
  }

  async openChatOptions(current, models) {
    this.closeDropdown();
    try {
      const { openChatOptions } = await import("./chat_options_dialog.js");
      await openChatOptions(this.client, current, models);
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  async openConversion(name) {
    this.closeDropdown();
    try {
      const { openConversionDialog } = await import("./model_sources_convert.js");
      await openConversionDialog(this.client, name, () => this.reload(true));
    } catch (error) {
      showToast(error.message, { error: true });
    }
  }

  select(name) {
    appState.setPreference("model", name);
    this.closeDropdown();
    showToast(t("Active model: {name}", { name }));
    prepareModel(this.client, name);           // loaded now, not at the next message
  }

  async importModel(name, button) {
    button.disabled = true;
    button.textContent = t("Importing...");
    try {
      await this.client.importModel(name);
      showToast(t("Model imported: {name}", { name }));
      await this.reload(true);
    } catch (error) {
      showToast(t("Import failed: {error}", { error: error.message }), { error: true });
      button.disabled = false;
      button.textContent = t("Import");
    }
  }
}
