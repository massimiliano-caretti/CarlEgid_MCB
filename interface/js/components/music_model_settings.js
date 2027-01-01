/**
 * Settings > Song generator (owner only, /api/music-model): which ComfyUI generator writes the songs of
 * generate_music. ACE-Step v1 3.5B is the default; ACE-Step 1.5 turbo is the faster alternative. Only a generator
 * whose files are found in ComfyUI's model folders can be chosen: a missing one is shown disabled with what it lacks
 * and where its installation is described. The engine checks and saves the choice
 * (engine/integrations/comfyui/music_choice.py); nothing is installed or downloaded from here.
 */

import { mark, t } from "../i18n/index.js";
import { clear, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/music-model";
const LABELS = {                 // mark(): collected for the catalogs, translated with t() where shown
  ace_step_v1: mark("ACE-Step v1 3.5B (default: steadier vocals, slower)"),
  ace_step_15: mark("ACE-Step 1.5 turbo (about 4 times faster, weaker vocals without its language model)"),
};

/** The option of one generator: its label, disabled (with "not installed") when its files are missing. */
export function generatorOption(generator, current) {
  const label = t(LABELS[generator.id] || generator.id);
  return el("option", {
    value: generator.id, selected: generator.id === current, disabled: !generator.installed,
    text: generator.installed ? label : t("{name} (not installed)", { name: label }),
  });
}

export async function renderMusicModelSettings(container, client) {
  const section = el("div");
  container.append(
    el("h3", { text: t("Song generator") }),
    el("p.muted", { text: t("The model ComfyUI uses to compose songs and music (generate_music). Only the generators installed on this computer can be chosen.") }),
    section,
  );

  const render = (view) => {
    clear(section);
    if (!view.configured) {
      section.append(el("p.muted", { text: t("Music generation is not configured (comfyui.music_model in config/settings.yaml).") }));
      return;
    }
    const select = el("select", { "aria-label": t("Song generator") },
      view.generators.map((generator) => generatorOption(generator, view.current)));
    select.addEventListener("change", async () => {
      select.disabled = true;
      try {
        render(await client.request(BASE, { method: "PUT", body: { generator: select.value } }));
        showToast(t("Song generator saved"));
      } catch (failure) {
        showToast(failure.message, { error: true });
        render(view);
      }
    });
    const hints = view.generators.filter((generator) => !generator.installed).map((generator) =>
      el("p.muted", { text: t("{name} is not installed: missing {files}. Installation: {docs}", {
        name: t(LABELS[generator.id] || generator.id), files: generator.missing.join(", "), docs: generator.install_docs,
      }) }));
    section.append(el("label.form-field", {}, [t("Song generator"), select]), ...hints);
  };

  try {
    render(await client.request(BASE));
  } catch (failure) {
    section.append(el("p.error-box", { text: failure.message }));
  }
}
