"""
Liveness vs readiness (AR-35).

/api/health is LIVENESS only: the engine process answers. It never waits for an outbound probe; its "ollama" /
"comfyui" keys (kept for the existing clients) are the last cached probe results, refreshed in the background when
older than PROBE_TTL_S.

/api/ready (owner / local) is READINESS per component, each one of:
    ready       works
    starting    its start-up step has not finished yet
    degraded    works with a limit (reason)
    missing     an optional backend that is not there (reason): never an overall failure
    failed      does not work (reason)

The state comes from what the start-up steps recorded (engine/app/warm_up.py `_guarded`), from the components' own
state (MCP connections, the model list, the scheduler's loop) and from the cached probes of
Ollama and ComfyUI (one probe at a time per backend, each bounded by PROBE_TIMEOUT_S: a slow backend makes the report
say so, it never makes the request hang). Overall: failed when a REQUIRED component failed, starting while a start-up
step runs or a required component is starting, degraded when anything else is not ready (missing excluded), else ready.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

from engine.core.background_tasks import background
from engine.core.service_views import EngineReadiness, McpAccess, MediaBackends, ModelAccess, Scheduling

READY, STARTING, DEGRADED, MISSING, FAILED = "ready", "starting", "degraded", "missing", "failed"
PROBE_TTL_S = 10.0          # a probe result is reused this long
PROBE_TIMEOUT_S = 2.0       # /api/ready waits this long for a probe, then reports the backend as slow
REQUIRED = ("ollama", "models", "scheduler")
COMPONENTS = ("ollama", "models", "embeddings", "sandbox", "mcp", "comfyui", "scheduler")
# The start-up steps of engine/app/warm_up.py behind each component
STEP_OF = {"models": "model list", "embeddings": "tool embeddings", "sandbox": "sandbox isolation",
           "mcp": "MCP connectors"}


def _probes(services: EngineReadiness) -> dict[str, Callable[[], Awaitable[bool]]]:
    comfy = services.comfy_server
    return {"ollama": services.ollama.is_available, "comfyui": comfy.is_running if comfy is not None else _off}


async def _off() -> bool:
    """A component of a feature the profile leaves out: never running."""
    return False


class Readiness:
    """Start-up step states and the cached backend probes of one engine (EngineServices.readiness)."""

    def __init__(self) -> None:
        self.steps: dict[str, tuple[str, str]] = {}          # step label -> (state, reason)
        self._results: dict[str, tuple[float, bool | None]] = {}   # backend -> (monotonic time, answered; None = slow)
        self._inflight: dict[str, asyncio.Task] = {}

    # ---------------------------------------------------------------- start-up steps
    def step_started(self, label: str) -> None:
        self.steps[label] = (STARTING, "")

    def step_finished(self, label: str, result: Any = None) -> None:
        """A step's result: a non-empty string is the reason it runs with a limit (the sandbox's isolation)."""
        reason = result if isinstance(result, str) else ""
        self.steps[label] = (DEGRADED, reason) if reason else (READY, "")

    def step_failed(self, label: str, reason: str) -> None:
        self.steps[label] = (FAILED, reason)

    # ---------------------------------------------------------------- backend probes
    def cached(self, name: str) -> bool | None:
        """The last probe result (None: never probed, or the last probe did not answer in time)."""
        entry = self._results.get(name)
        return entry[1] if entry else None

    def _stale(self, name: str) -> bool:
        entry = self._results.get(name)
        return entry is None or time.monotonic() - entry[0] >= PROBE_TTL_S

    def _probe_task(self, name: str, probe: Callable[[], Awaitable[bool]]) -> asyncio.Task:
        task = self._inflight.get(name)
        if task is None or task.done():
            async def run() -> bool:
                try:
                    answered = bool(await probe())
                except Exception:
                    answered = False
                self._results[name] = (time.monotonic(), answered)
                return answered
            task = self._inflight[name] = background.spawn(run(), name=f"readiness probe {name}")
        return task

    def refresh_soon(self, services: EngineReadiness) -> None:
        """Starts a background probe of every stale backend (never awaited: the liveness route stays instant)."""
        for name, probe in _probes(services).items():
            if self._stale(name):
                self._probe_task(name, probe)

    async def probe(self, services: EngineReadiness, wait: bool = True) -> dict[str, bool | None]:
        """Every backend's answer, from the cache or a fresh probe waited at most PROBE_TIMEOUT_S (None = slow).
        wait=False (`carlegid monitor`, polled): a stale answer is used while its fresh probe runs in the background;
        only a backend never probed yet is waited for."""
        tasks = {name: self._probe_task(name, probe) for name, probe in _probes(services).items() if self._stale(name)}
        waited = {name: task for name, task in tasks.items() if wait or name not in self._results}
        if waited:
            await asyncio.wait(waited.values(), timeout=PROBE_TIMEOUT_S)
        results: dict[str, bool | None] = {}
        for name in _probes(services):
            task = tasks.get(name)
            if task is None or (name not in waited and not task.done()):
                results[name] = self.cached(name)
            else:
                results[name] = task.result() if task.done() and not task.cancelled() else None
        return results

    # ---------------------------------------------------------------- report
    async def report(self, services: EngineReadiness, wait: bool = True) -> dict:
        probed = await self.probe(services, wait)
        components = {
            "ollama": _backend(probed["ollama"], required=True),
            "models": self._models(services),
            "embeddings": self._step_component("embeddings") or (READY, ""),
            "sandbox": self._step_component("sandbox") or (READY, ""),
            "mcp": self._mcp(services),
            "comfyui": _comfyui(services, probed["comfyui"]),
            "scheduler": _scheduler(services),
        }
        steps_running = not self.steps or any(state == STARTING for state, _ in self.steps.values())
        overall = overall_state(components, steps_running)
        return {"status": overall,
                "components": {name: {"state": state, **({"reason": reason} if reason else {}),
                                      "required": name in REQUIRED} for name, (state, reason) in components.items()}}

    def _step_component(self, component: str) -> tuple[str, str] | None:
        """The component's start-up step when it has not finished well (None when it finished, or never ran)."""
        state = self.steps.get(STEP_OF[component])
        if state is None:
            return None if self.steps else (STARTING, "")      # no step recorded yet: the start-up has not begun
        return state if state[0] != READY else None

    def _models(self, services: ModelAccess) -> tuple[str, str]:
        names = services.models.known_names()
        if names:
            return READY, ""
        return self._step_component("models") or (FAILED, "no model installed")

    def _mcp(self, services: McpAccess) -> tuple[str, str]:
        pending = self._step_component("mcp")
        if pending is not None:
            return pending
        bridge = services.mcp
        connections = list(getattr(bridge, "connections", None) or [])
        if not connections:
            return MISSING, "no connector configured"
        from engine.integrations.mcp_bridge import STATUS_CONNECTED, STATUS_STARTING
        broken = sorted(c.name for c in connections if c.status not in (STATUS_CONNECTED, STATUS_STARTING))
        if broken:
            return DEGRADED, f"{len(broken)} of {len(connections)} connectors not connected: {', '.join(broken)}"
        if any(c.status == STATUS_STARTING for c in connections):
            return STARTING, ""
        return READY, ""


