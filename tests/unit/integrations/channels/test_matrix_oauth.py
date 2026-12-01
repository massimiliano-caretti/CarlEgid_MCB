"""
CN-8 (owner decision 2026-12-01): the Matrix channel signs in through the homeserver's OAuth 2.0 API (MAS, device
authorization grant) and renews its expiring access token with the refresh token, stored like every other secret.

Everything runs against a fake homeserver + authorization server (httpx.MockTransport): no live account.
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

HOMESERVER = "https://matrix.example.org"
AUTH = "https://auth.example.org"
BOT = "@carlegid:example.org"
CLIENT_URI = "https://carlegid.example.org/about"


class Clock:
    def __init__(self, now: float = 1_000_000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeMas:
    """The homeserver (whoami, sync) and its authorization server (metadata, registration, device grant, tokens)."""

    def __init__(self, stable: bool = True, lifetime: int = 300, device: bool = True, auth: str = AUTH):
        self.stable, self.lifetime, self.device, self.auth = stable, lifetime, device, auth
        self.busy = 0                               # device polls answered 503 before the normal answers
        self.valid = {"mat_1"}                      # the access tokens the homeserver accepts now
        self.refresh_valid = {"mar_1"}
        self.pending = 1                            # device polls answered authorization_pending before the tokens
        self.issued = 1
        self.registrations: list[dict] = []
        self.device_requests: list[dict] = []
        self.token_requests: list[dict] = []
        self.revoked: list[dict] = []
        self.syncs = 0
        self.deny = ""

    def _issue(self) -> dict:
        self.issued += 1
        access, refresh = f"mat_{self.issued}", f"mar_{self.issued}"
        self.valid = {access}
        self.refresh_valid = {refresh}
        return {"access_token": access, "refresh_token": refresh, "token_type": "Bearer", "expires_in": self.lifetime}

    def handler(self, request: httpx.Request) -> httpx.Response:
        url, path = str(request.url), request.url.path
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()} if request.method == "POST" else {}
        if path == "/_matrix/client/v1/auth_metadata":
            if not self.stable:
                return httpx.Response(404, json={"errcode": "M_UNRECOGNIZED"})
            return httpx.Response(200, json=self.metadata())
        if path == "/_matrix/client/unstable/org.matrix.msc2965/auth_metadata":
            return httpx.Response(200, json=self.metadata()) if not self.stable else httpx.Response(404)
        if url == f"{AUTH}/register":
            self.registrations.append(json.loads(request.content))
            return httpx.Response(201, json={"client_id": "CLIENT1"})
        if url == f"{AUTH}/device":
            self.device_requests.append(form)
            return httpx.Response(200, json={"device_code": "DEVCODE", "user_code": "ABCD-EFGH",
                                             "verification_uri": f"{AUTH}/link",
                                             "verification_uri_complete": f"{AUTH}/link?code=ABCD-EFGH",
                                             "expires_in": 600, "interval": 5})
        if url == f"{AUTH}/token":
            self.token_requests.append(form)
            if form.get("grant_type") == "urn:ietf:params:oauth:grant-type:device_code":
                if self.busy:
                    self.busy -= 1
                    return httpx.Response(503, text="busy")
                if self.deny:
                    return httpx.Response(400, json={"error": self.deny})
                if self.pending:
                    self.pending -= 1
                    return httpx.Response(400, json={"error": "authorization_pending"})
                return httpx.Response(200, json=self._issue())
            if form.get("grant_type") == "refresh_token":
                if form.get("refresh_token") not in self.refresh_valid or form.get("client_id") != "CLIENT1":
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": "refused"})
                return httpx.Response(200, json=self._issue())
            return httpx.Response(400, json={"error": "unsupported_grant_type"})
        if url == f"{AUTH}/revoke":
            self.revoked.append(form)
            return httpx.Response(200)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        if token not in self.valid:
            return httpx.Response(401, json={"errcode": "M_UNKNOWN_TOKEN", "error": "Access token has expired",
                                             "soft_logout": True})
        if path.endswith("/account/whoami"):
            return httpx.Response(200, json={"user_id": BOT})
        if path.endswith("/sync"):
            self.syncs += 1
            return httpx.Response(200, json={"next_batch": f"s{self.syncs}"})
        return httpx.Response(404, json={"errcode": "M_NOT_FOUND"})

    def metadata(self) -> dict:
        data = {"issuer": f"{AUTH}/", "authorization_endpoint": f"{AUTH}/authorize",
                "token_endpoint": f"{self.auth}/token",
                "registration_endpoint": f"{AUTH}/register", "revocation_endpoint": f"{AUTH}/revoke",
                "grant_types_supported": ["authorization_code", "refresh_token"]}
        if self.device:
            data["device_authorization_endpoint"] = f"{AUTH}/device"
            data["grant_types_supported"].append("urn:ietf:params:oauth:grant-type:device_code")
        return data


def _channel(services, fake: FakeMas, clock: Clock, client_uri: str = CLIENT_URI):
    from engine.integrations.channels.matrix import MatrixApi, MatrixChannel
    from engine.integrations.channels.matrix_oauth import OAuthClient

    transport = httpx.MockTransport(fake.handler)
    channel = MatrixChannel(services, None, clock=clock,
                            api_factory=lambda server, token: MatrixApi(server, token, transport=transport),
                            oauth_factory=lambda: OAuthClient(transport=transport))
    channel.config = {**channel.config, "oauth_client_uri": client_uri}
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        clock.now += seconds

    channel._sleep = sleep
    channel.waits = waits
    return channel


async def _signed_in(channel) -> dict:
    status = await channel.configure(None, {"homeserver": "matrix.example.org", "login": "oauth"})
    await channel._login_task
    return status


@pytest.fixture(autouse=True)
def _no_env_token(monkeypatch):
    monkeypatch.delenv("CARLEGID_MATRIX_TOKEN", raising=False)


def test_device_sign_in_stores_both_tokens_and_the_session(services):
    fake, clock = FakeMas(), Clock()
    channel = _channel(services, fake, clock)

    async def scenario():
        pending = await _signed_in(channel)
        return pending, channel.status()

    pending, status = asyncio.run(scenario())
    login = pending["login"]
    assert login["user_code"] == "ABCD-EFGH" and login["verification_uri_complete"] == f"{AUTH}/link?code=ABCD-EFGH"
    registration = fake.registrations[0]
    assert registration["client_uri"] == CLIENT_URI and registration["token_endpoint_auth_method"] == "none"
    assert registration["grant_types"] == ["urn:ietf:params:oauth:grant-type:device_code", "refresh_token"]
    scope = fake.device_requests[0]["scope"].split()
    assert scope[0] == "urn:matrix:client:api:*" and scope[1].startswith("urn:matrix:client:device:")
    assert len(scope[1].rsplit(":", 1)[1]) == 10
    assert channel.waits == [5.0, 5.0]                              # one authorization_pending, then the tokens
    assert status["configured"] and status["account_name"] == BOT and status["auth"] == "oauth"
    assert status["login"] is None and status["login_error"] == ""
    assert channel.tokens.stored() == "mat_2" and channel.refresh_tokens.stored() == "mar_2"
    session = channel.load_state().options["oauth"]
    assert session["client_id"] == "CLIENT1" and session["expires_at"] == pytest.approx(clock.now + 300)
    assert "mar_2" not in json.dumps(channel.load_state().options)  # the refresh token is never in the state


def test_the_refresh_token_is_sealed_at_rest_like_the_other_secrets(services, tmp_path, monkeypatch):
    from engine.core.platform import secret_seal

    monkeypatch.setenv("CARLEGID_SECRETS_KEY_FILE", str(tmp_path / "secrets.key"))
    monkeypatch.setattr(secret_seal, "enabled", lambda: True)
    fake, clock = FakeMas(), Clock()
    channel = _channel(services, fake, clock)
    asyncio.run(_signed_in(channel))
    raw = channel.refresh_tokens.path.read_text()
    assert secret_seal.is_sealed(raw) and "mar_2" not in raw
    assert channel.refresh_tokens.stored() == "mar_2"
    assert oct(channel.refresh_tokens.path.stat().st_mode & 0o777) == "0o600"


def test_an_expired_token_is_renewed_after_a_401_and_the_call_retried(services):
    fake, clock = FakeMas(lifetime=0), Clock()                     # no expires_in: renewed only after a refusal
    channel = _channel(services, fake, clock)

    async def scenario():
        await _signed_in(channel)
        await channel.open()
        fake.valid = set()                                          # the homeserver expired the access token
        first = await channel._api.sync("", 0)
        second = await channel._api.sync("s1", 0)                  # the renewed token keeps working
        await channel.close()
        return first, second

    first, second = asyncio.run(scenario())
    assert first["next_batch"] == "s1" and second["next_batch"] == "s2"
    refreshes = [r for r in fake.token_requests if r["grant_type"] == "refresh_token"]
    assert len(refreshes) == 1 and refreshes[0]["refresh_token"] == "mar_2"
    assert channel.tokens.stored() == "mat_3" and channel.refresh_tokens.stored() == "mar_3"   # rotated


def test_a_token_about_to_expire_is_renewed_before_the_call(services):
    fake, clock = FakeMas(lifetime=300), Clock()
    channel = _channel(services, fake, clock)

    async def scenario():
        await _signed_in(channel)
        await channel.open()
        await channel._api.sync("", 0)                              # fresh: no renewal
        clock.now += 250                                            # inside the 60 s margin
        await channel._api.sync("s1", 0)
        await channel.close()

    asyncio.run(scenario())
    refreshes = [r for r in fake.token_requests if r["grant_type"] == "refresh_token"]
    assert len(refreshes) == 1 and fake.syncs == 2                  # renewed first: no 401 on the way
    assert channel.load_state().options["oauth"]["expires_at"] == pytest.approx(clock.now + 300)


def test_concurrent_calls_share_one_renewal(services):
    fake, clock = FakeMas(lifetime=0), Clock()
    channel = _channel(services, fake, clock)

    async def scenario():
        await _signed_in(channel)
        await channel.open()
        fake.valid = set()
        await asyncio.gather(channel.renew("mat_2", True), channel.renew("mat_2", True), channel.renew("mat_2", True))
        await channel.close()

    asyncio.run(scenario())
    assert len([r for r in fake.token_requests if r["grant_type"] == "refresh_token"]) == 1


def test_a_refused_refresh_token_stops_the_channel_with_sign_in_again(services):
    from engine.integrations.channels.base import ChannelApiError

    fake, clock = FakeMas(lifetime=0), Clock()
    channel = _channel(services, fake, clock)

    async def scenario():
        await _signed_in(channel)
        await channel.open()
        fake.valid, fake.refresh_valid = set(), set()               # the session was ended on the server
        with pytest.raises(ChannelApiError) as caught:
            await channel._api.sync("", 0)
        await channel.close()
        return caught.value

    error = asyncio.run(scenario())
    assert error.fatal and "sign in again" in error.description and "mar_" not in error.description


def test_a_pasted_token_keeps_working_as_before_and_ends_the_oauth_session(services):
    fake, clock = FakeMas(), Clock()
    channel = _channel(services, fake, clock)

    async def scenario():
        await _signed_in(channel)
        fake.valid = {"syt_pasted"}
        await channel.configure("syt_pasted", {"homeserver": HOMESERVER})
        await channel.open()
        await channel._api.sync("", 0)
        await channel.close()

    asyncio.run(scenario())
    state = channel.load_state()
    assert "oauth" not in state.options and channel.status()["auth"] == "token"
    assert channel.refresh_tokens.stored() == "" and fake.revoked[0]["token"] == "mar_2"
    assert not [r for r in fake.token_requests if r["grant_type"] == "refresh_token"]


def test_forget_revokes_and_deletes_the_refresh_token(services):
    fake, clock = FakeMas(), Clock()
    channel = _channel(services, fake, clock)

    async def scenario():
        await _signed_in(channel)
        await channel.forget()

    asyncio.run(scenario())
    assert fake.revoked == [{"token": "mar_2", "token_type_hint": "refresh_token", "client_id": "CLIENT1"}]
    assert not channel.refresh_tokens.path.exists() and not channel.tokens.path.exists()
    assert not channel.status()["configured"]


def test_a_denied_sign_in_is_reported_and_stores_nothing(services):
    fake, clock = FakeMas(), Clock()
    fake.deny = "access_denied"
    channel = _channel(services, fake, clock)
    asyncio.run(_signed_in(channel))
    status = channel.status()
    assert "access_denied" in status["login_error"] and status["login"] is None and not status["configured"]
    assert channel.refresh_tokens.stored() == ""


def test_an_unstable_server_gets_the_msc2967_scopes(services):
    fake, clock = FakeMas(stable=False), Clock()
    channel = _channel(services, fake, clock)
    asyncio.run(_signed_in(channel))
    assert fake.device_requests[0]["scope"].startswith("urn:matrix:org.matrix.msc2967.client:api:* ")
    assert channel.status()["configured"]


def test_a_homeserver_without_the_device_sign_in_is_told(services):
    fake, clock = FakeMas(device=False), Clock()
    channel = _channel(services, fake, clock)
    with pytest.raises(ValueError, match="paste an access token"):
        asyncio.run(channel.configure(None, {"homeserver": HOMESERVER, "login": "oauth"}))
    assert not fake.registrations


@pytest.mark.parametrize("uri", ["", "http://carlegid.example.org", "https://user:pw@example.org/"])
def test_the_sign_in_needs_an_https_client_uri(services, uri):
    fake, clock = FakeMas(), Clock()
    channel = _channel(services, fake, clock, client_uri=uri)
    with pytest.raises(ValueError, match="oauth_client_uri"):
        asyncio.run(channel.configure(None, {"homeserver": HOMESERVER, "login": "oauth"}))
    assert not fake.registrations


def test_a_token_endpoint_on_plain_http_is_refused_before_any_registration(services):
    fake, clock = FakeMas(auth="http://auth.example.org"), Clock()
    channel = _channel(services, fake, clock)
    with pytest.raises(ValueError, match="not https"):
        asyncio.run(channel.configure(None, {"homeserver": HOMESERVER, "login": "oauth"}))
    assert not fake.registrations and not fake.device_requests


def test_a_busy_token_endpoint_does_not_end_the_device_sign_in(services):
    fake, clock = FakeMas(), Clock()
    fake.busy = 2
    channel = _channel(services, fake, clock)
    asyncio.run(_signed_in(channel))
    status = channel.status()
    assert status["configured"] and not status["login_error"]
    assert channel.refresh_tokens.stored() == "mar_2"
