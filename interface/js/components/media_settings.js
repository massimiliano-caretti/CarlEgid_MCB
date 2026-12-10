// @ts-check
/**
 * Settings > Generated media (owner only; settings_panel.js loads it when Settings opens). The switch of the
 * machine-readable "AI-generated" mark (media.ai_mark, on by default; GET / PUT /api/media/ai-mark,
 * engine/storage/ai_mark.py; EU AI Act Art. 50(2)): off leaves only the owner's own generations unmarked, for his
 * personal use, and a line under the switch says who must then label what is shared. A network user's generations
 * are always marked, whatever the switch says. With the media feature, the song generator follows
 * (music_model_settings.js).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const ENDPOINT = "/api/media/ai-mark";

/**
 * @param {HTMLElement} container
 * @param {any} client
 * @param {(feature: string) => boolean} on
 */
export async function renderMediaSettings(container, client, on) {
  const box = el("div.ai-mark-settings");
  container.append(box);
  const render = (/** @type {{on: boolean}} */ state) => {
    const toggle = el("input", { type: "checkbox", id: "ai-mark" });
    toggle.checked = Boolean(state.on);
    toggle.addEventListener("change", async () => {
      toggle.disabled = true;
      try {
        const next = await client.request(ENDPOINT, { method: "PUT", body: { on: toggle.checked } });
        showToast(next.on ? t("Your generated files are marked as AI-generated")
          : t("Your own generated files are no longer marked"));
        render(next);
      } catch (error) {
        showToast(error.message, { error: true });
        toggle.checked = !toggle.checked;
        toggle.disabled = false;
      }
    });
    box.replaceChildren(
      el("h3", { text: t("Generated media") }),
      el("p.muted", { text: t("Generated images, videos, music and speech carry a machine-readable \"AI-generated\" mark in their metadata: no visible watermark, the picture and the sound stay the same. The files of people on the network are always marked.") }),
      el("label.toggle-row", {}, [toggle, " ", t("Mark my own generated files as AI-generated")]),
      ...(state.on ? [] : [el("p.ai-mark-note", {
        text: t("Personal use only: if you share these files, say yourself that they are AI-generated.") })]),
    );
  };
  try {
    render(await client.request(ENDPOINT));
  } catch { box.remove(); }                         // an older engine: no switch
  if (on("media")) {
    const { renderMusicModelSettings } = await import("./music_model_settings.js");
    await renderMusicModelSettings(container, client);   // song generator: ACE-Step v1 (default) or 1.5 turbo
  }
}
