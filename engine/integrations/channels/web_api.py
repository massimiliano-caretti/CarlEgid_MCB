"""
The HTTPS client the workspace channels share (Slack, Teams, Linear): one make_client("online") client with the
service's credentials, retries only through retry_safe (a 429 once more after its Retry-After), the secret never in
an error or a log, and failures as ChannelApiError (401 = credentials refused: fatal, polling stops).
"""

from __future__ import annotations

from typing import Any

import httpx

from engine.core.platform.http_client import make_client, retry_safe
from engine.integrations.channels.common import ChannelApiError


class ServiceApi:
    def __init__(self, secret: str, base: str, headers: dict[str, str], transport: httpx.AsyncBaseTransport | None = None,
                 timeout_s: float = 30):
        self._secret = secret
        self._base = base.rstrip("/")
        self._client = make_client("online", timeout=timeout_s, transport=transport, headers=headers)

    def hide(self, text: str) -> str:
        return text.replace(self._secret, "<secret>") if self._secret else text

    def detail(self, response: httpx.Response) -> str:
        """The service's own error text of a failed response."""
        try:
            body = response.json()
        except ValueError:
            return f"HTTP {response.status_code}"
        if isinstance(body, dict):
            error = body.get("error") or body.get("message") or body.get("errors")
            if isinstance(error, dict):
                error = error.get("message") or error.get("code")
            if isinstance(error, list) and error:
                error = error[0].get("message") if isinstance(error[0], dict) else error[0]
            if error:
                return str(error)
        return f"HTTP {response.status_code}"

    async def request(self, method: str, url: str, *, attempts: int = 2, **kwargs: Any) -> httpx.Response:
        target = url if url.startswith("https://") else f"{self._base}{url}"

        async def send() -> httpx.Response:
            return await self._client.request(method, target, **kwargs)

        try:
            response = await retry_safe(send, method=method, attempts=attempts, cap_s=10.0)
        except httpx.HTTPError as exc:
            raise ChannelApiError(self.hide(f"{type(exc).__name__}: {exc}")) from None
        if response.status_code >= 400:
            raise ChannelApiError(self.hide(self.detail(response)), response.status_code,
                                  fatal=response.status_code == 401)
        return response

    async def json(self, method: str, url: str, **kwargs: Any) -> Any:
        response = await self.request(method, url, **kwargs)
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    async def download(self, url: str, hosts: tuple[str, ...], limit: int, authorized: bool = True) -> bytes:
        """A file of the service, only from its own hosts, never larger than `limit`."""
        host = httpx.URL(url or "").host if (url or "").startswith("https://") else ""
        if host not in hosts:
            raise ChannelApiError("attachment not on the service's own host")
        headers = None if authorized else {"Authorization": ""}
        response = await self.request("GET", url, headers=headers)
        if len(response.content) > limit:
            raise ChannelApiError("file too large")
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()
