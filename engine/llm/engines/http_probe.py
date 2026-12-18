"""
The HTTP side of the servers CarlEgid starts (lifecycle.py; tests replace it): GET /health, GET /v1/models, and
Strata's GET /health "loaded" and POST /unload. Moved out of lifecycle.py (its size); re-exported there.
"""

from __future__ import annotations


class HttpProbe:
    """GET /health and GET /v1/models of a local server (tests replace it)."""

    async def healthy(self, url: str) -> bool:
        from engine.core.platform.http_client import make_client
        from engine.llm.backends.openai_compatible.local_server import HEALTH_TIMEOUT_S, healthy

        async with make_client("local", timeout=HEALTH_TIMEOUT_S) as client:
            return await healthy(client, url)

    async def served(self, url: str, key: str = "") -> list[str]:
        """The model ids the server lists ([] when its list cannot be read)."""
        import httpx

        from engine.core.platform.http_client import make_client

        try:
            async with make_client("local", timeout=5, headers={"Authorization": f"Bearer {key}"} if key else {}) \
                    as client:
                body = (await client.get(f"{url.rstrip('/')}/models")).json()
        except (httpx.HTTPError, ValueError, OSError):
            return []
        rows = body.get("data") if isinstance(body, dict) else None
        return [str(row.get("id")) for row in rows or [] if isinstance(row, dict) and row.get("id")]

    async def loaded(self, url: str, key: str = "") -> bool | None:
        """Strata: its model is on the GPU now (GET /health "loaded"); None = not known."""
        import httpx

        from engine.core.platform.http_client import make_client
        from engine.llm.backends.openai_compatible.local_server import HEALTH_TIMEOUT_S, health_url

        try:
            async with make_client("local", timeout=HEALTH_TIMEOUT_S,
                                   headers={"Authorization": f"Bearer {key}"} if key else {}) as client:
                body = (await client.get(health_url(url))).json()
        except (httpx.HTTPError, ValueError, OSError):
            return None
        found = body.get("loaded") if isinstance(body, dict) else None
        return found if isinstance(found, bool) else None

    async def unload(self, url: str, key: str = "", wait_s: float = 0.0) -> str:
        """Strata: POST /unload?wait=<wait_s> (its model leaves the GPU, the server keeps running). Its answer
        ("unloaded", "not loaded", "busy", "unsupported") or what went wrong."""
        import httpx

        from engine.core.platform.http_client import make_client
        from engine.llm.backends.openai_compatible.local_server import health_url

        address = health_url(url).removesuffix("/health") + "/unload"
        headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
        try:
            async with make_client("local", timeout=wait_s + 30, headers=headers) as client:
                response = await client.post(address, params={"wait": f"{wait_s:g}"} if wait_s > 0 else None,
                                             json={})
        except (httpx.HTTPError, OSError) as exc:
            return f"{type(exc).__name__}: {exc}"
        try:
            body = response.json()
        except ValueError:
            body = None
        status = body.get("status") if isinstance(body, dict) else None
        return str(status) if status else f"HTTP {response.status_code}"


__all__ = ["HttpProbe"]
