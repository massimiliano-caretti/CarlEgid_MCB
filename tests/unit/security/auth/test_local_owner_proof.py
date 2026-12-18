"""
SEC-16b: the local owner proof (engine/security/auth/local_proof.py, server.local_owner_proof).

The authorization matrix: server.local_owner_proof off / auto / on on the personal, LAN and proxy profiles; requests
from this computer directly, through a trusted proxy from this computer and from the network, and from the network
directly; with no proof, the key, a local session (header or address), a wrong key, the key in an address (never
accepted), an expired session; with no account, a user and an administrator. Each case is checked on an owner route,
a per-user route, /api/config, an artifact's runtime call and a WebSocket. The rule: "this computer" is the owner only
when the proof is not asked or is given; otherwise the request is treated like one from the network.

Then: the default personal setup is unchanged, a tunnel that adds no header gets 401, the one-time code of the
launcher, the key file, the rotation and the browser extension's own pairing.
"""

from __future__ import annotations

import shutil
import stat
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from engine.security.auth import local_proof
from engine.security.auth.local_proof import HEADER, SESSION_MAX_AGE_S, LocalProof, is_required
from tests.conftest import database_template, write_isolated_config

LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)
BASE = "http://127.0.0.1:8780"            # a Host of this computer (the WebSockets have no test-client exception)
WAKE = "ws://127.0.0.1:8780/api/speech/wake"
PAGE = {"title": "Demo", "kind": "page", "files": [{"path": "index.html", "content": "<h1>Hi</h1>"}]}

PROFILES = {"personal": {"lan_access": False, "trusted_proxy": []},
            "lan": {"lan_access": True, "trusted_proxy": []},
            "proxy": {"lan_access": False, "trusted_proxy": ["127.0.0.1"]}}
MODES = ("off", "auto", "on")
# how the request reaches the engine: (TCP peer, X-Forwarded-For written by the trusted proxy on this computer)
PATHS = {"direct": (LOCAL, None), "proxied-local": (LOCAL, "127.0.0.1"),
         "proxied-lan": (LOCAL, "192.168.1.50"), "lan": (LAN, None)}
PROOFS = ("none", "key", "session-header", "session-address", "key-in-address", "wrong-key", "expired-session")
ACCOUNTS = (None, "user", "admin")


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    """One engine for the whole matrix (its proof switched per case), 127.0.0.1 as its trusted proxy."""
    from engine.core.settings import get_settings
    from engine.main import create_app

    folder = tmp_path_factory.mktemp("local_owner_proof")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CARLEGID_CONFIG", str(write_isolated_config(folder)))
        get_settings.cache_clear()
        settings = get_settings()
        template = database_template()
        if template is not None and not settings.paths.database_file.exists():
            shutil.copyfile(template, settings.paths.database_file)
        settings.server.trusted_proxy = ["127.0.0.1"]
        app = create_app()
        with TestClient(app, client=LOCAL, base_url=BASE) as owner:
            proof: LocalProof = app.state.local_proof
            assert proof.required is False and not proof.has_key       # "off" in the tests' settings: no key read
            proof._use(local_proof.ensure_key(settings.paths.data_dir))   # the key the engine's start makes
            lan = TestClient(app, client=LAN, base_url=BASE)
            admin = owner.post("/api/auth/register", json={"username": "padrona", "password": "segreta123-test-passphrase"}).json()
            user = lan.post("/api/auth/register", json={"username": "utente", "password": "segreta123-test-passphrase"}).json()
            assert admin["user"]["role"] == "admin" and user["user"]["role"] == "user"
            artifact = owner.post("/api/artifacts", json=PAGE).json()          # the guest owner's
            yield SimpleNamespace(app=app, proof=proof, settings=settings, artifact=artifact,
                                  tokens={"admin": admin["token"], "user": user["token"], None: None},
                                  key=local_proof.read_key(settings.paths.data_dir))
    get_settings.cache_clear()


def _proof_value(engine, proof: str) -> tuple[dict, dict]:
    """(headers, query parameters) that carry the proof."""
    session = engine.proof.new_session()
    return {
        "none": ({}, {}),
        "key": ({HEADER: engine.key}, {}),
        "session-header": ({HEADER: session}, {}),
        "session-address": ({}, {"local_proof": session}),
        "key-in-address": ({}, {"local_proof": engine.key}),
        "wrong-key": ({HEADER: "x" * 43}, {}),
        "expired-session": ({HEADER: engine.proof.new_session(now=time.time() - SESSION_MAX_AGE_S - 5)}, {}),
    }[proof]


