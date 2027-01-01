// @ts-check
/**
 * A folded section of a settings page whose content is loaded on its first opening (the section's module is imported
 * only then): Settings > Users and network > Invite codes (UNS-22) and Groups (FEAT-19).
 */

import { el } from "../utils/dom.js";

/**
 * @param {string} title
 * @param {(box: HTMLElement) => Promise<any>} load   imports the section's module and fills `box`
 */
export function lazySection(title, load) {
  const box = el("details.invites-section", { style: "margin:8px 0" }, [el("summary", { text: title })]);
  box.addEventListener("toggle", async () => {
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    await load(box);
  });
  return box;
}
