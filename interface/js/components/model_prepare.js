/**
 * The model just chosen is loaded at once (POST /api/ollama/power/prepare, engine/app/model_choice.py): the next
 * message finds it ready. The Model pill shows the load (MODEL_PREPARE_EVENT) and the memory clock reads its state
 * again at the end. A help: a refusal (a network user) or an error changes nothing, the message loads the model.
 */

import { t } from "../i18n/index.js";
import { MODEL_POWER_EVENT, MODEL_PREPARE_EVENT } from "./model_events.js";
import { showToast } from "./toast.js";

const TOLD_MS = 1500;                          // a model that was already there needs no second message
let latest = 0;

const tell = (type, detail) => document.dispatchEvent?.(new CustomEvent(type, { detail }));

/** Loads `name` for the next message. Resolves to the engine's answer, null when it could not be asked. */
export async function prepareModel(client, name) {
  const mine = ++latest;
  if (!name || name === "auto") {
    tell(MODEL_PREPARE_EVENT, { active: false });     // an earlier choice still loading is no longer shown
    return null;
  }
  const started = Date.now();
  tell(MODEL_PREPARE_EVENT, { active: true, model: name });
  let answer = null;
  try {
    answer = await client.request("/api/ollama/power/prepare", { method: "POST", body: { model: name } });
  } catch { /* the next message loads it, as before */ }
  if (mine !== latest) return answer;                 // another model was chosen meanwhile
  tell(MODEL_PREPARE_EVENT, { active: false, model: name });
  tell(MODEL_POWER_EVENT, { on: answer?.state === "ready" });
  if (answer?.state === "ready" && Date.now() - started > TOLD_MS) showToast(t("Model ready: {name}", { name }));
  return answer;
}
