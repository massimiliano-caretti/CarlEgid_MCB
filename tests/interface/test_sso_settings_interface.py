"""
PC-4.2: Settings > Users and network > Company sign-in (interface/js/components/sso_settings_section.js,
sso_settings_form.js, access_sections.js). Nothing of it loads at start-up (a folded section, its own stylesheet and
catalog); two cards with each sign-in's state; the setup path ticks while the owner types; the group map says per row
whether its group exists, will be created or is kept by SCIM; Save sends the form's values and the secret once (the
field is cleared, the secret never shown); "Test connection" shows each step as a checklist; every string is in the
"sso" page catalog of every language.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.interface.test_review_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]

VIEW = """
const base = { enabled: false, ready: false, secret: null, group_map: {}, group_map_all: false,
  create_accounts: false };
const view = {
  oidc: { ...base, enabled: true, ready: true, label: "Acme", issuer: "https://login.acme.org/realms/a", client_id: "c",
    secret_env_var: "CARLEGID_OIDC_CLIENT_SECRET", scopes: "openid email profile", allowed_domains: ["acme.org"],
    groups_claim: "groups", group_map: { devs: "Developers", vendors: "Vendors" }, secret: "file" },
  ldap: { ...base, url: "", start_tls: false, ca_file: "", bind_dn: "", password_env_var: "CARLEGID_LDAP_BIND_PASSWORD",
    base_dn: "", user_filter: "(uid={username})", timeout_s: 10, group_base_dn: "", group_filter: "(member={dn})" },
  groups: ["Developers", "Vendors"], scim_groups: ["Vendors"] };
const calls = [];
const client = { request: async (url, options) => {
  calls.push({ url, method: options?.method || "GET", body: options?.body || null });
  if (url === "/api/sso" && !options) return view;
  if (url.endsWith("/test")) return { ok: false, steps: [{ step: "discovery", ok: true, detail: "issuer x" },
    { step: "keys", ok: false, detail: "the provider publishes no key" }] };
  return { ...view, changed: ["label", "secret"] };
} };
globalThis.location = { origin: "http://192.168.1.5:8781" };
const inputs = (root) => walk(root).filter((n) => n.tagName === "INPUT");
const byKey = (root, key) => inputs(root).find((n) => n.attrs["data-key"] === key);
const render = async () => {
  const { renderSsoSettings } = await import("__JS__/components/sso_settings_section.js");
  const box = document.createElement("div");
  await renderSsoSettings(box, client);
  return box;
};
"""


def test_nothing_loads_at_start_up_and_the_catalog_is_complete():
    settings = (ROOT / "interface" / "js" / "components" / "settings_panel.js").read_text(encoding="utf-8")
    sections = (ROOT / "interface" / "js" / "components" / "access_sections.js").read_text(encoding="utf-8")
    assert "sso_settings" not in settings and 'import("./sso_settings_section.js")' in sections
    keys = json.loads((ROOT / "interface" / "i18n" / "keys.json").read_text(encoding="utf-8"))
    assert "Company sign-in (SSO and LDAP)" in keys and "kept by SCIM: left alone" in keys
    for path in sorted((ROOT / "interface" / "i18n").glob("??.json")):
        start_up = json.loads(path.read_text(encoding="utf-8"))
        page = json.loads((ROOT / "interface" / "i18n" / "pages" / "sso" / path.name).read_text(encoding="utf-8"))
        assert "Company sign-in (SSO and LDAP)" in start_up and not set(page) & set(start_up), path.name
        assert page["kept by SCIM: left alone"] and page["Turn it on"], path.name
    css = (ROOT / "interface" / "css" / "sso_settings.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion" in css and '[data-motion="reduce"]' in css


@needs_node
def test_the_cards_the_path_and_the_group_map():
    out = run_node(VIEW + """
