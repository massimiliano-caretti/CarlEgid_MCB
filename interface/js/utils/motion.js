/**
 * Reduced motion for the JavaScript animations (UI audit 27/11): css/appearance.css stops every CSS animation under
 * <html data-motion="reduce"> (the setting, or the system's preference: js/state/appearance.js), but a smooth scroll
 * or a layout animated frame by frame in JavaScript asks here.
 */

/** True when the motion is reduced: no smooth scroll, no animated layout. */
export function motionReduced() {
  if (typeof document === "undefined") return false;
  return document.documentElement?.getAttribute?.("data-motion") === "reduce";
}

/** "auto" when the motion is reduced, else "smooth": the behavior of scrollIntoView / scrollTo. */
export function scrollBehavior() {
  return motionReduced() ? "auto" : "smooth";
}
