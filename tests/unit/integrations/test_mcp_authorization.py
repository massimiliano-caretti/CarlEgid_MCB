"""
CarlEgid's own OAuth authorization server for `carlegid mcp-serve --http` (MCPP-C4,
engine/integrations/mcp_authorization.py): registration of public clients with safe redirect URIs only, the
authorization request checked in RFC 6749 order (a bad client or redirect is never redirected), PKCE S256 only, the
owner's single answer (never more scope than asked, only the offered durations), single-use codes (a second use revokes
the grant), refresh rotation with reuse detection, audience binding, revocation, expiry, and the store on disk (only
digests, mode 600, a restart signs nobody out, an unreadable file is kept aside).
"""

from __future__ import annotations

import json
import os
import stat
from urllib.parse import parse_qs, urlsplit

import pytest

from engine.integrations import mcp_authorization as ma
from engine.integrations.mcp_authorization import McpAuthorization, OAuthProblem, s256

RESOURCE = "http://127.0.0.1:8789/mcp"
REDIRECT = "http://127.0.0.1:33418/callback"
VERIFIER = "v" * 43 + "erifier-0123456789"


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def server(tmp_path):
    clock = Clock()
    return McpAuthorization(tmp_path / ma.FILE_NAME, clock), clock


def _register(store, **extra):
    return store.register({"client_name": "Editor", "redirect_uris": [REDIRECT], **extra})["client_id"]


def _params(client_id, **extra):
    params = {"response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "state": "s-1",
              "code_challenge": s256(VERIFIER), "code_challenge_method": "S256", "scope": "mcp:read mcp:full"}
    params.update(extra)
    return {key: value for key, value in params.items() if value is not None}


def _query(url):
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


def _approved(store, client_id, scope="mcp:full", days=30, **extra):
    request_id = store.begin(_params(client_id, **extra), RESOURCE)
    answer = _query(store.decide(request_id, True, scope, days))
    assert answer["state"] == "s-1"
    return answer["code"]


def _tokens(store, client_id, scope="mcp:full", days=30):
    code = _approved(store, client_id, scope, days)
    return store.token({"grant_type": "authorization_code", "code": code, "client_id": client_id,
                        "redirect_uri": REDIRECT, "code_verifier": VERIFIER, "resource": RESOURCE})


# --------------------------------------------------------------------------- registration

def test_a_refused_registration_writes_nothing(tmp_path):
    store = McpAuthorization(tmp_path / ma.FILE_NAME)
    with pytest.raises(OAuthProblem):
        store.register({"redirect_uris": []})
    assert not store.path.exists()


@pytest.mark.parametrize("uri", ["http://192.168.1.5/cb", "http://evil.example/cb", "javascript:alert(1)",
                                 "data:text/html,x", "file:///etc/passwd", "https://ok.example/cb#frag",
                                 "https://user:pw@ok.example/cb", "ftp://ok.example/cb", "", "https:///nohost",
                                 "http://127.0.0.1:99999/cb", "https://ok.example/a b"])
def test_unsafe_redirect_uris_are_refused(server, uri):
    store, _ = server
    with pytest.raises(OAuthProblem) as caught:
        store.register({"redirect_uris": [uri]})
    assert caught.value.error == "invalid_redirect_uri"


def test_safe_redirect_uris_and_the_answer(server):
    store, _ = server
    answer = store.register({"client_name": "Editor\x00\n", "redirect_uris": [
        REDIRECT, "http://localhost/cb", "http://[::1]:9/cb", "https://app.example/cb", "com.example.app:/cb"],
        "token_endpoint_auth_method": "client_secret_basic"})
    assert answer["client_id"].startswith("gcl_") and answer["token_endpoint_auth_method"] == "none"
    assert answer["client_name"] == "Editor" and "client_secret" not in answer
    assert answer["grant_types"] == ["authorization_code", "refresh_token"] and answer["response_types"] == ["code"]


@pytest.mark.parametrize("metadata", [{"grant_types": ["client_credentials"]}, {"grant_types": ["implicit"]},
                                      {"response_types": ["token"]}, {"redirect_uris": [REDIRECT] * 11}])
def test_registration_refuses_other_grants_and_too_many_uris(server, metadata):
    store, _ = server
    with pytest.raises(OAuthProblem):
        store.register({"redirect_uris": [REDIRECT], **metadata})


def test_registrations_are_limited_and_unapproved_ones_forgotten(server, monkeypatch):
    store, clock = server
    monkeypatch.setattr(ma, "MAX_CLIENTS", 3)
    for _ in range(3):
        _register(store)
    with pytest.raises(OAuthProblem):
        _register(store)
    clock.now += ma.UNUSED_CLIENT_S + 1
    assert _register(store) and len(store.clients) == 1


