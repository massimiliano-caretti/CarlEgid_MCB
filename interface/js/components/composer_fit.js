/**
 * The composer's row of icons on one line whenever it can be (the owner, 2026-12-10: "va a capo anche quando non
 * serve"). The row is tried as it is, then compact (the effort's level and the clock's dial hidden, both still in
 * their tooltip, tighter gaps), then tight (also a shorter model name and the tool pills' labels hidden); the first
 * that fits on one line stays, else the tight one wraps (whole icons, never squeezed). Measured on the icons each
 * time, so a longer model name, a new icon or another language refits. The same rule as the VS Code chat bar
 * (integrations/vscode-carlegid/media/chat_composer.js fitFooter).
 */

const FITS = [[], ["fit-compact"], ["fit-compact", "fit-tight"]];
const LINE_GAP_PX = 12;           // icons of one line differ in top by a few pixels, two lines by about 30

/** True when the visible items of the row all stand on one line (empty slots and the spacer are not counted). */
export function oneLine(row) {
  let first = null;
  for (const item of row.children) {
    const box = item.getBoundingClientRect();
    if (!box.width) continue;
    if (first === null) first = box.top;
    else if (Math.abs(box.top - first) > LINE_GAP_PX) return false;
  }
  return true;
}

/** Puts on `box` the least compact classes with which `row` fits on one line (the most compact when none does). */
export function fitRow(box, row) {
  if (!box || !row || !box.isConnected) return;
  const every = FITS[FITS.length - 1];
  for (const fit of FITS) {
    box.classList.remove(...every);
    if (fit.length) box.classList.add(...fit);
    if (oneLine(row)) return;
  }
}

/**
 * Refits when the room changes (the box's parent resized: window, side panels) or the row's icons change. The classes
 * go on the box, outside what the MutationObserver watches, so a refit never triggers another.
 */
export function watchRowFit(box, row) {
  let pending = 0;
  const refit = () => {
    if (pending) return;
    pending = requestAnimationFrame(() => { pending = 0; fitRow(box, row); });
  };
  if (typeof ResizeObserver === "function") new ResizeObserver(refit).observe(box.parentElement || box);
  if (typeof MutationObserver === "function") {
    new MutationObserver(refit).observe(row, { childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ["hidden", "class"] });
  }
  refit();
}
