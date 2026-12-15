// @ts-check
/**
 * "Install as an app" in an AppliCE's "…" menu (RG-11, engine/assistant/artifacts/install_app.py): shown when the
 * engine says it is on (interface.applice_install, with the AppliCE address of its own: config.applice_install). The
 * engine gives the install page's address (GET /api/artifacts/{id}/app: a key that outlives the 12-hour one) for the
 * owner or an account it is shared with; one opened by its share link uses that link, which stays as it is. The page
 * opens in a new tab: there the browser offers to install it, and a copy is kept for offline use.
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";
import { artifactAddress, artifactsOrigin } from "./artifacts_api.js";

const APP_DIR = "_app/";

/**
 * The install page's address, or "" when there is none.
 * @param {any} client
 * @param {any} artifact
 */
export async function installAddress(client, artifact) {
  try {
    const answer = await client.request(`/api/artifacts/${encodeURIComponent(artifact.id)}/app`);
    if (answer?.url) return String(answer.url);
  } catch (error) {
    const link = String(artifact?.share_url || "");
    if (!artifact?.is_owner && /^\/a\/[^/]+\/@[^/]+\/$/.test(link)) return artifactAddress(client, link) + APP_DIR;
    showToast(error.message, { error: true });
  }
  return "";
}

/**
 * Opens the install page in a new tab (opened during the click, so no popup blocker stops it).
 * @param {any} client
 * @param {any} artifact
 */
export async function installAsApp(client, artifact) {
  const tab = window.open("about:blank", "_blank");
  const address = await installAddress(client, artifact);
  if (!address) { tab?.close(); return; }
  if (tab) {
    tab.opener = null;                                    // the page is another origin: it never reaches this one
    tab.location.href = address;
  } else {
    window.open(address, "_blank", "noopener,noreferrer");
  }
  showToast(t("The install page opened in a new tab: install it there, it then works offline too"));
}

/**
 * The menu item, or null when installing is off.
 * @param {any} client
 * @param {any} artifact
 */
export function installMenuItem(client, artifact) {
  if (!appState.get("config")?.applice_install || !artifactsOrigin(client) || !artifact?.id) return null;
  return { label: t("Install as an app"), hint: t("On this device, also offline"), icon: LUCIDE.download,
    run: () => installAsApp(client, artifact) };
}
