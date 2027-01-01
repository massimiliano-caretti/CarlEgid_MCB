"""
Trial cpu-oidc (CPU lane): signing in with the identity provider against a real Keycloak, quay.io/keycloak/keycloak:
26.8.2 in dev mode (scripts/trials/standins.py, about 470 MB, pulled by `plan_cpu_extra.py --prepare`), on
127.0.0.1:8790-8796, its administrator's password random for the trial; removed at the end.

Provisioned here through Keycloak's admin REST API: a realm "trial" with a public client "carlegid" (standard flow,
PKCE S256, the redirect http://127.0.0.1:8781/), a "groups" claim in the ID token, two people (alex@example.org in
developers and reviewers, sam@elsewhere.test in none; e-mails verified). The live checks (tests/integration/trials_live/
test_live_oidc.py) play the browser through Keycloak's real login form, one per switch: integrations.oidc.enabled,
.create_accounts, .group_map_all; all three stay "opt-in by design" (enterprise sign-in), the trial writes their live
result. What it cannot show: another provider's quirks (Entra ID, Okta, Google), a confidential client with a secret,
HTTPS (the provider is on loopback, which CarlEgid's address guard allows as a private address).
"""

from __future__ import annotations

import json
import secrets
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "cpu-oidc"
TARGETS = ["tests/integration/trials_live/test_live_oidc.py"]
CHECKS = {
    "integrations.oidc.enabled": ("test_oidc_enabled_signs_in_through_the_provider",),
    "integrations.oidc.create_accounts": ("test_oidc_create_accounts",),
    "integrations.oidc.group_map_all": ("test_oidc_group_map_all",),
}
REALM, CLIENT = "trial", "carlegid"
REDIRECT = "http://127.0.0.1:8781/"


def people() -> dict[str, dict]:
    return {"alex": {"email": "alex@example.org", "first": "Alex", "last": "Trial", "groups": ["/developers", "/reviewers"],
                     "password": "alex-" + secrets.token_urlsafe(12)},
            "sam": {"email": "sam@elsewhere.test", "first": "Sam", "last": "Trial", "groups": [],
                    "password": "sam-" + secrets.token_urlsafe(12)}}


def realm(rows: dict[str, dict]) -> dict:
    """The realm representation POSTed to /admin/realms: client, groups, people, the groups claim."""
    mapper = {"name": "groups", "protocol": "openid-connect", "protocolMapper": "oidc-group-membership-mapper",
              "config": {"full.path": "false", "id.token.claim": "true", "access.token.claim": "true",
                         "userinfo.token.claim": "true", "claim.name": "groups"}}
    client = {"clientId": CLIENT, "publicClient": True, "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
              "redirectUris": [REDIRECT], "webOrigins": ["+"], "attributes": {"pkce.code.challenge.method": "S256"},
              "protocolMappers": [mapper]}
    users = [{"username": name, "email": row["email"], "emailVerified": True, "firstName": row["first"],
              "lastName": row["last"], "enabled": True, "groups": row["groups"],
              "credentials": [{"type": "password", "value": row["password"], "temporary": False}]}
             for name, row in rows.items()]
    return {"realm": REALM, "enabled": True, "sslRequired": "none", "clients": [client],
            "groups": [{"name": "developers"}, {"name": "reviewers"}], "users": users}


def _call(method: str, url: str, token: str = "", body: dict | None = None, form: dict | None = None) -> dict:
    data, headers = None, {}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=60) as answer:
        text = answer.read()
    return json.loads(text) if text else {}


def provision(password: str, rows: dict[str, dict], call=_call):
    def apply(running: standins.Running) -> dict:
        base = running.base_url
        token = call("POST", f"{base}/realms/master/protocol/openid-connect/token",
                     form={"grant_type": "password", "client_id": "admin-cli", "username": "admin",
                           "password": password})["access_token"]
        call("POST", f"{base}/admin/realms", token=token, body=realm(rows))
        issuer = f"{base}/realms/{REALM}"
        found = call("GET", f"{issuer}/.well-known/openid-configuration")
        if found.get("issuer") != issuer:
            raise RuntimeError(f"Keycloak names another issuer: {found.get('issuer')}")
        return {"issuer": issuer, "client_id": CLIENT, "people": {name: {"password": row["password"],
                                                                         "email": row["email"]}
                                                                  for name, row in rows.items()}}
    return apply


def main(argv: list[str] | None = None) -> int:
    args = standins.trial_parser(__doc__.split("\n\n")[0]).parse_args(argv)
    common.finish_on_sigterm()
    password = "admin-" + secrets.token_urlsafe(16)

    def running(item, ready=None):
        return standins.Running(item, env={"KC_BOOTSTRAP_ADMIN_PASSWORD": password}, ready=ready)

    return standins.run_trial(TRIAL, standins.OIDC, TARGETS, CHECKS, args.facts, args.out,
                              provision=provision(password, people()), python=args.python, running=running)


if __name__ == "__main__":
    sys.exit(main())