# --------------------------------------------------------------------------- the authorization request

def test_a_bad_client_or_redirect_is_never_redirected(server):
    store, _ = server
    client_id = _register(store)
    for params in (_params("gcl_unknown"), _params(client_id, redirect_uri="https://evil.example/cb"),
                   _params(client_id, redirect_uri="http://127.0.0.1:33418/other")):
        with pytest.raises(OAuthProblem) as caught:
            store.begin(params, RESOURCE)
        assert caught.value.redirect == ""


def test_a_loopback_redirect_may_change_port_only(server):
    store, _ = server
    client_id = _register(store)
    assert store.begin(_params(client_id, redirect_uri="http://127.0.0.1:50123/callback"), RESOURCE)
    with pytest.raises(OAuthProblem):
        store.begin(_params(client_id, redirect_uri="http://localhost:50123/callback"), RESOURCE)   # another host


@pytest.mark.parametrize("change, error", [
    ({"response_type": "token"}, "unsupported_response_type"),
    ({"code_challenge": None}, "invalid_request"),
    ({"code_challenge": "short"}, "invalid_request"),
    ({"code_challenge_method": "plain"}, "invalid_request"),
    ({"code_challenge_method": None}, "invalid_request"),          # absent = plain: refused
])
def test_pkce_s256_and_code_are_required_and_the_error_goes_back(server, change, error):
    store, _ = server
    client_id = _register(store)
    with pytest.raises(OAuthProblem) as caught:
        store.begin(_params(client_id, **change), RESOURCE)
    answer = _query(caught.value.redirect)
    assert caught.value.redirect.startswith(REDIRECT) and answer["error"] == error and answer["state"] == "s-1"


def test_no_resource_is_an_invalid_target(server):
    store, _ = server
    with pytest.raises(OAuthProblem) as caught:
        store.begin(_params(_register(store)), "")
    assert caught.value.error == "invalid_target" and caught.value.redirect


def test_pending_requests_are_limited_and_expire(server, monkeypatch):
    store, clock = server
    monkeypatch.setattr(ma, "MAX_PENDING", 2)
    client_id = _register(store)
    first = store.begin(_params(client_id), RESOURCE)
    store.begin(_params(client_id), RESOURCE)
    with pytest.raises(OAuthProblem) as caught:
        store.begin(_params(client_id), RESOURCE)
    assert caught.value.error == "temporarily_unavailable"
    clock.now += ma.REQUEST_TTL_S + 1
    assert store.view(first) is None
    with pytest.raises(LookupError):
        store.decide(first, True)


# --------------------------------------------------------------------------- the owner's answer

def test_the_owner_sees_the_request_and_answers_once(server):
    store, _ = server
    client_id = _register(store)
    request_id = store.begin(_params(client_id, scope="mcp:read offline_access"), RESOURCE)
    view = store.view(request_id)
    assert view["client_name"] == "Editor" and view["local"] is True and view["redirect_host"] == "127.0.0.1:33418"
    assert view["scopes_requested"] == ["mcp:read"] and view["scopes_allowed"] == ["mcp:read"]
    with pytest.raises(ValueError):
        store.decide(request_id, True, "mcp:full")                      # never more than asked
    with pytest.raises(ValueError):
        store.decide(request_id, True, "mcp:read", 1000)               # only the offered durations
    denied = _query(store.decide(request_id, False))
    assert denied["error"] == "access_denied" and denied["state"] == "s-1" and "code" not in denied
    with pytest.raises(LookupError):
        store.decide(request_id, True, "mcp:read")


def test_no_scope_asked_lets_the_owner_choose(server):
    store, _ = server
    request_id = store.begin(_params(_register(store), scope=None), RESOURCE)
    assert store.view(request_id)["scopes_allowed"] == ["mcp:read", "mcp:full"]


def test_the_owner_may_always_grant_less_than_asked(server):
    store, _ = server
    client_id = _register(store)
    request_id = store.begin(_params(client_id, scope="mcp:full"), RESOURCE)
    view = store.view(request_id)
    assert view["scopes_requested"] == ["mcp:full"] and view["scopes_allowed"] == ["mcp:read", "mcp:full"]
    code = _query(store.decide(request_id, True, "mcp:read"))["code"]
    answer = store.token({"grant_type": "authorization_code", "code": code, "client_id": client_id,
                          "redirect_uri": REDIRECT, "code_verifier": VERIFIER, "resource": RESOURCE})
    assert answer["scope"] == "mcp:read" and store.introspect(answer["access_token"])["read_only"] is True


