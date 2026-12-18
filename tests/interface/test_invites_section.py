"""
UNS-22: the owner's invite codes and phone set-up (interface/js/components/invites_section.js, invites_phone.js) and
the invite field of the sign-up form (account_panel.js), in node with the fake DOM of test_artifacts_interface.py:

  - nothing of the section loads at start-up: Settings > Users and network imports it when its section first opens,
    its strings live in their own catalog, and the existing user controls stay;
  - the owner sees the mode, the codes and the phone set-up; "Make a code" sends the chosen uses / lifetime / note and
    shows the code once with its QR code; revoking asks first; the mode radios PUT the mode;
  - a person who scanned the QR code (?invite=...) gets the sign-up form with the code filled in, the code is taken out
    of the address, and the registration sends it; at this computer there is no invite field.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.interface.test_pronunciation_editor import module_graph

ROOT = Path(__file__).resolve().parents[2]
PAGE = {"mode": "open", "settings_file": "/x/config/settings.local.yaml",
        "limits": {"max_uses": 100, "max_hours": 2160, "max_active": 50},
        "invites": [{"id": "i1", "hint": "ABCD-…", "note": "tablet", "max_uses": 2, "uses": 1, "state": "active",
                     "expires_at": "2026-12-01T10:00:00+00:00", "created_at": "2026-11-24T10:00:00+00:00",
                     "revoked_at": None, "joined": [{"user_id": "u1", "username": "anna", "used_at": "x"}]},
                    {"id": "i2", "hint": "WXYZ-…", "note": "", "max_uses": 1, "uses": 0, "state": "revoked",
                     "expires_at": "2026-12-01T10:00:00+00:00", "created_at": "2026-11-20T10:00:00+00:00",
                     "revoked_at": "2026-11-21T10:00:00+00:00", "joined": []}],
        "events": [{"created_at": "2026-11-24T10:00:00+00:00", "event": "refused", "outcome": "denied",
                    "summary": "an invite code that does not work", "address": "192.168.1.9"}],
        "lan": {"lan_access": True, "https": True, "addresses": ["https://192.168.1.10:8781"], "authority": True,
                "fingerprints": {"server": "AA:BB", "authority": "CC:DD"}}}
SETUP = r"""
const PAGE = __PAGE__;
const { renderInvitesSection } = await import("__JS__/components/invites_section.js");
const radios = (root) => walk(root).filter((n) => n.tagName === "input" && n.attrs.type === "radio");
"""


def test_nothing_of_the_section_loads_at_start_up():
    assert not [name for name in module_graph() if "invites_" in name]
    settings = (ROOT / "interface" / "js" / "components" / "settings_panel.js").read_text(encoding="utf-8")
    sections = (ROOT / "interface" / "js" / "components" / "access_sections.js").read_text(encoding="utf-8")
    assert 'from "./access_sections.js"' in settings and 'from "./invites' not in settings + sections
    assert re.search(r'import\("\./invites_section\.js"\)', sections)            # the folded sections (PC-4.2)
    assert 't("New user")' in settings and 't("New password")' in settings        # the user controls stay
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "invites" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)
    assert "Invite codes and phone set-up (QR code)" in start_up and "Invite code from the owner" in start_up


@needs_node
def test_the_owner_makes_revokes_and_switches_the_mode():
    out = run_node(SETUP.replace("__PAGE__", json.dumps(PAGE)) + """
const client = fakeClient({
  "/api/invites/mode": (path, options) => ({ ...PAGE, mode: options.body.mode }),
  "/api/invites/qr": { links: [{ address: "https://192.168.1.10:8781", url: "https://192.168.1.10:8781/", qr_svg: "<svg/>" }] },
  "/api/invites/i1/revoke": { invite: { ...PAGE.invites[0], state: "revoked" } },
  "/api/invites": (path, options) => (options.method === "POST"
    ? { invite: PAGE.invites[0], code: "ABCD-EFGH-JKMN-PQRS",
        links: [{ address: "https://192.168.1.10:8781", url: "https://192.168.1.10:8781/?invite=ABCD-EFGH-JKMN-PQRS", qr_svg: "<svg/>" }] }
    : PAGE) });
