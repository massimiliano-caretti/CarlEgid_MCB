/**
 * Settings > Voice: CarlEgid's own voice (the Entity: no persona to choose or edit). "Try the voice" says a sample
 * sentence with the reading voice chosen in General; the pronunciation dictionary (UNS-24) loads its module and
 * strings the first time it opens. Loaded when Settings opens (settings_panel.js), never at start-up.
 */

import { currentLanguage, getAssistantName, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { showToast } from "./toast.js";

export function renderVoiceSettings(body, client) {
  let audio = null;
  const tryButton = el("button.button.small", {
    onclick: async () => {
      const config = appState.get("config") || {};
      const voice = appState.get("preferences").voice || config.default_voice;
      if (audio) audio.pause();
      try {
        const blob = await client.synthesize(t("Hello! I am {name}. This is how I sound.", { name: getAssistantName() }), voice,
          { language: currentLanguage() });
        const url = URL.createObjectURL(blob);
        audio = new Audio(url);
        audio.addEventListener("ended", () => URL.revokeObjectURL(url), { once: true });
        await audio.play();
      } catch (error) {
        showToast(t("Reading aloud failed: {error}", { error: error.message }), { error: true });
      }
    },
  }, [icon(ICONS.speaker), t("Try the voice")]);
  const dictionary = el("details.pronunciation-dictionary", { style: "margin:8px 0" }, [el("summary", { text: t("Pronunciation dictionary") })]);
  dictionary.addEventListener("toggle", async () => {
    if (!dictionary.open || dictionary.dataset.loaded) return;
    dictionary.dataset.loaded = "1";
    const { renderPronunciationEditor } = await import("./pronunciation_editor.js");
    await renderPronunciationEditor(dictionary, client);
  });
  body.append(el("h3", { text: t("Voice") }), el("div.form-row", {}, [tryButton]), dictionary);
}