def test_the_client_name_loses_control_and_format_characters(server):
    store, _ = server
    answer = store.register({"client_name": "Good\u202eliveR\u200b\n", "redirect_uris": [REDIRECT]})
    assert answer["client_name"] == "GoodliveR"
    assert store.register({"client_name": "\u202e\u2066", "redirect_uris": [REDIRECT]})["client_name"] == "MCP client"


# --------------------------------------------------------------------------- the token endpoint

def test_the_code_flow_gives_audience_bound_tokens(server):
    store, _ = server
    client_id = _register(store)
    tokens = _tokens(store, client_id, "mcp:read")
    assert tokens["token_type"] == "Bearer" and tokens["scope"] == "mcp:read"
    assert tokens["access_token"].startswith("gat_") and tokens["refresh_token"].startswith("grt_")
    assert tokens["expires_in"] == ma.ACCESS_TTL_S
    found = store.introspect(tokens["access_token"])
    assert found["active"] and found["read_only"] is True and found["resource"] == RESOURCE
    assert store.introspect(tokens["refresh_token"]) == {"active": False}     # a refresh token opens nothing
    assert store.introspect("gat_nothing") == {"active": False}


@pytest.mark.parametrize("change, error", [
    ({"code_verifier": "w" * 50}, "invalid_grant"),
    ({"code_verifier": ""}, "invalid_grant"),
    ({"redirect_uri": "http://127.0.0.1:33418/other"}, "invalid_grant"),
    ({"redirect_uri": None}, "invalid_grant"),                          # it was in the request: required
    ({"resource": "http://127.0.0.1:9000/mcp"}, "invalid_target"),
    ({"code": "gac_forged"}, "invalid_grant"),
])
def test_the_code_exchange_checks_everything(server, change, error):
    store, _ = server
    client_id = _register(store)
    form = {"grant_type": "authorization_code", "code": _approved(store, client_id), "client_id": client_id,
            "redirect_uri": REDIRECT, "code_verifier": VERIFIER, **change}
    with pytest.raises(OAuthProblem) as caught:
        store.token({key: value for key, value in form.items() if value is not None})
    assert caught.value.error == error


def test_a_code_belongs_to_its_client(server):
    store, _ = server
    mine, other = _register(store), _register(store)
    code = _approved(store, mine)
    with pytest.raises(OAuthProblem) as caught:
        store.token({"grant_type": "authorization_code", "code": code, "client_id": other,
                     "redirect_uri": REDIRECT, "code_verifier": VERIFIER})
    assert caught.value.error == "invalid_grant"
    with pytest.raises(OAuthProblem) as caught:
        store.token({"grant_type": "authorization_code", "code": code, "client_id": "gcl_nobody"})
    assert caught.value.error == "invalid_client" and caught.value.status == 401


def test_a_code_used_twice_revokes_its_grant(server):
    store, _ = server
    client_id = _register(store)
    code = _approved(store, client_id)
    form = {"grant_type": "authorization_code", "code": code, "client_id": client_id, "redirect_uri": REDIRECT,
            "code_verifier": VERIFIER}
    tokens = store.token(form)
    with pytest.raises(OAuthProblem):
        store.token(form)
    assert store.introspect(tokens["access_token"]) == {"active": False} and store.grants == {}


def test_an_expired_code_is_refused(server):
    store, clock = server
    client_id = _register(store)
    code = _approved(store, client_id)
    clock.now += ma.CODE_TTL_S + 1
    with pytest.raises(OAuthProblem):
        store.token({"grant_type": "authorization_code", "code": code, "client_id": client_id,
                     "redirect_uri": REDIRECT, "code_verifier": VERIFIER})


def test_other_grant_types_are_refused(server):
    store, _ = server
    for grant_type in ("client_credentials", "password", "implicit", ""):
        with pytest.raises(OAuthProblem) as caught:
            store.token({"grant_type": grant_type, "client_id": _register(store)})
        assert caught.value.error == "unsupported_grant_type"


def test_refresh_rotates_and_a_reused_refresh_token_revokes_the_grant(server):
    store, _ = server
    client_id = _register(store)
    first = _tokens(store, client_id)
    second = store.token({"grant_type": "refresh_token", "refresh_token": first["refresh_token"],
                          "client_id": client_id, "resource": RESOURCE})
    assert second["refresh_token"] != first["refresh_token"] and store.introspect(second["access_token"])["active"]
    with pytest.raises(OAuthProblem) as caught:                         # the old one again: a stolen copy
        store.token({"grant_type": "refresh_token", "refresh_token": first["refresh_token"], "client_id": client_id})
    assert caught.value.error == "invalid_grant"
    assert store.introspect(second["access_token"]) == {"active": False} and store.grants == {}
    with pytest.raises(OAuthProblem):
        store.token({"grant_type": "refresh_token", "refresh_token": second["refresh_token"], "client_id": client_id})


