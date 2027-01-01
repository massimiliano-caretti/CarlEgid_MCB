// @ts-check
/**
 * The user row at the bottom of the sidebar and its menu (2026-11-15, the app laid out like the big chat assistants).
 * The row: an initial in a circle (a person icon for a guest), the name and a short real subtitle. Its menu (the same
 * popover as the message box's menus, composer_menu_core.js, opened above the row) gathers what was spread at the
 * bottom of the sidebar, each entry reaching the existing code:
 *   the account          Profile (account_panel.js openProfile) / Sign out (its logout), or Sign in for a guest
 *   Settings             the Settings entry of the sidebar (settings_panel.js)
 *   Language, Theme      the same preferences Settings > General writes (language reloads the page, the theme is
 *                        applied at once with settings_panel.js applyTheme)
 *   Appearance           the whole appearance editor (appearance_editor.js, UNS-20) in a dialog
 *   the engine           the engine line of the sidebar (main.js monitorEngine), in full
 */

import { LANGUAGES, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { genderColour } from "../utils/icons.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { closeMenus, openMenu } from "./composer_menu_core.js";

/**
 * @typedef {{display_name?: string, username: string, gender?: string}} User
 * @typedef {{onProfile: Function, onSignIn: Function, onSignOut: Function}} AccountActions
 */

/** The first letter of the user's name, upper case. */
export function initialOf(/** @type {User} */ user) {
  return (user.display_name || user.username || "?").trim().slice(0, 1).toUpperCase();
}

/** The user row: a button that opens the menu (the account panel renders it into #account-area). */
export function userRow(/** @type {User|null} */ user, /** @type {AccountActions} */ actions) {
  const avatar = user
    ? el("span.avatar", { text: initialOf(user), style: `background:${genderColour(user.gender)}`, "aria-hidden": "true" })
    : el("span.avatar.guest", { "aria-hidden": "true" }, [icon(LUCIDE.user)]);
  const name = user ? user.display_name || user.username : t("Guest");
  const subtitle = user ? `@${user.username}` : t("Sign in or create an account");
  const button = el("button.user-row", {
    type: "button", id: "user-menu-button", "aria-haspopup": "menu", "aria-expanded": "false", "data-composer-menu": "",
    title: t("Account, settings, language and theme"),
  }, [avatar, el("span.account-name", {}, [el("strong", { text: name }), el("small", { text: subtitle })]),
    el("span.user-caret", { "aria-hidden": "true" }, [icon(LUCIDE.chevronsUpDown)])]);
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    if (button.getAttribute("aria-expanded") === "true") closeMenus(button);
    else openUserMenu(button, user, actions);
  });
  return button;
}

/** The interface language: the same choice as Settings > General (the page is rebuilt in the new language). */
function languageControl() {
  const current = appState.get("preferences").language || "";
  const select = el("select.user-menu-select", { "aria-label": t("Language") }, [
    el("option", { value: "", text: t("Automatic (from the browser)"), selected: !current }),
    ...LANGUAGES.map((item) => el("option", { value: item.code, text: item.name, selected: current === item.code })),
  ]);
  select.addEventListener("change", () => {
    appState.setPreference("language", select.value || null);
    location.reload();
  });
  return select;
}

/** The theme: Same as the system, Light, Dark (Settings > General writes the same preference). */
function themeControl() {
  const current = appState.get("preferences").theme || "system";
  const select = el("select.user-menu-select", { "aria-label": t("Theme") },
    [["system", t("Same as the system")], ["light", t("Light")], ["dark", t("Dark")]]
      .map(([value, label]) => el("option", { value, text: label, selected: current === value })));
  select.addEventListener("change", async () => {
    appState.setPreference("theme", select.value);
    (await import("./settings_panel.js")).applyTheme(select.value);
  });
  return select;
}

/** The engine line of the sidebar in full (its first line is shown under the user row). */
function engineNote() {
  const status = document.getElementById("engine-status");
  const text = status?.querySelector(".label")?.textContent || "";
  if (!text) return null;
  const state = status?.classList.contains("ok") ? "ok" : status?.classList.contains("error") ? "error" : "";
  return el(`div.user-menu-engine${state ? `.${state}` : ""}`, {}, [el("span.dot", { "aria-hidden": "true" }),
    el("span", { text })]);
}

/** Opens the user menu above the row. */
export function openUserMenu(/** @type {HTMLElement} */ anchor, /** @type {User|null} */ user, /** @type {AccountActions} */ actions) {
  const settings = document.getElementById("open-settings");
  const engine = engineNote();
  const header = el("div.user-menu-header", {}, [
    el("strong", { text: user ? user.display_name || user.username : t("Guest") }),
    el("small", { text: user ? `@${user.username}` : t("Your chats are kept on this computer") }),
  ]);
  return openMenu(anchor, t("Account, settings, language and theme"), [
    { items: [{ node: header }] },
    { items: [
      { label: t("Settings"), svg: LUCIDE.settings, run: () => settings?.click(), hidden: !settings },
      { label: t("Keyboard shortcuts"), svg: LUCIDE.keyboard, hint: t("Also with the ? key"),
        run: async () => (await import("./shortcuts_help.js")).openShortcutsHelp() },
      { label: t("Language"), control: languageControl() },
      { label: t("Theme"), control: themeControl() },
      { label: t("Appearance"), svg: LUCIDE.palette,                 // UNS-20: the whole editor, loaded on first use
        run: async () => (await import("./appearance_editor.js")).openAppearanceDialog() },
    ] },
    { items: user ? [
      { label: t("Profile"), svg: LUCIDE.user, run: () => actions.onProfile() },
      { label: t("Sign out"), svg: LUCIDE.logOut, run: () => actions.onSignOut() },
    ] : [{ label: t("Sign in or create an account"), svg: LUCIDE.logIn, run: () => actions.onSignIn() }] },
    { items: engine ? [{ node: engine }] : [] },
  ], { className: "user-menu" });
}
