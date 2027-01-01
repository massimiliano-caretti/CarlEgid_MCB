/**
 * The keyboard shortcuts at a glance (the owner's E2, UI audit 27/11): from the user menu ("Keyboard shortcuts") or
 * the "?" key anywhere outside a field. The same list as /help, with the user's own key choices (Settings >
 * Interface rebinds them).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { shortcutRows } from "../state/keybindings.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

export function openShortcutsHelp() {
  const { body } = openDialog({ title: t("Keyboard shortcuts") });
  body.append(
    el("table.commands-table", {}, [el("tbody", {}, shortcutRows(appState.get("preferences").keybindings).map((shortcut) => el("tr", {}, [
      el("td", {}, [el("kbd", { text: shortcut.keys })]),
      el("td", { text: t(shortcut.description) }),
    ])))]),
    el("p.muted", { text: t("Change them in Settings > Interface. \"?\" opens this list again, outside the fields.") }),
  );
}

/** True when "?" may open the list: no field, menu or dialog holds the typing. @param {KeyboardEvent} event */
export function isHelpKey(event) {
  if (event.key !== "?" || event.ctrlKey || event.metaKey || event.altKey) return false;
  const target = event.target instanceof Element ? event.target : null;
  return !target?.closest('input, textarea, select, [contenteditable="true"], [role="dialog"], [role="menu"]');
}
