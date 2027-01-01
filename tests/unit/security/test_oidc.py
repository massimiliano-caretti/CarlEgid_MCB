"""
FEAT-20: sign-in with the identity provider (engine/security/auth/oidc.py, engine/api/routes/system/oidc_auth.py),
against a fake provider whose ID tokens are signed with a real RSA key: off by default; a verified identity of an
allowed domain gets an ordinary account (the same one next time); a token signed with another key, for another
audience, with another nonce or with "alg: none" is refused; a state works once; an unverified e-mail gets no account;
a signed-in account links the identity to itself.
"""

from __future__ import annotations

import json
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from engine.security.auth import oidc

ISSUER = "http://127.0.0.1:9/realms/acme"
ORIGIN = "http://127.0.0.1:8781"


class Provider:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.nonce, self.claims, self.signing, self.alg = "", {}, None, "RS256"

    def jwks(self):
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**public, "kid": "k1", "use": "sig", "alg": "RS256"}]}

    def token(self):
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "carlegid", "sub": "u-123", "iat": now, "exp": now + 300, "nonce": self.nonce,
                  "email": "anna@acme.org", "email_verified": True, "preferred_username": "anna.b", "name": "Anna B",
                  **self.claims}
        if self.alg == "none":
            return jwt.encode(claims, None, algorithm="none")
        return jwt.encode(claims, self.signing or self.key, algorithm="RS256", headers={"kid": "k1"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": ISSUER + "/auth",
                                             "token_endpoint": ISSUER + "/token", "jwks_uri": ISSUER + "/certs"})
        if path.endswith("/certs"):
            return httpx.Response(200, json=self.jwks())
        if path.endswith("/token"):
            form = parse_qs(request.content.decode())
            assert form["code_verifier"][0] and form["grant_type"] == ["authorization_code"]
            return httpx.Response(200, json={"id_token": self.token(), "access_token": "x", "token_type": "Bearer"})
        return httpx.Response(404)


@pytest.fixture()
def provider(isolated_settings, monkeypatch):
    fake = Provider()
    monkeypatch.setattr(oidc, "TRANSPORT", httpx.MockTransport(fake.handler))
    oidc._discovered.clear()
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        services = client.app.state.services
        services.settings.integrations["oidc"] = {"enabled": True, "label": "Acme", "issuer": ISSUER,
                                                  "client_id": "carlegid", "create_accounts": True,
                                                  "allowed_domains": ["acme.org"]}
        yield fake, client


def _sign_in(fake, client, headers=None, link=False, **expect):
    started = client.post("/api/auth/oidc/start", json={"origin": ORIGIN, "link": link}, headers=headers or {})
    assert started.status_code == 200, started.text
    query = parse_qs(urlsplit(started.json()["authorization_url"]).query)
    assert query["code_challenge_method"] == ["S256"] and query["redirect_uri"] == [ORIGIN + "/"]
    fake.nonce = query["nonce"][0]
    done = client.post("/api/auth/oidc/complete", json={"state": query["state"][0], "code": "the-code"},
                       headers=headers or {})
    return done, query["state"][0]


def test_off_by_default(isolated_settings):
    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/config").json()["access"]["oidc"] == {"enabled": False, "label": "SSO"}
        assert client.post("/api/auth/oidc/start", json={"origin": ORIGIN}).status_code == 409


def test_a_verified_identity_signs_in_and_every_forgery_is_refused(provider):
    fake, client = provider
    assert client.get("/api/config").json()["access"]["oidc"] == {"enabled": True, "label": "Acme"}
    done, state = _sign_in(fake, client)
    assert done.status_code == 200, done.text
    user = done.json()["user"]
    assert user["username"] == "anna.b" and user["role"] == "user" and done.json()["token"]
    again, _ = _sign_in(fake, client)
    assert again.json()["user"]["id"] == user["id"]                            # the same account next time
    assert client.post("/api/auth/oidc/complete", json={"state": state, "code": "c"}).status_code == 401  # once
    for change in ({"signing": fake.other}, {"claims": {"aud": "someone-else"}}, {"alg": "none"},
                   {"claims": {"exp": int(time.time()) - 3600}}):
        for name, value in change.items():
            setattr(fake, name, value)
        refused, _ = _sign_in(fake, client)
        assert refused.status_code == 401, change
        fake.signing, fake.claims, fake.alg = None, {}, "RS256"
    original = fake.token

    def wrong_nonce():
        fake.nonce = "not-the-one"
        return original()

    fake.token = wrong_nonce
    assert _sign_in(fake, client)[0].status_code == 401
    fake.token = original
    fake.claims = {"sub": "u-999", "email_verified": False}
    assert _sign_in(fake, client)[0].status_code == 401                       # an unverified e-mail: no account


def test_a_signed_in_account_links_its_identity(provider):
    fake, client = provider
    client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"})
    mine = client.post("/api/auth/register", json={"username": "marco", "password": "password123-test-passphrase"}).json()
    headers = {"Authorization": f"Bearer {mine['token']}"}
    fake.claims = {"sub": "u-777", "email": "marco@elsewhere.com"}           # not an allowed domain: linking is
    done, _ = _sign_in(fake, client, headers=headers, link=True)                # the account's own choice
    assert done.status_code == 200 and done.json()["user"]["id"] == mine["user"]["id"]
    assert _sign_in(fake, client)[0].json()["user"]["id"] == mine["user"]["id"]
    assert client.post("/api/auth/oidc/start", json={"origin": ORIGIN, "link": True}).status_code == 401
