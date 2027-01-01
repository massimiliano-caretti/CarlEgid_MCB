// @ts-check
/**
 * Which CarlEgid features run (GET /api/config "features", engine/core/features.py; I217 M2 g). A reduced profile
 * (features.profile: minimal, coding, custom) leaves some out: their buttons, panels and settings disappear.
 *
 *   featureOn(config, name)   true when the feature runs (an engine without the list: every feature runs)
 *   applyFeatures(config)     writes the features that do NOT run on <html data-features-off> (css/features.css)
 */

/** Every feature the engine knows besides the core (kept equal to engine/core/features.py by a test). */
export const FEATURES = ["memory", "knowledge", "coding", "documents", "desktop", "voice", "media", "cameras", "home",
  "browser", "api", "channels", "automations", "agents", "mcp", "backends", "finetuning"];

/**
 * @param {{ features?: string[] } | null | undefined} config
 * @param {string} name
 */
export function featureOn(config, name) {
  const running = config && config.features;
  return !Array.isArray(running) || running.includes(name);
}

/** @param {{ features?: string[] } | null | undefined} config */
export function applyFeatures(config, root = document.documentElement) {
  const off = FEATURES.filter((name) => !featureOn(config, name));
  if (off.length) root.dataset.featuresOff = off.join(" ");
  else delete root.dataset.featuresOff;
}
