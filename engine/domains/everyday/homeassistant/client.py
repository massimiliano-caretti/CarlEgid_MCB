"""
Async client of Home Assistant's REST API (/api/...) and WebSocket API (/api/websocket).

One short session per tool call: `async with HAClient(...) as ha:` opens an httpx client (Bearer token, the
connection's TLS check, no environment proxy for a local server); `async with ha.ws() as ws:` opens one WebSocket,
authenticates ({"type": "auth", "access_token": ...} -> auth_ok) and runs numbered commands
(`await ws.call("config/area_registry/list")` -> the "result" of the answer, HAError on success: false).

Errors are HAError with a sentence the model can repeat to the user (not reachable, token refused, not found, the
server's own message); the token never appears in them nor in a log.
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote as _quote

import httpx

from engine.core.platform.http_client import make_client

MAX_ERROR_CHARS = 600


def quote(text: str) -> str:
    """A path segment: every "/" encoded too, so an id can never walk to another endpoint ("../../")."""
    return _quote(str(text), safe="")


class HAError(RuntimeError):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class HAClient:
    def __init__(self, url: str, token: str, verify_tls: bool = True, timeout: float = 15.0, local: bool = True,
                 ca_bundle: str = ""):
        self.url = url.rstrip("/")
        self._token = token
        self._verify = verify_tls
        self._ca_bundle = str(ca_bundle or "").strip()
        self._timeout = float(timeout or 15.0)
        self._local = local
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "HAClient":
        verify = self.tls_context() if self._verify and self._ca_bundle else self._verify
        self._http = make_client("local" if self._local else "online", base_url=self.url, timeout=self._timeout,
                                 verify=verify, trust_env=not self._local, follow_redirects=False,
                                 headers={"Authorization": f"Bearer {self._token}",
                                                "Content-Type": "application/json"})
        return self

    async def __aexit__(self, *exc) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    # ------------------------------------------------------------------ #
    # REST
    # ------------------------------------------------------------------ #

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if self._http is None:
            raise RuntimeError("HAClient used outside 'async with'")
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise HAError(f"Home Assistant did not answer in {self._timeout:g} s ({self.url})") from exc
        except httpx.HTTPError as exc:
            raise HAError(f"Home Assistant is not reachable at {self.url}: {type(exc).__name__}") from exc
        if response.status_code == 401:
            raise HAError("Home Assistant refused the access token (401): the owner must set a valid long-lived "
                          "token in Settings > Integrations > Home Assistant", 401, "unauthorized")
        if response.status_code == 404:
            raise HAError(f"not found on Home Assistant: {path}", 404, "not_found")
        if response.status_code >= 400:
            raise HAError(f"Home Assistant answered {response.status_code}: {_message(response)}",
                          response.status_code, "http_error")
        return response

    async def get(self, path: str, params: dict | None = None) -> Any:
        return _json(await self._request("GET", path, params=params))

    async def get_text(self, path: str, params: dict | None = None) -> str:
        return (await self._request("GET", path, params=params)).text

    async def get_bytes(self, path: str) -> tuple[bytes, str]:
        response = await self._request("GET", path)
        return response.content, response.headers.get("content-type", "")

    async def post(self, path: str, body: Any = None, params: dict | None = None) -> Any:
        response = await self._request("POST", path, content=json.dumps(body if body is not None else {}),
                                       params=params)
        return _json(response)

    async def delete(self, path: str) -> Any:
        return _json(await self._request("DELETE", path))

    # Helpers of the documented endpoints
    async def status(self) -> dict:
        return await self.get("/api/")

    async def config(self) -> dict:
        return await self.get("/api/config")

    async def states(self) -> list[dict]:
        return await self.get("/api/states")

    async def state(self, entity_id: str) -> dict:
        return await self.get(f"/api/states/{quote(entity_id)}")

    async def services(self) -> list[dict]:
        return await self.get("/api/services")

    async def call_service(self, domain: str, service: str, data: dict, return_response: bool = False) -> Any:
        params = {"return_response": ""} if return_response else None
        return await self.post(f"/api/services/{quote(domain)}/{quote(service)}", data, params)

    async def history(self, start_iso: str, end_iso: str, entity_ids: list[str],
                      attributes: bool = False) -> list[list[dict]]:
        params = {"filter_entity_id": ",".join(entity_ids), "end_time": end_iso, "significant_changes_only": "0"}
        if not attributes:                       # attributes only when needed (a climate's hvac_action)
            params.update({"minimal_response": "", "no_attributes": ""})
        return await self.get(f"/api/history/period/{quote(start_iso)}", params)

    async def logbook(self, start_iso: str, end_iso: str, entity_id: str = "") -> list[dict]:
        params = {"end_time": end_iso}
        if entity_id:
            params["entity"] = entity_id
        return await self.get(f"/api/logbook/{quote(start_iso)}", params)

    async def template(self, text: str) -> str:
        response = await self._request("POST", "/api/template", content=json.dumps({"template": text}))
        return response.text

    async def check_config(self) -> dict:
        return await self.post("/api/config/core/check_config")

    async def error_log(self) -> str:
        return await self.get_text("/api/error_log")

    async def config_item(self, kind: str, item_id: str) -> dict | None:
        """The stored configuration of an automation / script / scene (the editor's API); None when absent."""
        try:
            return await self.get(f"/api/config/{kind}/config/{quote(item_id)}")
        except HAError as exc:
            if exc.status == 404:
                return None
            raise

    async def save_config_item(self, kind: str, item_id: str, config: dict) -> Any:
        return await self.post(f"/api/config/{kind}/config/{quote(item_id)}", config)

    async def delete_config_item(self, kind: str, item_id: str) -> Any:
        return await self.delete(f"/api/config/{kind}/config/{quote(item_id)}")

    async def camera_image(self, entity_id: str) -> tuple[bytes, str]:
        return await self.get_bytes(f"/api/camera_proxy/{quote(entity_id)}")

    # ------------------------------------------------------------------ #
    # WebSocket
    # ------------------------------------------------------------------ #

    def ws_url(self) -> str:
        if self.url.startswith("https://"):
            return "wss://" + self.url[len("https://"):] + "/api/websocket"
        return "ws://" + self.url[len("http://"):] + "/api/websocket"

    def tls_context(self) -> ssl.SSLContext:
        """The certificate check: the system's authorities, or only the one of homeassistant.ca_bundle (a
        self-signed or private-CA Home Assistant checked, instead of verify_tls off). HAError when the file is not a
        readable PEM certificate."""
        if not self._ca_bundle:
            return ssl.create_default_context()
        path = os.path.expanduser(self._ca_bundle)
        try:
            return ssl.create_default_context(cafile=path)
        except (OSError, ssl.SSLError) as exc:
            raise HAError(f"homeassistant.ca_bundle {path} is not a readable PEM certificate: {exc}") from exc

    @asynccontextmanager
    async def ws(self):
        from websockets.asyncio.client import connect
        from websockets.exceptions import WebSocketException

        context = None
        if self.url.startswith("https://"):
            context = self.tls_context() if self._verify else ssl.create_default_context()
            if not self._verify:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
        try:
            socket = await asyncio.wait_for(connect(self.ws_url(), ssl=context, open_timeout=self._timeout,
                                                    max_size=64 * 1024 * 1024, proxy=None), self._timeout + 1)
        except (OSError, asyncio.TimeoutError, WebSocketException) as exc:
            raise HAError(f"Home Assistant's WebSocket API is not reachable at {self.url}: {type(exc).__name__}") from exc
        try:
            session = WSSession(socket, self._timeout)
            await session.authenticate(self._token)
            yield session
        finally:
            await socket.close()

    async def ws_call(self, command: str, **params) -> Any:
        async with self.ws() as session:
            return await session.call(command, **params)


class WSSession:
    def __init__(self, socket, timeout: float):
        self._socket = socket
        self._timeout = timeout
        self._next = 1

    async def _receive(self) -> dict:
        from websockets.exceptions import WebSocketException

        try:
            raw = await asyncio.wait_for(self._socket.recv(), self._timeout)
        except asyncio.TimeoutError as exc:
            raise HAError(f"Home Assistant's WebSocket API did not answer in {self._timeout:g} s") from exc
        except WebSocketException as exc:
            raise HAError(f"Home Assistant closed the WebSocket: {type(exc).__name__}") from exc
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise HAError("Home Assistant sent a WebSocket message that is not JSON") from exc

    async def authenticate(self, token: str) -> None:
        first = await self._receive()
        if first.get("type") == "auth_ok":
            return
        await self._socket.send(json.dumps({"type": "auth", "access_token": token}))
        answer = await self._receive()
        if answer.get("type") != "auth_ok":
            raise HAError("Home Assistant refused the access token on the WebSocket API: the owner must set a valid "
                          "long-lived token in Settings > Integrations > Home Assistant", 401, "auth_invalid")

    async def call(self, command: str, **params) -> Any:
        from websockets.exceptions import WebSocketException

        number = self._next
        self._next += 1
        try:
            await self._socket.send(json.dumps({"id": number, "type": command, **params}))
        except WebSocketException as exc:
            raise HAError(f"Home Assistant closed the WebSocket: {type(exc).__name__}") from exc
        while True:
            message = await self._receive()
            if not isinstance(message, dict):
                continue
            if message.get("id") != number or message.get("type") != "result":
                continue                                  # events of an earlier subscription, pongs...
            if message.get("success"):
                return message.get("result")
            error = message.get("error") or {}
            raise HAError(f"Home Assistant refused {command}: {str(error.get('message') or error)[:MAX_ERROR_CHARS]}",
                          0, str(error.get("code") or "error"))


def _json(response: httpx.Response) -> Any:
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return response.text


def _message(response: httpx.Response) -> str:
    try:
        data = response.json()
        text = data.get("message") if isinstance(data, dict) else str(data)
    except ValueError:
        text = response.text
    return str(text or response.reason_phrase)[:MAX_ERROR_CHARS]
