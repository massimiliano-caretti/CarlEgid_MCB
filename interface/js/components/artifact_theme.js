// @ts-check
/**
 * The interface's theme in an artifact's frame (docs/ARTIFACTS.md §7 "Theme"). The frame is another document (on the
 * artifacts origin, or opaque), so it cannot read CarlEgid's choice, and Chrome answers its prefers-color-scheme from
 * the system, not from the <iframe>'s color-scheme (measured, Chrome 159). The page's runtime bridge
 * (engine/assistant/artifacts/runtime/bridge.py) applies the theme it is given:
 *
 *   themedSrc(src)          the frame's address with "#carlegid-theme=light|dark" in its fragment (never sent to a
 *                           server), so the page knows the theme at its first script, before its first paint; "auto"
 *                           (the interface follows the system) gives no parameter: the page follows the system too
 *   watchTheme(onChange)    calls onChange("light" | "dark" | "") when the user changes the interface's theme; the
 *                           viewer's bridge (artifact_bridge.js) sends it to the open page as the "theme" command,
 *                           with the page's nonce, to the frame's origin only
 *
 * The value is one of two words: the page learns nothing else, and gains nothing (it only restyles itself).
 */

export const THEME_PARAMETER = "carlegid-theme";       // = bridge.py THEME_PARAMETER
export const THEMES = Object.freeze(["light", "dark"]);

/** The interface's theme: "light" or "dark" when the user chose one, "" when it follows the system. */
export function interfaceTheme(root = typeof document !== "undefined" ? document.documentElement : null) {
  const theme = root?.getAttribute?.("data-theme") || "";
  return THEMES.includes(theme) ? theme : "";
}

/**
 * The address with the theme in its fragment (an earlier theme replaced, the rest of the fragment kept in order).
 * @param {string} src
 * @param {string} [theme]
 */
export function themedSrc(src, theme = interfaceTheme()) {
  if (!src) return src;
  const [address, fragment = ""] = String(src).split("#", 2);
  const kept = fragment.split("&").filter((part) => part && !part.startsWith(`${THEME_PARAMETER}=`));
  const parts = [...kept, ...(THEMES.includes(theme) ? [`${THEME_PARAMETER}=${theme}`] : [])];
  return parts.length ? `${address}#${parts.join("&")}` : address;
}

/**
 * Follows the interface's theme (the data-theme of <html>, set by state/appearance.js); returns the stop function.
 * @param {(theme: string) => void} onChange
 */
export function watchTheme(onChange) {
  if (typeof MutationObserver !== "function" || typeof document === "undefined" || !document.documentElement) return () => {};
  let last = interfaceTheme();
  const observer = new MutationObserver(() => {
    const now = interfaceTheme();
    if (now !== last) { last = now; onChange(now); }
  });
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  return () => observer.disconnect();
}
