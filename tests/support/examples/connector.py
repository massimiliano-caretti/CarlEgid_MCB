"""
A minimal native connector (docs/EXTENDING.md "A native connector"): a long-lived client of one service that the
engine starts and stops. Its "service" is any HTTP endpoint answering GET <url>/status with JSON; the test serves one
on a loopback port.

The contract every native connector keeps (tests/unit/integrations/test_connector_conformance.py checks it on the
real ones):
  - off (enabled false, or not configured) = no connection, no process, no task: start() returns at once;
  - start() twice = one worker; stop() before start(), or twice, is a no-op;
  - a failure of the service is RECORDED (last_error, shown by status() and by the doctor row), never raised to the
    caller: the engine's start-up and the scheduler keep going;
  - the HTTP client comes from engine/core/platform/http_client.make_client (standard timeouts) and is closed by stop().
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from engine.core.platform.http_client import make_client
from engine.maintenance.doctor import OK, WARN, check

logger = logging.getLogger(__name__)


class StatusConnector:
    name = "example_status"

    def __init__(self, options: dict[str, Any] | None = None):
        options = dict(options or {})
        self.enabled = bool(options.get("enabled", False))
        self.url = str(options.get("url") or "").rstrip("/")
        self.interval_s = float(options.get("interval_s") or 30)
        self.last_value: dict | None = None
        self.last_error = ""
        self.polls = 0
        self._client: httpx.AsyncClient | None = None
        self._task: asyncio.Task | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if not (self.enabled and self.url) or self.running:
            return
        self._client = make_client("local")
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=5)
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def poll_once(self) -> None:
        """One read of the service: the value, or the failure recorded (never raised)."""
        self.polls += 1
        try:
            response = await self._client.get(f"{self.url}/status")
            response.raise_for_status()
            self.last_value, self.last_error = response.json(), ""
        except (httpx.HTTPError, ValueError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:300]
            logger.warning("%s connector: %s", self.name, self.last_error)

    async def _loop(self) -> None:
        while True:
            await self.poll_once()
            await asyncio.sleep(self.interval_s)

    def status(self) -> dict[str, Any]:
        return {"name": self.name, "enabled": self.enabled, "running": self.running, "last_error": self.last_error,
                "last_value": self.last_value}

    def doctor_row(self) -> dict[str, Any]:
        """What the doctor lists for it (engine/maintenance/doctor.py check(): id, group, level, title, detail)."""
        if self.last_error:
            return check(f"connector_{self.name}", "connectors", WARN, "Example status connector", self.last_error)
        return check(f"connector_{self.name}", "connectors", OK, "Example status connector",
                     "running" if self.running else "off")
