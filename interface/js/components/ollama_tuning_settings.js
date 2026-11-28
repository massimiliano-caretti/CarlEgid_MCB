/**
 * Settings > Ollama tuning: whether Ollama runs with the recommended settings (8-bit context
 * cache, flash attention...) and the command that applies them for the detected installation
 * (scripts/install/ollama_tuning.sh: systemd, snap, docker, macOS, Windows or a hand-started server).
 * Nothing is run from here: the command is shown to copy, with its dry-run preview.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";

const STATUS_LABELS = {
  tuned: mark("detected"),
  not_tuned: mark("not detected"),
  unknown: mark("cannot be detected yet"),
};

function commandRow(command) {
  return el("div.form-row", { style: "align-items:center;gap:8px" }, [
    el("code", { text: command, style: "user-select:all;word-break:break-all" }),
    el("button.button.small", { text: t("Copy"), onclick: () => copyToClipboard(command) }),
  ]);
}

export async function renderOllamaTuningSettings(body, client) {
  const section = el("div");
  body.append(el("h3", { text: t("Ollama tuning") }),
    el("p.muted", { text: t("With the 8-bit context cache and flash attention the same memory holds about twice the context. The script detects how Ollama is installed and applies the settings there.") }),
    section);

  const refresh = async (force = false) => {
    clear(section);
    section.append(el("p.muted", { text: t("Checking...") }));
    let status;
    try {
      status = await client.request(`/api/system/ollama-tuning${force ? "?refresh=true" : ""}`);
    } catch (error) {
      clear(section);
      section.append(el("p.error-box", { text: error.message }));
      return;
    }
    clear(section);
    section.append(
      el("p", {}, [el("strong", { text: t(STATUS_LABELS[status.status] || status.status) }),
        ` · ${t("installation: {install}", { install: status.install })}`]),
      el(status.status === "not_tuned" ? "p.error-box" : "p.muted", {
        text: tEngine(status.message, status.message_key, status.message_params),
      }),
    );
    if (status.status !== "tuned" && status.install !== "remote") {
      section.append(commandRow(status.command), el("p.muted", { text: t("Preview without changing anything:") }), commandRow(status.dry_run));
    }
    section.append(el("button.button", { style: "margin-top:8px", text: t("Check again"), onclick: () => refresh(true) }));
  };
  await refresh();
}