def _expected(required: bool, path: str, proof: str, account: str | None) -> SimpleNamespace:
    peer_here = path in ("direct", "proxied-local")
    proven = proof in ("key", "session-header", "session-address")
    local = peer_here and (not required or proven)
    owner = account == "admin" or (account is None and local)
    return SimpleNamespace(local=local, owner=owner, missing=peer_here and required and not proven,
                           reaches=local or account is not None)


@pytest.mark.parametrize("account", ACCOUNTS, ids=lambda a: a or "no-account")
@pytest.mark.parametrize("proof", PROOFS)
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("profile", PROFILES)
def test_authorization_matrix(engine, profile, mode, path, proof, account):
    required = is_required(SimpleNamespace(local_owner_proof=mode, **PROFILES[profile]))
    assert required == (mode == "on" or (mode == "auto" and profile != "personal"))
    engine.proof.required = required
    try:
        peer, forwarded = PATHS[path]
        client = TestClient(engine.app, client=peer, base_url=BASE)
        headers, params = _proof_value(engine, proof)
        if forwarded:
            headers = {**headers, "X-Forwarded-For": forwarded}
        token = engine.tokens[account]
        signed = {**headers, **({"Authorization": f"Bearer {token}"} if token else {})}
        want = _expected(required, path, proof, account)

        owner_route = client.get("/api/auth/users", headers=signed, params=params)
        assert owner_route.status_code == (200 if want.owner else 403 if want.reaches else 401), owner_route.text
        per_user = client.get("/api/conversations", headers=signed, params=params)
        assert per_user.status_code == (200 if want.reaches else 401), per_user.text

        access = client.get("/api/config", headers=signed, params=params).json()["access"]
        assert (access["owner"], access["local"]) == (want.owner, want.local)
        assert access.get("local_proof_missing", False) is want.missing

        runtime = client.get(f"/api/artifacts/{engine.artifact['id']}/runtime/capabilities", headers=signed,
                             params=params)
        assert runtime.status_code == (200 if want.local and account is None else 404 if want.reaches else 401)

        # A WebSocket follows the same rule (the browser's own: account token and local session in the address)
        query = "&".join(f"{name}={value}" for name, value in {**params, **({"token": token} if token else {})}.items())
        if want.reaches:
            with client.websocket_connect(f"{WAKE}?{query}", headers=headers) as socket:
                assert socket.receive_json()["event"] in ("ready", "error")
        else:
            with pytest.raises(WebSocketDisconnect) as refused:
                with client.websocket_connect(f"{WAKE}?{query}", headers=headers) as socket:
                    socket.receive_json()
            assert refused.value.code == 4401
    finally:
        engine.proof.required = False


def test_a_tunnel_that_adds_no_header_is_not_the_owner(engine):
    """ssh -R / socat / a port forward: a remote request arrives from 127.0.0.1 with no proof and no proxy header."""
    engine.proof.required = True
    try:
        tunnel = TestClient(engine.app, client=LOCAL, base_url=BASE)
        for path in ("/api/auth/users", "/api/settings", "/api/backups", "/api/conversations",
                     f"/api/artifacts/{engine.artifact['id']}/runtime/capabilities"):
            assert tunnel.get(path).status_code == 401, path
        assert tunnel.post("/api/models/refresh").status_code == 401
        assert "launcher" in tunnel.get("/api/auth/users").json()["detail"]
        page = tunnel.get(f"/a/{engine.artifact['id']}/", follow_redirects=False)
        assert page.status_code == 404                     # no owner's key handed out by the address alone
        with pytest.raises(WebSocketDisconnect) as refused:
            with tunnel.websocket_connect(WAKE) as socket:
                socket.receive_json()
        assert refused.value.code == 4401
        assert tunnel.post("/api/auth/register", json={"username": "intruso", "password": "segreta123-test-passphrase"}).json()[
            "user"]["role"] == "user"                       # never the first administrator from a tunnel
        # the same address with the key is the owner again (also in the API key slot of a program that has only that)
        assert tunnel.get("/api/auth/users", headers={HEADER: engine.key}).status_code == 200
        bearer = {"Authorization": f"Bearer {engine.key}"}
        assert tunnel.get("/api/auth/users", headers=bearer).status_code == 200
        assert tunnel.get("/v1/files").status_code == 401 and tunnel.get("/v1/files", headers=bearer).status_code != 401
        lan = TestClient(engine.app, client=LAN, base_url=BASE)
        assert lan.get("/api/auth/users", headers=bearer).status_code == 401        # never from another computer
        assert lan.get("/api/auth/users", headers={HEADER: engine.key}).status_code == 401
        assert tunnel.get(f"/a/{engine.artifact['id']}/", headers={HEADER: engine.key},
                          follow_redirects=False).status_code == 307
    finally:
        engine.proof.required = False


