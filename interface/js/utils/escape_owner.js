/**
 * Whose Escape is it? The page's own Escape (main.js) stops the running answer; an Escape meant for something else
 * open on the page must not do that too (UI audit, 27/11: closing a sidebar menu, the Modes panel or the lightbox
 * while CarlEgid was answering also stopped the answer).
 */

/**
 * True when this Escape belongs to something else: a menu, popover or panel it came from (it may have closed itself
 * already: `closest` still works on the removed node), a field being edited other than the message box, a menu or
 * the lightbox still open.
 * @param {KeyboardEvent} event @param {HTMLElement} messageBox
 */
export function escapeTaken(event, messageBox) {
  if (event.defaultPrevented) return true;
  const target = event.target instanceof Element ? event.target : null;
  const owners = '[role="menu"], [role="listbox"], [role="dialog"], .context-menu, input, select, textarea, [contenteditable="true"]';
  if (target && target !== messageBox && target.closest(owners)) return true;
  return Boolean(document.querySelector(".context-menu, .lightbox, .modes-panel, .artifacts-popover"));
}