const box = await render();
const cards = walk(box).filter((n) => n.tagName === "BUTTON" && n.attrs.role === "tab");
const badges = () => walk(box).filter((n) => n._cls?.has("sso-badge")).map((n) => n.className + ":" + n.textContent);
const path = () => walk(box).filter((n) => n.tagName === "LI" && n.parentNode?._cls?.has("sso-path"))
  .map((n) => n.className);
const first = { cards: cards.map((n) => n.className + "|" + n.textContent), badges: badges(), path: path(),
  text: box.textContent, styles: walk(document.head).map((n) => n.attrs?.href).filter(Boolean) };
const issuer = byKey(box, "issuer");
issuer.value = "";
issuer.dispatchEvent({ type: "input" });
const afterClear = path();
buttonWithText(box, "Add a row").click();
const rowInputs = inputs(box).filter((n) => n._cls.has("sso-map-group"));
rowInputs[rowInputs.length - 1].value = "Brand new";
rowInputs[rowInputs.length - 1].dispatchEvent({ type: "input" });
const dirty = walk(box).find((n) => n._cls?.has("sso-dirty"));
const mapped = badges();
cards[1].click();
const ldap = box.textContent;
console.log(JSON.stringify({ first, afterClear, badges: mapped, dirtyShown: !dirty.hidden, ldap }));
""")
    first = out["first"]
    assert first["cards"][0].startswith("sso-card ready chosen|") and "On and ready" in first["cards"][0]
    assert first["cards"][1].startswith("sso-card off|") and "Off" in first["cards"][1]
    assert first["styles"] == ["css/sso_settings.css"]
    assert "Sign in with Acme" in first["text"] and "http://192.168.1.5:8781/" in first["text"]
    assert "never gives or takes away the administrator role" in first["text"]
    assert "sso-badge ok:kept in the secret file" in first["badges"]
    assert "sso-badge exists:existing group" in first["badges"]
    assert "sso-badge scim:kept by SCIM: left alone" in first["badges"]
    assert first["path"] == ["done", "done", "done", "done"]                    # issuer, client id, on, groups
    assert out["afterClear"][0] == "todo"                                         # the path follows the typing
    assert "sso-badge new:new group, created empty" in out["badges"] and out["dirtyShown"]
    assert "Service account DN" in out["ldap"] and "People sign in with their directory name" in out["ldap"]


@needs_node
def test_save_sends_the_values_and_the_secret_once_and_test_shows_the_steps():
    out = run_node(VIEW + """
const box = await render();
const label = byKey(box, "label");
label.value = "Acme SSO";
label.dispatchEvent({ type: "input" });
const secret = inputs(box).find((n) => n.attrs.type === "password");
secret.value = "s3cr3t-value";
buttonWithText(box, "Test connection").click();
await tick(); await tick();
const checklist = walk(box).filter((n) => n.tagName === "LI" && n._cls.has("sso-step"))
  .map((n) => n.className + "|" + n.textContent);
const testCall = calls.find((c) => c.url.endsWith("/test"));
buttonWithText(box, "Save").click();
await tick(); await tick();
const put = calls.find((c) => c.method === "PUT");
const after = inputs(box).find((n) => n.attrs.type === "password");
console.log(JSON.stringify({ checklist, testCall, put, secretAfter: after.value, text: box.textContent }));
""")
    assert out["checklist"] == ["sso-step ok|✓Discovery documentissuer x",
                                "sso-step fail|✗Signing keysthe provider publishes no key"]
    assert out["testCall"]["url"] == "/api/sso/oidc/test" and "secret" not in out["testCall"]["body"]
    put = out["put"]
    assert put["url"] == "/api/sso/oidc" and put["body"]["secret"] == "s3cr3t-value"
    values = put["body"]["values"]
    assert values["label"] == "Acme SSO" and values["group_map"] == {"devs": "Developers", "vendors": "Vendors"}
    assert values["allowed_domains"] == ["acme.org"] and values["enabled"] is True
    assert "secret" not in values and out["secretAfter"] == ""
    assert "s3cr3t-value" not in out["text"]
