// @ts-check
/**
 * PC-4.2: Settings > Users and network > Company sign-in (owner only; engine/api/routes/system/sso_settings.py).
 * Two cards on top, OpenID Connect and the LDAP directory, each with its state at a glance (off, on but incomplete,
 * ready); the chosen one opens below: a setup path that ticks itself while the owner types, a preview of what people
 * will see, the fields in three short groups, the group map, "Test connection" (the values in the form, unsaved
 * too) and Save (only the changed values go to config/settings.local.yaml). A secret is only the NAME of an
 * environment variable, or typed once into the secret file: it never comes back to the page. A sign-in never gives
 * or takes away the administrator role.
 */

import { t } from "../i18n/index.js";
import { loadPageCatalog } from "../i18n/page_catalog.js";
import { el } from "../utils/dom.js";
import { showToast } from "./toast.js";
import { checkResult, field, groupMapEditor, secretState } from "./sso_settings_form.js";

const STYLE_ID = "sso-settings-style";

function loadStyle() {
  if (!document.head || typeof document.getElementById !== "function" || document.getElementById(STYLE_ID)) return;
  document.head.append(el("link", { id: STYLE_ID, rel: "stylesheet", href: "css/sso_settings.css" }));
}

/** The fields of each section, in their groups (the labels say what, the hints say why or an example). */
const SECTIONS = () => ({
  oidc: {
    title: t("OpenID Connect (SSO)"), blurb: t("Microsoft Entra, Google Workspace, Keycloak, Authentik, Okta..."),
    secretKey: "secret_env_var", secretLabel: t("Client secret"), needs: ["issuer", "client_id"],
    mapPlaceholder: t("the claim's value, e.g. carlegid-devs"),
    groups: [
      [t("Provider"), [
        { key: "label", label: t("Button label"), placeholder: "Acme",
          hint: t("The button reads: Sign in with <label>") },
        { key: "issuer", label: t("Issuer"), placeholder: "https://login.example.org/realms/acme", wide: true,
          hint: t("Its discovery document is <issuer>/.well-known/openid-configuration") },
        { key: "client_id", label: t("Client ID"), placeholder: "carlegid" },
        { key: "scopes", label: t("Scopes"), placeholder: "openid email profile" },
      ]],
      [t("Accounts"), [
        { key: "create_accounts", kind: "bool", label: t("Create an ordinary account at the first sign-in"),
          hint: t("Only for a verified e-mail of an allowed domain; never an administrator") },
        { key: "allowed_domains", kind: "list", label: t("Allowed e-mail domains"), placeholder: "acme.org, acme.com",
          hint: t("Empty: every verified e-mail") },
      ]],
      [t("Groups"), [
        { key: "groups_claim", label: t("Groups claim"), placeholder: "groups",
          hint: t("Empty: off. A nested claim with dots: realm_access.roles") },
        { key: "group_map_all", kind: "bool", label: t("Every other value is a group of the same name"),
          hint: t("Off: a value without a row is ignored") },
      ]],
    ],
  },
  ldap: {
    title: t("LDAP directory"), blurb: t("Active Directory, OpenLDAP, FreeIPA: the directory's password"),
    secretKey: "password_env_var", secretLabel: t("Service account password"), needs: ["url", "base_dn"],
    mapPlaceholder: "cn=developers,ou=groups,dc=example,dc=org",
    groups: [
      [t("Directory"), [
        { key: "url", label: t("Address"), placeholder: "ldaps://ldap.example.org", wide: true,
          hint: t("ldaps://, or ldap:// with StartTLS: a password never travels in clear") },
        { key: "start_tls", kind: "bool", label: t("StartTLS"), hint: t("For an ldap:// address") },
        { key: "ca_file", label: t("CA certificate file"), placeholder: "/etc/ssl/acme-ca.pem",
          hint: t("Only when this computer does not trust the directory's certificate") },
        { key: "timeout_s", kind: "number", label: t("Timeout (seconds)") },
        { key: "bind_dn", label: t("Service account DN"), placeholder: "cn=carlegid,ou=services,dc=example,dc=org",
          wide: true, hint: t("Empty: anonymous searches, where the directory allows them") },
      ]],
      [t("People"), [
        { key: "base_dn", label: t("People's base DN"), placeholder: "ou=people,dc=example,dc=org", wide: true },
        { key: "user_filter", label: t("User filter"), placeholder: "(uid={username})",
          hint: t("Active Directory: (sAMAccountName={username})") },
        { key: "create_accounts", kind: "bool", label: t("Create an ordinary account at the first sign-in"),
          hint: t("Never an administrator") },
      ]],
      [t("Groups"), [
        { key: "group_base_dn", label: t("Groups' base DN"), placeholder: "ou=groups,dc=example,dc=org", wide: true,
          hint: t("Empty: only the memberOf attribute") },
        { key: "group_filter", label: t("Group filter"), placeholder: "(member={dn})",
          hint: t("posixGroup: (memberUid={username})") },
        { key: "group_map_all", kind: "bool", label: t("Every other group is a group of its cn"),
          hint: t("Off: a group without a row is ignored") },
      ]],
    ],
  },
});

/** off | partial | ready: the card's colour and its words. */
function stateOf(/** @type {any} */ values) {
  if (!values.enabled) return { cls: "off", text: t("Off") };
  return values.ready ? { cls: "ready", text: t("On and ready") } : { cls: "partial", text: t("On, not complete") };
}