def _v1_refusal(client: TestClient, path: str = "/v1/files", **headers) -> tuple[int, str]:
    answer = client.get(path, headers=headers)
    body = answer.json()
    return answer.status_code, (body.get("error") or {}).get("message") or body.get("detail") or ""


NETWORK_TEXT = "To use the API from the network set integrations.openai_api.api_key"


def test_the_v1_refusal_says_the_local_proof_is_missing_only_when_it_is(engine):
    """/v1 from this computer without the proof: the 401 names the missing proof, not a network API key; the other
    refusals keep their text (from the network, the proof not asked, a wrong account API key)."""
    tunnel = TestClient(engine.app, client=LOCAL, base_url=BASE)
    lan = TestClient(engine.app, client=LAN, base_url=BASE)
    engine.proof.required = True
    try:
        for path in ("/v1/files", "/v1/models"):        # refused before any model server is asked
            status, text = _v1_refusal(tunnel, path)
            assert status == 401 and "this computer" in text and "local owner proof" in text, text
            assert "X-CarlEgid-Local-Proof" in text and "local_owner.key" in text and NETWORK_TEXT not in text
        assert _v1_refusal(tunnel, **{HEADER: "x" * 43})[1] == _v1_refusal(tunnel)[1]        # a wrong key: still missing
        assert _v1_refusal(tunnel, **{HEADER: engine.key})[0] == 200
        assert _v1_refusal(lan) == (401, NETWORK_TEXT)                                       # from the network: as before
        assert _v1_refusal(lan, **{HEADER: engine.key}) == (401, NETWORK_TEXT)
        assert _v1_refusal(tunnel, Authorization="Bearer gk_" + "x" * 40) == (401, "Invalid API key")    # unchanged
    finally:
        engine.proof.required = False
    assert _v1_refusal(tunnel)[0] == 200                                                     # the proof not asked
    assert _v1_refusal(lan) == (401, NETWORK_TEXT)


def test_the_launchers_one_time_code_becomes_a_local_session(engine):
    engine.proof.required = True
    try:
        here, lan = TestClient(engine.app, client=LOCAL, base_url=BASE), TestClient(engine.app, client=LAN, base_url=BASE)
        assert here.post("/api/auth/local/code").status_code == 401                  # no proof: like the network
        session = engine.proof.new_session()
        assert here.post("/api/auth/local/code", headers={HEADER: session}).status_code == 403   # the key only
        admin = {"Authorization": f"Bearer {engine.tokens['admin']}"}
        assert lan.post("/api/auth/local/code", headers=admin).status_code == 403
        issued = here.post("/api/auth/local/code", headers={HEADER: engine.key}).json()
        assert issued["required"] is True and issued["expires_in"] == 60
        assert lan.post("/api/auth/local/session", json={"code": issued["code"]}).status_code == 403
        traded = here.post("/api/auth/local/session", json={"code": issued["code"]})
        assert traded.status_code == 200 and traded.json()["expires_in"] == SESSION_MAX_AGE_S
        token = traded.json()["token"]
        assert here.post("/api/auth/local/session", json={"code": issued["code"]}).status_code == 401  # used once
        assert here.get("/api/auth/users", headers={HEADER: token}).status_code == 200
        assert here.get("/api/auth/users", params={"local_proof": token}).status_code == 200
        assert here.post("/api/models/refresh", params={"local_proof": token}).status_code == 401   # GET only
        late = here.post("/api/auth/local/code", headers={HEADER: engine.key}).json()["code"]
        engine.proof._codes = {digest: 0.0 for digest in engine.proof._codes}                   # 60 s later
        assert here.post("/api/auth/local/session", json={"code": late}).status_code == 401
    finally:
        engine.proof.required = False
    assert TestClient(engine.app, client=LOCAL, base_url=BASE).post("/api/auth/local/code").json() == {"required": False}


def test_a_new_key_ends_every_session_and_the_old_key(engine):
    engine.proof.required = True
    old_key, session = engine.key, engine.proof.new_session()
    try:
        here = TestClient(engine.app, client=LOCAL, base_url=BASE)
        assert here.post("/api/auth/local/rotate", headers={HEADER: old_key}).json() == {"rotated": True}
        new_key = local_proof.read_key(engine.settings.paths.data_dir)
        assert new_key and new_key != old_key
        assert here.get("/api/auth/users", headers={HEADER: old_key}).status_code == 401
        assert here.get("/api/auth/users", headers={HEADER: session}).status_code == 401
        assert here.get("/api/auth/users", headers={HEADER: new_key}).status_code == 200
    finally:
        engine.key = local_proof.read_key(engine.settings.paths.data_dir)
        engine.proof.required = False


