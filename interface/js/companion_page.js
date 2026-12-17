/**
 * Startup of CarlEgid's companion window for VS Code (interface/companion.html, components/carlegid_companion.js):
 * the theme and language of this browser's CarlEgid (the language the extension passes, ?lang=, first), the engine
 * from /runtime-config.json, the session of the interface (its token in this browser, or the owner at this computer:
 * with server.local_owner_proof on, the extension's one-time code is traded first, as main.js does), then only the
 * companion: nothing of the chat starts here.
 */

import { EngineClient, claimLocalSession } from "./api/engine_client.js";
import { CarlEgidCompanion } from "./components/carlegid_companion.js";
import { VoiceOutput } from "./components/voice_output.js";
import { loadRuntimeConfig } from "./config.js";
import { chooseLanguage, isSupported, setLanguage } from "./i18n/index.js";
import { appState } from "./state/app_state.js";

const SMALL = { width: 320, height: 440 };          // as the extension asks (src/companion.js WINDOW)

/** The interface's theme (Settings > Interface), as index.html applies it, without its code colours. */
export function applyPageTheme(theme, root = document.documentElement) {
  if (!theme || theme === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", theme);
  const dark = theme === "dark" || ((!theme || theme === "system") && window.matchMedia("(prefers-color-scheme: dark)").matches);
  root.style.colorScheme = dark ? "dark" : "light";
}

/** A browser already running may open the app window at its last size, not the one asked (--window-size): back to
 *  a small window. Only an app or popup window obeys; a tab ignores it. */
function keepSmall(view = window) {
  if (view.outerWidth <= SMALL.width * 2) return;
  try { view.resizeTo(SMALL.width, SMALL.height); } catch (_) { /* the system keeps its size */ }
}

async function start() {
  keepSmall();
  const preferences = appState.get("preferences");
  applyPageTheme(preferences.theme);
  const asked = new URLSearchParams(location.search).get("lang");
  await setLanguage(asked && isSupported(asked) ? asked : await chooseLanguage(preferences.language));
  const runtime = await loadRuntimeConfig();
  // SEC-16b: the extension's one-time code (#local_code=, its window has a browser profile of its own)
  const client = await claimLocalSession(new EngineClient(runtime.engine_url, runtime.engine_direct_url));
  const voiceOutput = new VoiceOutput(client, () => appState.get("preferences").voice || null);
  const onTop = new URLSearchParams(location.search).get("ontop") === "1";     // the extension keeps it on top
  const companion = new CarlEgidCompanion({ client, voiceOutput, root: document.getElementById("companion-root"), onTop });
  window.carlegidCompanion = companion;                     // for the checks of the page (tests)
  await companion.start();
}

start();
