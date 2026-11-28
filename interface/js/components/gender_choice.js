/**
 * How CarlEgid speaks of herself: Feminine, Masculine or Neutral (machine) (owner only, /api/assistant/gender,
 * engine/assistant/style/gender_choice.py). Offered in the welcome guide, asked once at the first start when it was
 * never chosen nor configured, and in Settings. The engine saves and applies it from the next answer.
 */

import { getAssistantName, mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { ENTITY_ONLY } from "../state/entity_only.js";

const BASE = "/api/assistant/gender";
const LABELS = {                 // mark(): collected for the catalogs, translated with t() where shown
  feminine: mark("Feminine"),
  masculine: mark("Masculine"),
  machine: mark("Neutral (machine)"),
};
const ORDER = ["masculine", "feminine", "machine"];

/** The three choices as buttons; the one in use is pressed. */
export function genderChoice(client, view, onSaved = () => {}) {
  const row = el("div.form-row", { role: "radiogroup", "aria-label": t("How {assistant} speaks of herself", { assistant: getAssistantName() }) });
  const draw = (current) => {
    row.replaceChildren(...ORDER.map((gender) => el(gender === current ? "button.button.primary" : "button.button", {
      text: t(LABELS[gender]), "aria-pressed": String(gender === current),
      onclick: async () => {
        try {
          const saved = await client.request(BASE, { method: "PUT", body: { gender } });
          draw(saved.gender);
          showToast(t("Saved: from the next answer"));
          onSaved(saved);
        } catch (error) {
          showToast(error.message);
        }
      },
    })));
  };
  draw(view?.gender);
  return row;
}

/** The section of the welcome guide and of Settings. */
export async function renderGenderSection(body, client, { heading = "h3" } = {}) {
  if (ENTITY_ONLY) return;                              // the Entity: its gender is not asked (state/entity_only.js)
  let view = null;
  try { view = await client.request(BASE); } catch (_) { return; }      // not the owner, or an older engine
  body.append(el(heading, { text: t("How {assistant} speaks of herself", { assistant: getAssistantName() }) }),
    el("p.muted", { text: t("The grammatical gender {assistant} uses about herself in the answers. You can change it at any time in Settings.", { assistant: getAssistantName() }) }),
    genderChoice(client, view));
}

/** First start: asked once when the gender was never chosen in the interface nor set in the configuration. */
export async function maybeAskGender(client) {
  if (ENTITY_ONLY) return;                              // the Entity: its gender is not asked (state/entity_only.js)
  const config = appState.get("config") || {};
  if (!config.access?.owner || appState.get("preferences").genderAsked) return;
  let view;
  try { view = await client.request(BASE); } catch (_) { return; }
  if (view.chosen || (view.gender && view.gender !== "neutral")) return;
  appState.setPreference("genderAsked", true);
  const { body, close } = openDialog({ title: t("How {assistant} speaks of herself", { assistant: getAssistantName() }) });
  body.append(el("p.muted", { text: t("The grammatical gender {assistant} uses about herself in the answers. You can change it at any time in Settings.", { assistant: getAssistantName() }) }),
    genderChoice(client, view, () => close()));
}