def test_refresh_may_narrow_never_widen_and_stays_with_its_client_and_resource(server):
    store, _ = server
    client_id, other = _register(store), _register(store)
    full = _tokens(store, client_id, "mcp:full")
    narrowed = store.token({"grant_type": "refresh_token", "refresh_token": full["refresh_token"],
                            "client_id": client_id, "scope": "mcp:read"})
    assert narrowed["scope"] == "mcp:read" and store.introspect(narrowed["access_token"])["read_only"] is True
    read = _tokens(store, client_id, "mcp:read")
    for form, error in (({"scope": "mcp:full"}, "invalid_scope"), ({"scope": "admin"}, "invalid_scope"),
                        ({"client_id": other}, "invalid_grant"),
                        ({"resource": "http://127.0.0.1:9000/mcp"}, "invalid_target")):
        with pytest.raises(OAuthProblem) as caught:
            store.token({"grant_type": "refresh_token", "refresh_token": read["refresh_token"],
                         "client_id": client_id, **form})
        assert caught.value.error == error


def test_tokens_expire_and_never_outlive_the_grant(server):
    store, clock = server
    client_id = _register(store)
    tokens = _tokens(store, client_id, days=1)
    clock.now += ma.ACCESS_TTL_S + 1
    assert store.introspect(tokens["access_token"]) == {"active": False}
    clock.now += 86400 - ma.ACCESS_TTL_S - 120                          # 2 minutes before the grant ends
    late = store.token({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                        "client_id": client_id})
    assert late["expires_in"] <= 120
    clock.now += 121
    assert store.introspect(late["access_token"]) == {"active": False}
    with pytest.raises(OAuthProblem):
        store.token({"grant_type": "refresh_token", "refresh_token": late["refresh_token"], "client_id": client_id})
    assert store.listed() == []


# --------------------------------------------------------------------------- revocation and the owner's list

def test_revocation_rfc7009(server):
    store, _ = server
    client_id, other = _register(store), _register(store)
    tokens = _tokens(store, client_id)
    store.revoke(tokens["access_token"], other)                         # another client's token: left alone
    assert store.introspect(tokens["access_token"])["active"]
    store.revoke(tokens["access_token"], client_id)
    assert store.introspect(tokens["access_token"]) == {"active": False} and len(store.grants) == 1
    again = store.token({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                         "client_id": client_id})
    store.revoke(again["refresh_token"], client_id)                     # a refresh token: the whole grant
    assert store.grants == {} and store.introspect(again["access_token"]) == {"active": False}
    store.revoke("gat_unknown", client_id)                              # unknown: nothing, no error


def test_the_owner_lists_and_revokes_grants(server):
    store, _ = server
    client_id = _register(store)
    tokens = _tokens(store, client_id, "mcp:read", 7)
    store.introspect(tokens["access_token"])
    [grant] = store.listed()
    assert grant["client_name"] == "Editor" and grant["scope"] == "mcp:read" and grant["last_used"]
    assert grant["expires"] - grant["created"] == 7 * 86400 and "refresh" not in grant
    assert store.revoke_grant(grant["id"]) and not store.revoke_grant(grant["id"])
    assert store.introspect(tokens["access_token"]) == {"active": False} and store.listed() == []


# --------------------------------------------------------------------------- the file

def test_the_store_keeps_only_digests_mode_600_and_survives_a_restart(server):
    store, clock = server
    client_id = _register(store)
    tokens = _tokens(store, client_id)
    text = store.path.read_text(encoding="utf-8")
    assert tokens["access_token"] not in text and tokens["refresh_token"] not in text
    if os.name == "posix":
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    again = McpAuthorization(store.path, clock)                         # the engine restarted
    assert again.introspect(tokens["access_token"])["active"]
    assert again.token({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                        "client_id": client_id})["access_token"]


def test_an_unreadable_file_is_kept_aside(tmp_path):
    path = tmp_path / ma.FILE_NAME
    path.write_text("{not json", encoding="utf-8")
    store = McpAuthorization(path)
    assert store.listed() == []
    _register(store)
    assert (tmp_path / (ma.FILE_NAME + ".unreadable")).read_text(encoding="utf-8") == "{not json"
    assert json.loads(path.read_text(encoding="utf-8"))["clients"]


def test_one_store_per_data_folder(tmp_path):
    assert ma.authorization_for(tmp_path) is ma.authorization_for(tmp_path / ".")
