// @ts-check
/**
 * Settings > Backups: the switch that seals the saved credentials at rest (safety.seal_secrets, off by default;
 * GET / PUT /api/secrets/sealing, engine/core/platform/secret_seal.py). The key lives outside the data folder: the
 * text says where, so the owner can keep a copy of it.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";

/** @param {any} client */
export function secretSealing(client) {
  const box = el("div.secret-sealing");
  const render = (/** @type {any} */ state) => {
    const toggle = el("input", { type: "checkbox", id: "seal-secrets" });
    toggle.checked = Boolean(state.enabled);
    toggle.addEventListener("change", async () => {
      toggle.disabled = true;
      try {
        const next = await client.request("/api/secrets/sealing", { method: "PUT", body: { enabled: toggle.checked } });
        showToast(next.enabled ? t("Saved credentials encrypted ({count} files)", { count: next.changed })
          : t("Saved credentials back in clear ({count} files)", { count: next.changed }));
        render(next);
      } catch (error) { showToast(error.message, { error: true }); toggle.checked = !toggle.checked; toggle.disabled = false; }
    });
    box.replaceChildren(el("label.toggle-row", {}, [toggle, " ", t("Encrypt the saved credentials (bot tokens, API keys)")]),
      el("p.muted", { text: state.enabled
        ? t("Encrypted with the key {path}: keep a copy of that file, a backup restored elsewhere needs it.", { path: state.key_path })
        : t("Off: the credentials are files readable only by you, in clear. On: they are encrypted with a key kept outside the data folder ({path}).", { path: state.key_path }) }));
  };
  client.request("/api/secrets/sealing").then(render).catch(() => box.remove());     // an older engine: no switch
  return box;
}
