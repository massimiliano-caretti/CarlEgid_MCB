/**
 * Settings > Integrations > "CarlEgid in VS Code" (owner): one switch installs CarlEgid's extension in VS Code
 * (packed with this engine's ports) or removes it; an older version installed can be updated. With no VS Code on
 * this computer it proposes installing it: the usual command of the system (copy) and the download page.
 * Data: GET / POST /api/integrations/vscode (engine/api/routes/integrations/vscode.py). Loaded when Settings opens.
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, el } from "../utils/dom.js";
import { showToast } from "./toast.js";

const BASE = "/api/integrations/vscode";

export async function renderVsCodeSettings(place, client) {
  const section = el("div");
  place.append(el("h4", { text: t("CarlEgid in VS Code") }),
    el("p.muted", { text: t("The CarlEgid extension for VS Code: the chat, the changes to review and the completions next to your code. It connects to this CarlEgid.") }),
    section);

  const reloadNote = () => el("p.muted", { text: t("If VS Code is open, reload its window: Ctrl+Shift+P, then \"Developer: Reload Window\".") });

  const change = async (enabled) => {
    clear(section);
    section.append(el("p.muted", { text: enabled ? t("Installing the extension in VS Code...") : t("Removing the extension from VS Code...") }));
    try {
      const status = await client.request(BASE, { method: "POST", body: { enabled } });
      showToast(enabled ? t("CarlEgid extension installed in VS Code") : t("CarlEgid extension removed from VS Code"));
      draw(status, true);
    } catch (error) {
      showToast(error.message, { error: true });
      load();
    }
  };

  const draw = (status, changed = false) => {
    clear(section);
    if (!status.vscode) {
      section.append(el("p", { text: t("VS Code is not installed on this computer. Install it, then come back here.") }));
      if (status.install_hint) {
        section.append(el("div.form-row", {}, [
          el("code", { text: status.install_hint }),
          el("button.button.small", { text: t("Copy"), onclick: async () => {
            await copyToClipboard(status.install_hint);
            showToast(t("Copied"));
          } }),
        ]));
      }
      section.append(el("div.form-row", {}, [
        el("a.button.small", { text: t("Download VS Code"), href: status.download_url, target: "_blank", rel: "noopener" }),
        el("button.button.small", { text: t("Check again"), onclick: () => load() }),
      ]));
      return;
    }
    const toggle = el("input", { type: "checkbox", checked: Boolean(status.installed) });
    toggle.addEventListener("change", () => change(toggle.checked));
    section.append(el("label.checkbox-row", {}, [toggle, t("CarlEgid extension in VS Code")]));
    const facts = status.installed
      ? t("Installed: version {installed} (this CarlEgid has {available}), VS Code {vscode}.",
        { installed: status.installed_version, available: status.available_version, vscode: status.vscode_version })
      : t("Not installed. VS Code {vscode} found.", { vscode: status.vscode_version });
    section.append(el("p.muted", { text: facts }));
    if (status.installed && status.installed_version !== status.available_version) {
      section.append(el("button.button.small", { text: t("Update the extension"), onclick: () => change(true) }));
    }
    if (changed) section.append(reloadNote());
  };

  const load = async () => {
    clear(section);
    section.append(el("p.muted", { text: t("Looking for VS Code...") }));
    try {
      draw(await client.request(BASE));
    } catch (error) {
      clear(section);
      section.append(el("p.error-box", { text: error.message }));
    }
  };
  await load();
}
