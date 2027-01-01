"""
Language server manager: one server per (project root, server language), started lazily.

  get(root, language)       running client (started now if needed and available); None when no server is
                            installed, it failed to start, or it keeps crashing (then the caller falls back)
  running(root, language)   the client only if it is already running (never starts one: cheap, for checks)
  shutdown_all()            stops every server (engine shutdown, tests)

Policies (adaptive, not tuned to one machine):
  - idle servers stop by themselves after agent.lsp_idle_shutdown_s (default 600 s)
  - at most agent.lsp_max_servers at once (0 = by memory: one per 4 GB of RAM, between 2 and 8); the least
    recently used one is stopped to make room
  - a crashed server is restarted at the next request; after 3 crashes / failed starts in 10 minutes it is left
    alone for 10 minutes (requests fall back to jedi / text search)
  - a client belongs to one event loop: a client of a closed/other loop is killed and replaced
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from pathlib import Path
from typing import Any

from engine.coding.lsp.client import LspClient
from engine.coding.lsp.protocol import LspError
from engine.coding.lsp.servers import find_server

logger = logging.getLogger(__name__)

FAILURE_WINDOW_S = 600.0
MAX_FAILURES = 3
BROKEN_PAUSE_S = 600.0


def _memory_gb() -> float:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024 ** 3
    except (ValueError, OSError, AttributeError):
        from engine.core.platform.os_support import memory_mb

        found = memory_mb()                                     # Windows: no sysconf
        return found[0] / 1024 if found else 8.0


def auto_max_servers() -> int:
    return int(max(2, min(8, _memory_gb() // 4)))


class LspManager:
    def __init__(self):
        self.enabled = True
        self.custom: dict[str, Any] = {}
        self.request_timeout_s = 15.0
        self.start_timeout_s = 20.0
        self.idle_shutdown_s = 600.0
        self.max_servers = 0
        self._clients: dict[tuple[str, str], LspClient] = {}
        # one start lock per (root, language), for the event loop it was made on (a new loop gets a new lock: keyed by
        # the loop object itself, never by id(loop), which a later loop may reuse; one entry per project at most)
        self._locks: dict[tuple[str, str], tuple[asyncio.AbstractEventLoop, asyncio.Lock]] = {}
        self._failures: dict[tuple[str, str], list[float]] = {}
        self._broken: dict[tuple[str, str], tuple[float, str]] = {}
        self._errors: dict[tuple[str, str], str] = {}

    # ------------------------------------------------------------------ configuration
    def configure(self, settings: Any = None, **overrides: Any) -> "LspManager":
        """Reads agent.lsp_* from the settings (an AgentSettings or the whole Settings); keyword overrides win."""
        agent = getattr(settings, "agent", settings)
        values = {
            "enabled": getattr(agent, "lsp_enabled", self.enabled),
            "custom": getattr(agent, "lsp_servers", self.custom) or {},
            "request_timeout_s": getattr(agent, "lsp_request_timeout_s", self.request_timeout_s),
            "start_timeout_s": getattr(agent, "lsp_start_timeout_s", self.start_timeout_s),
            "idle_shutdown_s": getattr(agent, "lsp_idle_shutdown_s", self.idle_shutdown_s),
            "max_servers": getattr(agent, "lsp_max_servers", self.max_servers),
        } if agent is not None else {}
        values.update(overrides)
        for name, value in values.items():
            setattr(self, name, value)
        return self

    def limit(self) -> int:
        return int(self.max_servers) if self.max_servers and int(self.max_servers) > 0 else auto_max_servers()

    @staticmethod
    def _key(root: Path | str, language: str) -> tuple[str, str]:
        return str(Path(root).resolve()), language

    # ------------------------------------------------------------------ access
    def running(self, root: Path | str, language: str) -> LspClient | None:
        client = self._clients.get(self._key(root, language))
        if client is None or not client.alive:
            return None
        try:
            if client.loop is not asyncio.get_running_loop():
                return None
        except RuntimeError:
            return None
        return client

    def last_error(self, root: Path | str, language: str) -> str:
        return self._errors.get(self._key(root, language), "")

    def available(self, root: Path | str, language: str) -> bool:
        """A server is installed for the language (no start)."""
        return self.enabled and find_server(language, Path(root), self.custom, local=self.local_allowed(root)) is not None

    @staticmethod
    def local_allowed(root: Path | str) -> bool:
        """May a server inside the project itself be used (own project, or allowed once: project_trust.py)?"""
        from engine.coding.workspace.project_trust import local_tools_allowed
        try:
            return local_tools_allowed(root)
        except Exception as exc:                                  # never the project's program when unsure
            logger.warning("Project trust not decided for %s: %s", root, exc)
            return False

    async def get(self, root: Path | str, language: str, *, start: bool = True) -> LspClient | None:
        if not self.enabled or not language:
            return None
        key = self._key(root, language)
        loop = asyncio.get_running_loop()
        client = self._clients.get(key)
        if client is not None and client.loop is not loop:
            self._drop(key, kill=True)                            # client of another (closed) event loop
            client = None
        if client is not None and client.alive:
            client.touch()
            return client
        if not start:
            return None
        broken = self._broken.get(key)
        if broken and time.monotonic() < broken[0]:
            return None
        async with self._start_lock(key, loop):
            client = self._clients.get(key)
            if client is not None and client.alive and client.loop is loop:
                return client
            if client is not None:                               # dead: crashed (counted) or stopped when idle
                if client.exit_reason and client.exit_reason != "idle" and not client.closing:
                    self._failed(key, client.exit_reason)
                self._drop(key, kill=True)
                broken = self._broken.get(key)
                if broken and time.monotonic() < broken[0]:
                    return None
            local = await asyncio.to_thread(self.local_allowed, key[0])
            found = find_server(language, Path(key[0]), self.custom, local=local)
            if found is None:
                self._errors[key] = f"no language server installed for {language}"
                return None
            spec, argv = found
            await self._make_room()
            client = LspClient(spec, argv, Path(key[0]), request_timeout_s=float(self.request_timeout_s),
                               start_timeout_s=float(self.start_timeout_s), idle_shutdown_s=float(self.idle_shutdown_s),
                               on_exit=lambda finished, key=key: self._on_exit(key, finished))
            try:
                with _started_for(Path(key[0])):
                    await client.start()
            except LspError as exc:
                self._failed(key, str(exc))
                logger.info("Language server %s for %s not started: %s", spec.name, key[0], exc)
                return None
            self._clients[key] = client
            self._errors.pop(key, None)
            logger.info("Language server %s started for %s (%s)", spec.name, key[0], language)
            return client

    def _start_lock(self, key: tuple[str, str], loop: asyncio.AbstractEventLoop) -> asyncio.Lock:
        entry = self._locks.get(key)
        if entry is None or entry[0] is not loop:
            entry = self._locks[key] = (loop, asyncio.Lock())
        return entry[1]

    def _failed(self, key: tuple[str, str], reason: str) -> None:
        now = time.monotonic()
        recent = [t for t in self._failures.get(key, []) if now - t < FAILURE_WINDOW_S] + [now]
        self._failures[key] = recent
        self._errors[key] = reason
        if len(recent) >= MAX_FAILURES:
            self._broken[key] = (now + BROKEN_PAUSE_S, reason)
            logger.warning("Language server for %s (%s) failed %d times: paused for %.0f s", key[0], key[1], len(recent),
                           BROKEN_PAUSE_S)

    def _on_exit(self, key: tuple[str, str], client: LspClient) -> None:
        if self._clients.get(key) is client and client.exit_reason == "idle":
            self._clients.pop(key, None)

    def _drop(self, key: tuple[str, str], kill: bool = False) -> None:
        client = self._clients.pop(key, None)
        if client is not None and kill:
            client.kill_now()

    async def _make_room(self) -> None:
        alive = [(c.last_used, k) for k, c in self._clients.items() if c.alive]
        excess = len(alive) + 1 - self.limit()
        for _, key in sorted(alive)[:max(excess, 0)]:
            client = self._clients.pop(key)
            client.exit_reason = "idle"
            logger.info("Stopping language server %s (%s) to stay within %d servers", client.name, key[0], self.limit())
            with contextlib.suppress(Exception):
                await client.shutdown()

    # ------------------------------------------------------------------ status / shutdown
    def status(self) -> list[dict[str, Any]]:
        rows = []
        now = time.monotonic()
        for (root, language), client in self._clients.items():
            rows.append({"root": root, "language": language, "server": client.name, "alive": client.alive,
                         "idle_s": round(now - client.last_used, 1), "exit_reason": client.exit_reason})
        for (root, language), (until, reason) in self._broken.items():
            if until > now:
                rows.append({"root": root, "language": language, "server": "", "alive": False, "paused_s": round(until - now),
                             "exit_reason": reason})
        return rows

    def reset_failures(self) -> None:
        self._failures.clear()
        self._broken.clear()
        self._errors.clear()

    async def shutdown_all(self) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        clients = list(self._clients.values())
        self._clients.clear()
        polite = [c for c in clients if c.loop is loop and c.alive]
        for client in clients:
            if client not in polite:
                client.kill_now()
        if polite:
            await asyncio.gather(*(c.shutdown() for c in polite), return_exceptions=True)

    def kill_all(self) -> None:
        for client in self._clients.values():
            client.kill_now()
        self._clients.clear()


_manager: LspManager | None = None


def get_manager(settings: Any = None) -> LspManager:
    """The process-wide manager (configured from the settings when given)."""
    global _manager
    if _manager is None:
        _manager = LspManager()
        if settings is None:                                       # first use without settings: the engine's own
            try:
                from engine.core.settings import get_settings
                _manager.configure(get_settings())
            except Exception as exc:
                logger.debug("LSP manager not configured from the engine settings: %s", exc)
    if settings is not None:
        _manager.configure(settings)
    return _manager


def _started_for(root: Path):
    """A server for a temporary chat's own folder is the chat's (its folders, its scope); one for any other root
    serves every later chat: started outside the chat (engine/core/temporary_scope.py outside)."""
    from engine.core import temporary_scope

    layout = temporary_scope.current()
    if layout is not None and root.resolve().is_relative_to(Path(layout.root).resolve()):
        return contextlib.nullcontext()
    return temporary_scope.outside()