const box = new FakeNode("details");
await renderInvitesSection(box, client);
const shown = { radios: radios(box).length, open: radios(box)[0].checked === true || radios(box)[0].attrs.checked !== undefined,
  text: ["tablet", "1 of 2 used", "joined: @anna", "revoked", "AA:BB", "CC:DD", "Phone set-up", "wrong code"]
    .filter((s) => !box.textContent.includes(s)), revokeButtons: buttonsNamed(box, "Revoke").length };
await buttonsNamed(box, "Make a code")[0].click(); await tick();
const created = { code: box.textContent.includes("ABCD-EFGH-JKMN-PQRS"), link: box.textContent.includes("?invite=ABCD-EFGH-JKMN-PQRS"),
  once: box.textContent.includes("Shown only now") };
buttonsNamed(box, "Revoke")[0].click(); await tick();
const asked = layer.lastElementChild.textContent.includes("ABCD-…");
await buttonsNamed(layer.lastElementChild, "Revoke").at(-1).click(); await tick(); await tick();
await radios(box)[1].dispatch("change"); await tick();
await buttonsNamed(box, "QR code of CarlEgid's local authority")[0].click(); await tick();
console.log(JSON.stringify({ shown, created, asked, calls: client.calls }));
""")
    assert out["shown"] == {"radios": 3, "open": True, "text": [], "revokeButtons": 1}       # only the usable code
    assert out["created"] == {"code": True, "link": True, "once": True} and out["asked"]
    calls = [(c["method"], c["path"], c["body"]) for c in out["calls"]]
    assert calls[0] == ("GET", "/api/invites", None)
    assert calls[1] == ("POST", "/api/invites", {"max_uses": 1, "expires_in_hours": 168, "note": ""})
    assert ("POST", "/api/invites/i1/revoke", None) in calls
    assert ("PUT", "/api/invites/mode", {"mode": "invite"}) in calls
    assert calls[-1] == ("POST", "/api/invites/qr", {"target": "authority"})
    assert not [c for c in calls if "role" in json.dumps(c[2] or {})]                       # never a role


ACCOUNT = r"""
globalThis.location.search = "?invite=ABCD-EFGH-JKMN-PQRS&x=1";
const replaced = [];
globalThis.history = { state: null, replaceState: (state, title, url) => replaced.push(url) };
const { AccountPanel } = await import("__JS__/components/account_panel.js");
const { appState } = await import("__JS__/state/app_state.js");
const inputs = (root) => walk(root).filter((n) => n.tagName === "input");
const byPlaceholder = (root, text) => inputs(root).find((n) => n.attrs.placeholder === text);
"""


@needs_node
def test_a_scanned_code_fills_the_sign_up_form_and_is_sent():
    out = run_node(ACCOUNT + """
appState.set({ config: { access: { local: false, registration: true, invite_required: true } } });
const sent = [];
const panel = Object.create(AccountPanel.prototype);
panel.client = { register: async (...args) => { sent.push(args); return { user: { display_name: "Anna" }, token: "t" }; },
  setToken() {} };
panel.onAccountChanged = async () => {};
panel.requireLogin();
const dialog = layer.lastElementChild;
const field = byPlaceholder(dialog, "XXXX-XXXX-XXXX-XXXX");
const form = { title: dialog.textContent.includes("Create an account"), value: field?.value, label: dialog.textContent.includes("Invite code from the owner") };
byPlaceholder(dialog, "user name").value = "anna";
byPlaceholder(dialog, "password").value = "segreta123-test-passphrase";
byPlaceholder(dialog, "the same password again").value = "segreta123-test-passphrase";
byClass(dialog, "person-genders")[0].querySelector = () => ({ value: "neutral" });
await buttonsNamed(dialog, "Create account")[0].click(); await tick();
appState.set({ config: { access: { local: true, registration: true } } });
panel.pendingLogin = null;
panel.openLogin("register");
const local = byPlaceholder(layer.lastElementChild, "XXXX-XXXX-XXXX-XXXX") === undefined;
console.log(JSON.stringify({ form, sent, replaced, local }));
""")
    assert out["form"] == {"title": True, "value": "ABCD-EFGH-JKMN-PQRS", "label": True}
    assert out["sent"] == [["anna", "segreta123-test-passphrase", None, "neutral", "ABCD-EFGH-JKMN-PQRS"]]
    assert out["replaced"] == ["/?x=1"]                                 # the code is taken out of the address
    assert out["local"] is True                                         # at this computer: no invite field