def _backend(answered: bool | None, required: bool) -> tuple[str, str]:
    if answered:
        return READY, ""
    if answered is None:
        return DEGRADED, f"no answer within {PROBE_TIMEOUT_S:.0f} s"
    return (FAILED, "not reachable") if required else (MISSING, "not running")


def _comfyui(services: MediaBackends, answered: bool | None) -> tuple[str, str]:
    state, reason = _backend(answered, required=False)
    if services.comfy_server is None:
        return state, "not in this profile (features: media)"
    if state == MISSING and services.settings.comfyui.autostart:
        reason = "not running (started when an image or a video is asked)"
    return state, reason


def _scheduler(services: Scheduling) -> tuple[str, str]:
    scheduler = services.scheduler
    if scheduler is None:
        return STARTING, ""
    running = getattr(scheduler, "is_running", None)
    if running is not None and not running():
        return FAILED, "the scheduler's loop is not running"
    return READY, ""


def overall_state(components: dict[str, tuple[str, str]], steps_running: bool) -> str:
    states = {name: state for name, (state, _) in components.items()}
    if any(states[name] == FAILED for name in REQUIRED):
        return FAILED
    if steps_running or any(states[name] == STARTING for name in REQUIRED):
        return STARTING
    if any(state not in (READY, MISSING) for state in states.values()):
        return DEGRADED
    return READY
