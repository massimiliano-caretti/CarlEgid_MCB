// @ts-check
/**
 * Chat options of the model panel (UNS-13; "Chat options" at the bottom of the model menu). Loaded on its first open
 * only (import() from model_selector.js), with its own translations (i18n/pages/chat_options): nothing at start-up.
 *
 *   Preserve reasoning   a browser preference sent with each request (preserve_reasoning, only when on): the earlier
 *                        answers go back to the model with their reasoning. Off = stripped, as always
 *   Sampling             where temperature / top-p / top-k are set (behaviour profiles, personas) and, for the owner,
 *                        what the model card's family defaults would add (agent.family_sampling_chat, off until an A/B)
 *   Base instructions    owner only: chat_options_overrides.js (versioned, back to default)
 *   Chat template        owner only: the same, applied where the backend allows it
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { appState } from "../state/app_state.js";
import { clear, el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { overrideEditor } from "./chat_options_overrides.js";

const SOURCES = { thinking: "thinking_source", non_thinking: "non_thinking_source" };

function reasoningSection() {
  const box = el("input", { type: "checkbox", checked: Boolean(appState.get("preferences").preserveReasoning) });
  box.addEventListener("change", () => appState.setPreference("preserveReasoning", box.checked));
  return el("section.chat-options-section", {}, [
    el("h3", { text: t("Reasoning") }),
    el("label.checkbox-row", {}, [box, t("Preserve reasoning: the earlier answers go back to the model with their reasoning")]),
    el("p.muted", { text: t("Off (the default): only the answers are kept, as always. On: longer prompts; the model's chat template decides how the earlier reasoning is shown to it.") }),
  ]);
}

const valuesText = (options) => Object.entries(options || {}).map(([key, value]) => `${key} ${value}`).join(" · ");

function samplingSection(info) {
  const rows = [el("p.muted", { text: t("Temperature, top-p and top-k are set in the behaviour profiles and the personas (Settings). An empty field leaves the model's own value.") })];
  const family = info?.family_sampling;
  if (family) {
    rows.push(el("p", { text: family.enabled
      ? t("Model card defaults for chat turns: on (agent.family_sampling_chat).")
      : t("Model card defaults for chat turns: off until an A/B (agent.family_sampling_chat). With it on they would add:") }));
    for (const mode of ["thinking", "non_thinking"]) {
      const values = valuesText(family[mode]);
      rows.push(el("div.model-option-meta", { text: `${mode === "thinking" ? t("Thinking") : t("Not thinking")}: ${values || t("no row for this model")}${family[SOURCES[mode]] ? ` (${family[SOURCES[mode]]})` : ""}` }));
    }
    if (Object.keys(family.model_own || {}).length) {
      rows.push(el("div.model-option-meta", { text: t("Kept from the model's own package: {values}", { values: valuesText(family.model_own) }) }));
    }
  }
  return el("section.chat-options-section", {}, [el("h3", { text: t("Sampling") }), ...rows]);
}

function modelLine(info) {
  const parts = [info.quantization ? t("Quantisation {value}", { value: info.quantization }) : t("Quantisation not stated"),
    info.fine_tuned ? t("Fine-tuned ({how})", { how: info.fine_tuned }) : null].filter(Boolean);
  return el("p.muted", { text: parts.join(" · ") });
}

/** The owner's part for one model (loaded when the model is chosen). */
async function ownerPart(client, holder, name) {
  clear(holder);
  holder.append(el("p.muted", { text: t("Loading...") }));
  let info;
  try {
    info = await client.request(`/api/models/chat-options?name=${encodeURIComponent(name)}`);
  } catch (error) {
    clear(holder);
    holder.append(el("p.error-box", { text: error.message }));
    return;
  }
  const reload = () => ownerPart(client, holder, name);
  clear(holder);
  holder.append(modelLine(info), samplingSection(info),
    overrideEditor(client, info, "system_prompt", reload), overrideEditor(client, info, "chat_template", reload));
}

/** Opens the dialog for the model chosen in the menu ("auto": the owner picks which model to edit). */
export async function openChatOptions(client, current, models) {
  await loadPageCatalog("chat_options");
  const { body } = openDialog(/** @type {any} */ ({ title: t("Chat options"), wide: true }));
  body.append(reasoningSection());
  if (appState.get("config")?.access?.owner === false) {
    body.append(samplingSection(null));
    return;
  }
  const names = models.map((model) => model.name);
  const chosen = names.includes(current) ? current : names[0];
  const holder = el("div.chat-options-owner");
  if (!chosen) {
    body.append(samplingSection(null));
    return;
  }
  const picker = el("select.profile-select", { title: t("Model whose options you edit") },
    names.map((name) => el("option", { value: name, text: name, selected: name === chosen })));
  picker.addEventListener("change", () => ownerPart(client, holder, picker.value));
  body.append(el("div.form-row", {}, [el("label.form-field", {}, [t("Model"), picker])]), holder);
  await ownerPart(client, holder, chosen);
}
