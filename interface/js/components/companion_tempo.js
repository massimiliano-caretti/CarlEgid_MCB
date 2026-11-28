/**
 * Her pace, under her picture (the owner, 2026-11-17: "vorrei poter variare la velocità con cui parla la persona
 * sintetica"): a slider 0.5x-2x, 1x = her natural pace. The choice is the user's, kept by the engine
 * (GET / POST /api/speech/tempo, engine/assistant/speech/voice_tempo.py) and used from the next sentence she says,
 * her cloned voice included; a double click goes back to 1x.
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";

const GAUGE = '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>';      // Lucide gauge
const SAVE_MS = 250;                  // the slider's last position is sent once it rests

const shown = (tempo) => `${Number(tempo).toFixed(2).replace(/\.?0+$/, "")}×`;

export function tempoControl(client) {
  const label = el("span.companion-tempo-value", {}, [shown(1)]);
  const slider = el("input.companion-tempo-range", { type: "range", min: "0.5", max: "2", step: "0.05", value: "1",
    title: t("How fast CarlEgid speaks"), "aria-label": t("How fast CarlEgid speaks") });
  let timer = null;
  const save = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      client.request("/api/speech/tempo", { method: "POST", body: { tempo: Number(slider.value) } })
        .then((reply) => { if (reply?.tempo) show(reply.tempo); }).catch(() => {});
    }, SAVE_MS);
  };
  const show = (tempo) => {
    slider.value = String(tempo);
    label.textContent = shown(tempo);
  };
  slider.addEventListener("input", () => { label.textContent = shown(slider.value); save(); });
  slider.addEventListener("dblclick", () => { show(1); save(); });
  client.request("/api/speech/tempo").then((reply) => { if (reply?.tempo) show(reply.tempo); }).catch(() => {});
  return el("div.companion-tempo", { title: t("How fast CarlEgid speaks") }, [icon(GAUGE), slider, label]);
}