/** @param {HTMLElement} box @param {any} client */
export async function renderSsoSettings(box, client) {
  loadStyle();
  await loadPageCatalog("sso");
  const content = el("div.sso-settings");
  box.append(content);
  let chosen = "oidc";
  /** @type {any} */
  let view;
  const draw = () => {
    const sections = /** @type {Record<string, any>} */ (SECTIONS());
    const cards = el("div.sso-cards", { role: "tablist" }, ["oidc", "ldap"].map((name) => {
      const state = stateOf(view[name]);
      return el(`button.sso-card.${state.cls}${name === chosen ? ".chosen" : ""}`, {
        type: "button", role: "tab", "aria-selected": name === chosen ? "true" : "false",
        onclick: () => { chosen = name; draw(); } }, [
        el("span.sso-card-dot", { "aria-hidden": "true" }), el("strong", { text: sections[name].title }),
        el("span.sso-card-state", { text: state.text }), el("small", { text: sections[name].blurb })]);
    }));
    content.replaceChildren(cards, form(chosen, sections[chosen]),
      el("p.sso-note", { text: t(
        "A sign-in never gives or takes away the administrator role: what people may use comes from their groups.") }));
  };
  /** @param {string} name @param {any} spec */
  const form = (name, spec) => {
    const values = view[name];
    const dirty = el("span.sso-dirty", { text: t("Unsaved changes"), hidden: true });
    /** @type {Record<string, import("./sso_settings_form.js").Field>} */
    const fields = {};
    const changed = () => { dirty.hidden = false; progress(); };
    const enabled = field({ key: "enabled", kind: "bool", label: t("Turn it on") }, values.enabled, changed);
    fields.enabled = enabled;
    /** @type {Record<string, string>} */
    const labels = {};
    const groups = spec.groups.map(([title, specs]) => el("fieldset.sso-group", {}, [el("legend", { text: title }),
      ...specs.map((/** @type {any} */ item) => {
        labels[item.key] = item.label;
        return (fields[item.key] = field(item, values[item.key], changed)).node;
      })]));
    const map = groupMapEditor(values.group_map, { groups: view.groups, scim: view.scim_groups,
      placeholder: spec.mapPlaceholder, onChange: changed });
    const mapTitle = t("Group map: the provider's value → a CarlEgid group");
    groups[groups.length - 1].append(el("span.sso-label", { text: mapTitle }), map.node);
    const variable = field({ key: spec.secretKey, label: t("Its environment variable (the name, not the secret)") },
      values[spec.secretKey], changed);
    fields[spec.secretKey] = variable;
    const where = secretState(values.secret, values[spec.secretKey]);
    const secret = /** @type {HTMLInputElement} */ (el("input.input", { type: "password", autocomplete: "new-password",
      placeholder: t("Or type it once: kept in the secret file"), "aria-label": spec.secretLabel }));
    secret.addEventListener("input", changed);
    groups[0].append(el("div.sso-secret", {}, [el("span.sso-label", {}, [spec.secretLabel, " ",
      el(`span.sso-badge.${where.cls}`, { text: where.text })]), variable.node, secret]));
    /** @returns {Record<string, any>} */
    const collect = () => ({ ...Object.fromEntries(Object.entries(fields).map(([key, item]) => [key, item.value()])),
      group_map: map.value() });
    const steps = el("ol.sso-path");
    const preview = el("div.sso-preview");
    const redirect = `${location.origin}/`;
    const progress = () => {
      const now = collect();
      const items = [...spec.needs.map((/** @type {string} */ key) => ({ done: Boolean(now[key]), text: labels[key] })),
        { done: Boolean(now.enabled), text: t("Turned on") },
        { done: map.count() > 0 || Boolean(now.group_map_all), text: t("Groups mapped (optional)") }];
      steps.replaceChildren(...items.map((item, index) => el(`li.${item.done ? "done" : "todo"}`, {}, [
        el("span.sso-path-mark", { text: item.done ? "✓" : String(index + 1), "aria-hidden": "true" }),
        el("span", { text: item.text })])));
      preview.replaceChildren(name === "oidc"
        ? el("div.sso-preview-oidc", {}, [el("span.sso-label", { text: t("People will see") }),
          el("span.sso-fake-button", { text: t("Sign in with {provider}", { provider: now.label || "SSO" }) }),
          el("span.sso-label", { text: t("Register this address at the provider as redirect URI") }),
          el("div.sso-copy", {}, [el("code", { text: redirect }), el("button.button.small", { type: "button",
            text: t("Copy"), onclick: () => { navigator.clipboard?.writeText(redirect); showToast(t("Copied")); } })])])
        : el("p.muted", { text: t("People sign in with their directory name and password, in the usual form.") }));
    };
    const result = el("div.sso-result");
    const test = el("button.button.small", { type: "button", text: t("Test connection"), onclick: async () => {
      result.replaceChildren(el("p.muted.sso-testing", { text: t("Trying the connection...") }));
      try {
        result.replaceChildren(checkResult(await client.request(`/api/sso/${name}/test`, { method: "POST",
          body: { values: collect() } })));
      } catch (error) { result.replaceChildren(el("p.error-box", { text: /** @type {Error} */ (error).message })); }
    } });
    const save = el("button.button.small.primary", { type: "button", text: t("Save"), onclick: async () => {
      try {
        const saved = await client.request(`/api/sso/${name}`, { method: "PUT",
          body: { values: collect(), secret: secret.value } });
        secret.value = "";
        view = saved;
        showToast(saved.changed.length ? t("Company sign-in saved") : t("No setting changed"));
        draw();
      } catch (error) { showToast(/** @type {Error} */ (error).message, { error: true }); }
    } });
    progress();
    return el("div.sso-form", { role: "tabpanel" }, [
      el("div.sso-head", {}, [enabled.node, steps]), preview, ...groups,
      el("div.sso-actions", {}, [test, save, dirty]), result]);
  };
  try {
    view = await client.request("/api/sso");
  } catch (error) {
    content.replaceChildren(el("p.error-box", { text: /** @type {Error} */ (error).message }));
    return;
  }
  draw();
}
