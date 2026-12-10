// @ts-check
/**
 * The folded sections of Settings > Users and network, each loaded on its first opening (lazy_section.js): invite
 * codes and the phone set-up (UNS-22), groups and what they may use with SCIM (FEAT-19, FEAT-20), and the company
 * sign-in, OpenID Connect and the LDAP directory with their group maps (PC-4.2); above them, the way into the admin
 * panel (PC-4.4: people, groups, quotas, collections, usage and the audit log in one place).
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { lazySection } from "./lazy_section.js";

/** @param {any} client @returns {HTMLElement[]} */
export function accessSections(client) {
  const style = "display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:6px 0";
  const admin = el("div.access-admin", { style }, [
    el("button.button.accent", { type: "button", text: t("Open the admin panel"),
      onclick: (/** @type {Event} */ event) => {
      const button = /** @type {HTMLElement} */ (event.currentTarget);
      const close = /** @type {HTMLElement | null | undefined} */ (button.closest(".dialog")
        ?.querySelector(".dialog-header .icon-button"));
      close?.click();                                              // Settings closes, the panel opens over the chat
      document.getElementById("open-admin")?.click();
    } }),
    el("span.muted", { text: t("People, groups, quotas, shared collections, usage and the audit log, in one place.") }),
  ]);
  return [
    admin,
    lazySection(t("Invite codes and phone set-up (QR code)"),
      async (box) => (await import("./invites_section.js")).renderInvitesSection(box, client)),
    lazySection(t("Groups and what they may use"),
      async (box) => (await import("./user_groups_section.js")).renderUserGroups(box, client)),
    lazySection(t("Company sign-in (SSO and LDAP)"),
      async (box) => (await import("./sso_settings_section.js")).renderSsoSettings(box, client)),
  ];
}
