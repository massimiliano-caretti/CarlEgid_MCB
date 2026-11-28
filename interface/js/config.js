/**
 * Interface configuration.
 * The engine address comes from /runtime-config.json (served by serve_interface.py);
 * when it is missing, the same machine on the default port 8780 is used.
 * The answer is also kept in RUNTIME for the modules that need another of its addresses (artifacts_url: the
 * artifact pages' own origin, docs/ARTIFACTS.md §2; "" = off).
 */

const DEFAULT_ENGINE_PORT = 8780;

/** The last runtime configuration loaded (engine_url, engine_direct_url, artifacts_url). */
export const RUNTIME = { artifacts_url: "" };

export async function loadRuntimeConfig() {
  let config = null;
  try {
    const response = await fetch("runtime-config.json", { cache: "no-store" });
    if (response.ok) config = await response.json();
  } catch (_) { /* file missing: the default values are used */ }
  config = config || { engine_url: `${location.protocol}//${location.hostname}:${DEFAULT_ENGINE_PORT}` };
  Object.assign(RUNTIME, { artifacts_url: "" }, config);
  return config;
}