def test_a_guest_pairing_of_the_browser_extension_is_its_own_proof(engine):
    """The extension cannot read the key; a pairing made with nobody signed in is a secret of the owner's browser."""
    here = TestClient(engine.app, client=LOCAL, base_url=BASE)
    token = engine.app.state.services.browser_tokens.create(None, "en")
    engine.proof.required = True
    try:
        ping = here.get("/api/browser/ping", headers={"Authorization": f"Bearer {token}"})
        assert ping.status_code == 200, ping.text
        lan = TestClient(engine.app, client=LAN, base_url=BASE).get("/api/browser/ping", headers={"Authorization": f"Bearer {token}"})
        assert lan.status_code == 401                                   # still this computer only
    finally:
        engine.proof.required = False


# --------------------------------------------------------------------------- #
# The default personal setup is unchanged
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("mode", ["off", "auto"])
def test_the_personal_setup_is_as_before(isolated_settings, mode):
    from engine.main import create_app

    isolated_settings.server.local_owner_proof = mode
    assert isolated_settings.server.lan_access is False and not isolated_settings.server.trusted_proxy
    app = create_app()
    with TestClient(app, client=LOCAL) as here:
        assert app.state.local_proof.required is False and not app.state.local_proof.has_key    # nothing read
        assert not local_proof.key_path(isolated_settings.paths.data_dir).exists()
        assert here.get("/api/auth/users").status_code == 200           # no proof, no sign-in: the owner
        assert here.get("/api/config").json()["access"] == {
            "owner": True, "local": True, "login_required": False, "registration": True, "ai_disclosure": False,
            "invite_required": False, "oidc": {"enabled": False, "label": "SSO"}}
        lan = TestClient(app, client=LAN)
        assert lan.get("/api/auth/users").status_code == 401
        assert lan.get("/api/auth/users").json()["detail"] == "Sign-in required: sign in with your account"


def test_auto_is_on_with_the_lan_profile_and_makes_the_key(isolated_settings):
    from engine.main import create_app

    isolated_settings.server.local_owner_proof = "auto"
    isolated_settings.server.lan_access = True
    app = create_app()
    assert app.state.local_proof.required is True and app.state.local_proof.has_key
    path = local_proof.key_path(isolated_settings.paths.data_dir)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with TestClient(app, client=LOCAL, base_url=BASE) as here:
        assert here.get("/api/health").status_code == 200              # public as from the network
        assert here.get("/api/conversations").status_code == 401
        assert here.get("/api/conversations", headers={HEADER: local_proof.read_key(path.parents[1])}).status_code == 200


# --------------------------------------------------------------------------- #
# The setting and the key file
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize(("value", "lan", "proxies", "expected"), [
    ("auto", False, [], False), ("auto", True, [], True), ("auto", False, ["127.0.0.1"], True),
    ("on", False, [], True), (True, False, [], True), ("off", True, ["10.0.0.0/8"], False), (False, True, [], False),
    ("OFF", True, [], False), ("strange", True, [], True), ("", False, [], False)])
def test_the_mode(value, lan, proxies, expected):
    assert is_required(SimpleNamespace(local_owner_proof=value, lan_access=lan, trusted_proxy=proxies)) is expected


def test_the_key_file_is_private_and_replaced_when_others_can_read_it(tmp_path):
    key = local_proof.ensure_key(tmp_path)
    path = local_proof.key_path(tmp_path)
    assert local_proof.valid_key(key) and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert local_proof.ensure_key(tmp_path) == key                     # kept at the next start
    path.chmod(0o644)
    assert local_proof.ensure_key(tmp_path) != key                     # readable by others: a new one
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    path.write_text("not a key")
    path.chmod(0o600)
    assert local_proof.read_key(tmp_path) is None and local_proof.valid_key(local_proof.ensure_key(tmp_path))


def test_sessions_are_signed_and_bounded():
    proof = LocalProof("k" * 43, required=True)
    session = proof.new_session()
    assert proof.proves(session) and proof.proves("k" * 43)
    assert not LocalProof("j" * 43, required=True).proves(session)    # another key: another secret
    assert not proof.proves(session[:-2] + "AA") and not proof.proves(None) and not proof.proves("")
    assert not proof.proves(proof.new_session(now=time.time() + 3600))   # issued in the future
    assert not proof.proves("k" * 43 + "x" * 300)                        # bounded before hashing
    assert not LocalProof(None, required=True).proves("k" * 43)         # no key: nothing proves it
