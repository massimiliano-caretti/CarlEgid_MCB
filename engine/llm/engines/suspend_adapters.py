"""
What each engine can do by itself to give the GPU back (RT-8, engines.native_suspend; native_suspend.py chooses), as
its adapter declares it, and the HTTP calls that read its state (tests replace them). Nothing is asked of an engine
that its adapter does not declare.

  engine     suspend (process kept, GPU freed)     unload (model leaves)   resume                     stop  before RT-8
  llamacpp   sleeps by itself after                 -                       auto: its next request     yes   stop
             --sleep-idle-seconds (b13043+);                                reloads the model
             GET /props "is_sleeping"
  vllm       - (owner 2026-12-19: its sleep needs   -                       -                          yes   stop
             vLLM's development API)
  strata     -                                      POST /unload?wait=N     auto: its next request     yes   unload
                                                                            (GET /health "loaded")
  colibri    -                                      -                       -                          yes   stop
  ollama     -                                      keep_alive 0            auto                       never unload

vLLM is only ever stopped: it is never started with --enable-sleep-mode nor with VLLM_SERVER_DEV_MODE (that opens
vLLM's development API), and no sleep or wake call is ever sent to it. The admin calls that remain (llama-server's GET
/props) go ONLY to a loopback address (local_server.loopback_problem, the same guard every local server passes),
refused before any connection otherwise.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from engine.llm.engines import COLIBRI, LLAMACPP, OLLAMA, STRATA, VLLM

logger = logging.getLogger(__name__)

SUSPEND, UNLOAD, STOP = "suspend", "unload", "stop"
ACTIONS = (SUSPEND, UNLOAD, STOP)
AUTO = "auto"
LLAMA_SLEEP_FLAG = "--sleep-idle-seconds"


@dataclass(frozen=True)
class Native:
    """One engine's native actions (the capability table of RT-8)."""
    engine: str
    suspend: bool = False
    unload: bool = False
    stop: bool = False
    resume: str = ""                         # auto (its next request brings the model back) | "" (none)
    today: str = STOP                        # what CarlEgid did before RT-8: the fallback
    self_timed: bool = False                 # it suspends by itself (llama-server's idle timer), never on request

    def actions(self) -> tuple[str, ...]:
        return tuple(action for action in ACTIONS if getattr(self, action))

    def to_dict(self) -> dict[str, Any]:
        return {"suspend": self.suspend, "unload": self.unload, "stop": self.stop, "resume": self.resume,
                "today": self.today, "self_timed": self.self_timed}


def root_of(url: str) -> str:
    """The server's root (http://127.0.0.1:8787/v1 -> http://127.0.0.1:8787), where the admin endpoints are."""
    from engine.llm.backends.openai_compatible.local_server import health_url

    return health_url(url).removesuffix("/health")


def refused(url: str) -> str:
    """"" when `url` is this computer's loopback, else why an admin call there is refused (no connection made)."""
    from engine.llm.backends.openai_compatible.local_server import loopback_problem

    problem = loopback_problem(url)
    return f"refused: {problem}" if problem else ""


class Http:
    """The admin calls of the adapters (tests replace it): loopback only, never raises."""

    async def call(self, method: str, url: str, path: str, *, key: str = "", params: dict | None = None,
                   json: dict | None = None, timeout_s: float = 30.0) -> tuple[int, Any]:
        """(HTTP status, JSON body or None); (0, why) when refused or not reached."""
        problem = refused(url)
        if problem:
            return 0, problem
        import httpx

        from engine.core.platform.http_client import make_client

        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            async with make_client("local", timeout=timeout_s, headers=headers) as client:
                response = await client.request(method, root_of(url) + path, params=params, json=json)
        except (httpx.HTTPError, OSError) as exc:
            return 0, f"{type(exc).__name__}: {exc}"
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, None


class Adapter:
    """An engine without native suspend: it is stopped (or, Ollama, unloaded) as before. No adapter changes an
    engine's command line or environment, and none suspends on request: llama-server sleeps by its own timer."""
    native = Native("")

    def __init__(self, http: Http | None = None):
        self.http = http or Http()

    async def asleep(self, url: str, key: str = "") -> bool | None:
        """The model is off the GPU while the process runs (None = not known)."""
        return None


class LlamaServer(Adapter):
    native = Native(LLAMACPP, suspend=True, stop=True, resume=AUTO, today=STOP, self_timed=True)

    @staticmethod
    def sleep_args(flags: set[str] | Any, idle_s: float) -> list[str]:
        """--sleep-idle-seconds N when this build lists it and the server has an idle stop (0 = never: none)."""
        has = flags.has if hasattr(flags, "has") else (lambda flag: flag in flags)
        return [LLAMA_SLEEP_FLAG, str(int(idle_s))] if idle_s and idle_s >= 1 and has(LLAMA_SLEEP_FLAG) else []

    async def asleep(self, url: str, key: str = "") -> bool | None:
        status, body = await self.http.call("GET", url, "/props", key=key, timeout_s=5.0)
        found = body.get("is_sleeping") if status == 200 and isinstance(body, dict) else None
        return found if isinstance(found, bool) else None


class Strata(Adapter):
    """Strata's POST /unload (lifecycle.py's HttpProbe.unload, the call it made before RT-8), generalised: an unload
    the native choice makes, timed, its reload at the next request measured."""
    native = Native(STRATA, unload=True, stop=True, resume=AUTO, today=UNLOAD)

    def __init__(self, http: Http | None = None, probe: Any = None):
        super().__init__(http)
        self.probe = probe

    async def asleep(self, url: str, key: str = "") -> bool | None:
        loaded = await self.probe.loaded(url, key) if self.probe is not None else None
        return None if loaded is None else not loaded


ADAPTERS: dict[str, type[Adapter]] = {LLAMACPP: LlamaServer, STRATA: Strata}
TABLE: dict[str, Native] = {
    LLAMACPP: LlamaServer.native, STRATA: Strata.native,
    VLLM: Native(VLLM, stop=True, today=STOP),          # stop only: its sleep needs vLLM's development API (owner)
    COLIBRI: Native(COLIBRI, stop=True, today=STOP),
    OLLAMA: Native(OLLAMA, unload=True, resume=AUTO, today=UNLOAD),     # the daemon is never stopped
}


def native(engine: str) -> Native:
    return TABLE.get(engine, Native(engine, stop=True))


def table() -> dict[str, dict[str, Any]]:
    """The capability table (GET /api/engines "native_suspend")."""
    return {engine: found.to_dict() for engine, found in TABLE.items()}


__all__ = ["ACTIONS", "ADAPTERS", "Adapter", "AUTO", "Http", "LLAMA_SLEEP_FLAG", "LlamaServer", "Native", "STOP",
           "SUSPEND", "Strata", "TABLE", "UNLOAD", "native", "refused", "root_of", "table"]
