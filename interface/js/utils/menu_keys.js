/**
 * The keys of a small menu (role="menu" with role="menuitem" buttons), for the menus built by hand (the sidebar's):
 * the arrows, Home and End move between the entries and wrap; Tab closes the menu and gives the focus back to its
 * button, so a menu is never left open behind the focus (UI audit 27/11, WAI-ARIA menu pattern).
 */

/** @param {HTMLElement} menu @param {{anchor: HTMLElement, close: () => void}} options */
export function menuKeys(menu, { anchor, close }) {
  menu.addEventListener("keydown", (event) => {
    const items = [...menu.querySelectorAll('[role^="menuitem"]:not([disabled]):not([hidden])')];
    if (!items.length) return;
    const at = items.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    const go = (index) => { event.preventDefault(); items[(index + items.length) % items.length].focus(); };
    if (event.key === "ArrowDown") go(at + 1);
    else if (event.key === "ArrowUp") go(at < 0 ? items.length - 1 : at - 1);
    else if (event.key === "Home") go(0);
    else if (event.key === "End") go(items.length - 1);
    else if (event.key === "Tab") { event.preventDefault(); close(); anchor?.focus(); }
  });
}
