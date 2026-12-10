// @ts-check
/**
 * The folded sections of Settings > Users and network, each loaded on its first opening (lazy_section.js): invite
 * codes and the phone set-up (UNS-22), groups and what they may use with SCIM (FEAT-19, FEAT-20), and the company
 * sign-in, OpenID Connect and the LDAP directory with their group maps (PC-4.2).
 */

import { t } from "../i18n/index.js";
import { lazySection } from "./lazy_section.js";

/** @param {any} client @returns {HTMLElement[]} */
export function accessSections(client) {
  return [
    lazySection(t("Invite codes and phone set-up (QR code)"),
      async (box) => (await import("./invites_section.js")).renderInvitesSection(box, client)),
    lazySection(t("Groups and what they may use"),
      async (box) => (await import("./user_groups_section.js")).renderUserGroups(box, client)),
    lazySection(t("Company sign-in (SSO and LDAP)"),
      async (box) => (await import("./sso_settings_section.js")).renderSsoSettings(box, client)),
  ];
}
