"""
Signing in with the identity provider (engine/security/auth/oidc.py, sso_groups.py, the routes /api/auth/oidc/start and
/complete) against a real Keycloak: the stand-in of scripts/trials/trial_oidc.py on 127.0.0.1 (dev mode), a realm with
a public PKCE client, two people (alex@example.org in two groups, sam@elsewhere.test in none) and a "groups" claim in
the ID token. The browser is played by httpx: the real authorization address, Keycloak's real login form, its real
redirect with the code; the app is in-process (TestClient: no engine is started). One check per switch:

  integrations.oidc.enabled          off: no SSO (409); on: alex signs in, the same account next time; a state works
                                     once; a wrong password at the provider gives no code
  integrations.oidc.create_accounts  off: a verified identity with no linked account is refused; on: an account is
                                     made for an allowed domain only (sam's domain is not allowed)
  integrations.oidc.group_map_all    on: the token's unmapped groups become CarlEgid groups of that name; off: only the
                                     mapped one follows
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

ORIGIN = "http://127.0.0.1:8781"          # the interface's address the provider redirects to (never contacted here)
FORM = re.compile(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', re.S)


def _options(standin: dict, **extra) -> dict:
    return {"enabled": True, "label": "Trial", "issuer": standin["issuer"], "client_id": standin["client_id"],
            "scopes": "openid email profile", "create_accounts": True, "allowed_domains": ["example.org"],
            "groups_claim": "groups", **extra}


@pytest.fixture()
def app(standin, isolated_settings):
    from engine.main import create_app
    from engine.security.auth import oidc

    oidc._discovered.clear()
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        yield client
    oidc._discovered.clear()


def _code_from_provider(authorization_url: str, username: str, password: str) -> dict:
    """What a browser does: open the address, fill Keycloak's login form, read the redirect (never followed)."""
    with httpx.Client(timeout=30, follow_redirects=True) as browser:
        page = browser.get(authorization_url)
        found = FORM.search(page.text)
        assert page.status_code == 200 and found, page.text[:500]
        # Keycloak marks its session cookies Secure; a browser still sends them to a loopback address over http (a
        # secure context), httpx does not: they are sent by hand, as the browser would
        cookies = "; ".join(f"{cookie.name}={cookie.value}" for cookie in browser.cookies.jar)
        answer = browser.post(html.unescape(found.group(1)), data={"username": username, "password": password,
                                                                   "credentialId": ""},
                              headers={"Cookie": cookies}, follow_redirects=False)
    if answer.status_code not in (302, 303):
        return {}
    location = answer.headers["location"]
    assert location.startswith(ORIGIN + "/"), location
    return {key: values[0] for key, values in parse_qs(urlsplit(location).query).items()}


def _sign_in(client, standin: dict, person: str, password: str | None = None):
    started = client.post("/api/auth/oidc/start", json={"origin": ORIGIN})
    assert started.status_code == 200, started.text
    url = started.json()["authorization_url"]
    query = parse_qs(urlsplit(url).query)
    assert url.startswith(standin["issuer"]) and query["code_challenge_method"] == ["S256"]
    back = _code_from_provider(url, person, password or standin["people"][person]["password"])
    if not back.get("code"):
        return None, back
    done = client.post("/api/auth/oidc/complete", json={"state": back["state"], "code": back["code"]})
    return done, back


def _groups(client, user_id: str) -> set[str]:
    from engine.security.auth import user_groups

    services = client.app.state.services
    return {group["name"] for group in user_groups.listing(services) if user_id in group["members"]}


def test_oidc_enabled_signs_in_through_the_provider(standin, app):
    settings = app.app.state.services.settings
    assert app.post("/api/auth/oidc/start", json={"origin": ORIGIN}).status_code == 409        # off
    settings.integrations["oidc"] = _options(standin)
    assert app.get("/api/config").json()["access"]["oidc"] == {"enabled": True, "label": "Trial"}
    done, back = _sign_in(app, standin, "alex")
    assert done is not None and done.status_code == 200, (done.text if done is not None else back)
    user = done.json()["user"]
    assert user["role"] == "user" and done.json()["token"]
    again, _ = _sign_in(app, standin, "alex")
    assert again.json()["user"]["id"] == user["id"]                                           # the same account
    reused = app.post("/api/auth/oidc/complete", json={"state": back["state"], "code": back["code"]})
    assert reused.status_code == 401                                                          # a state works once
    refused, _ = _sign_in(app, standin, "alex", password="not-the-password")
    assert refused is None                                                                    # no code at all


def test_oidc_create_accounts(standin, app):
    settings = app.app.state.services.settings
    settings.integrations["oidc"] = _options(standin, create_accounts=False)
    done, _ = _sign_in(app, standin, "alex")
    assert done.status_code == 401                                                            # nobody linked
    settings.integrations["oidc"] = _options(standin)
    done, _ = _sign_in(app, standin, "alex")
    assert done.status_code == 200, done.text
    stranger, _ = _sign_in(app, standin, "sam")
    assert stranger.status_code == 401                                                        # not an allowed domain


def test_oidc_group_map_all(standin, app):
    settings = app.app.state.services.settings
    settings.integrations["oidc"] = _options(standin, group_map={"developers": "Developers"})
    done, _ = _sign_in(app, standin, "alex")
    user = done.json()["user"]
    assert _groups(app, user["id"]) == {"Developers"}
    settings.integrations["oidc"] = _options(standin, group_map={"developers": "Developers"}, group_map_all=True)
    _sign_in(app, standin, "alex")
    assert _groups(app, user["id"]) == {"Developers", "reviewers"}
