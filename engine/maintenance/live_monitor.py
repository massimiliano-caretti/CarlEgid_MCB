"""
One snapshot of what the engine does now, for `carlegid monitor` (integrations/cli/carlegid_cli/monitor.py) through
GET /api/system/monitor (owner only, engine/api/routes/system/health.py).

Read only: nothing here starts, loads, unloads, stops or writes anything. Every part comes from memory or from a
shared cache, so a monitor asking every second does not slow a running turn:

  engine     version, readiness (the cached probes: a stale one is used while its fresh probe runs in the
             background), the engine process's uptime
  gpu        the NVIDIA GPUs (machine_sample.py); who holds the GPU (the coordinator: language-model requests in
             progress, a generation running or waiting, the background leases of training runs and calibrations);
             what is resident: CarlEgid's llama-server, Ollama's loaded models (the client's /api/ps answer, at most
             PS_MAX_AGE_S old) as CarlEgid's or another program's (engine/llm/engines/ollama_owners.py), and the
             colibrì / vLLM servers CarlEgid started (engine/llm/engines/lifecycle.py peek)
  machine    the CPU and RAM of the computer and of CarlEgid's processes (machine_sample.py)
  turns      the turns running now (ChatRunner.live_turns: phase, tokens, live speeds, never a text), how many wait
             for a turn slot, and the last turns' speeds (ChatRunner.recent_turns)
  requests   the newest /v1 requests of the API monitor (engine/api/compat/monitor.py RequestLog.recent), passed in
  jobs       the scheduler's running jobs (indexing, automations, batches, reviews) and the engine calibration
  cloud      the coding turns' cloud step (PC-2.1): its model, today's spend against the daily budget, why it could
             not run now; None while agent.escalation_cloud is off
  containers the coding sessions' containers running now (PC-3.1: image, project, busy, commands run); None while
             sandbox.session_container is off and none runs
  batches    the `carlegid batch` runs their CLIs report (PC-3.2, engine/coding/batch/registry.py: items by state,
             the busy ones with their branch); None while no batch ran since the start

A part that cannot be read is None (the terminal shows "unknown"), never a made-up number.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import EngineReadiness
    from engine.maintenance.machine_sample import MachineSampler

logger = logging.getLogger(__name__)

PS_MAX_AGE_S = 5.0          # Ollama's /api/ps asked at most this often for the monitor (the client's own cache)
OLLAMA_WAIT_S = 1.5         # a slow Ollama makes its part unknown, never the snapshot late
RECENT_TURNS = 8
CALIBRATION_FIELDS = ("running", "model", "engine", "stopped_because")
MB = 1024 * 1024


async def snapshot(services: "EngineReadiness", runner: Any, requests: dict | None,
                   sampler: "MachineSampler") -> dict[str, Any]:
    """The monitor's whole answer (see the module docstring)."""
    from engine.core import version

    parts = await asyncio.gather(_readiness(services), sampler.gpus(), sampler.system(), _ollama_entries(services),
                                 return_exceptions=True)
    for failed in (part for part in parts if isinstance(part, BaseException)):
        logger.warning("Monitor: a part was not read: %r", failed)    # that part is unknown, the rest answers
    ready, gpus, system, loaded = (None if isinstance(part, BaseException) else part for part in parts)
    system = system or {}
    entries, ollama_state = loaded or (None, "unknown")
    lifecycle = getattr(getattr(services, "engines", None), "lifecycle", None)
    servers = await asyncio.to_thread(_servers, lifecycle) if hasattr(lifecycle, "peek") else []
    resident = _safe(_resident, services, entries) or []
    return {"version": version.current(), "time": round(time.time(), 3), "ready": ready,
            "uptime_s": system.get("uptime_s"), "ollama": ollama_state,
            "gpu": {"devices": gpus, "holders": _safe(_holders, services), "resident": resident + servers},
            "machine": system.get("machine"), "processes": system.get("processes"),
            "turns": _safe(_turns, services, runner, resident + servers), "requests": requests,
            "jobs": _safe(_jobs, services), "calibration": _safe(_calibration, services),
            "cloud": await asyncio.to_thread(_safe, _cloud, services), "containers": _safe(_containers, services),
            "batches": _safe(_batches, services)}


def _safe(part: Any, *args: Any) -> Any:
    """One part of the snapshot, None when it cannot be read: the monitor never fails for one part."""
    try:
        return part(*args)
    except Exception as exc:
        logger.warning("Monitor: %s not read: %r", part.__name__.strip("_"), exc)
        return None


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #

async def _readiness(services: "EngineReadiness") -> dict[str, Any] | None:
    readiness = getattr(services, "readiness", None)
    if readiness is None:
        return None
    try:
        report = await readiness.report(services, wait=False)
    except Exception as exc:                          # a probe that fails: unknown
        logger.debug("Monitor: readiness not read: %s", exc)
        return None
    problems = {name: part.get("reason", "") for name, part in (report.get("components") or {}).items()
                if part.get("state") not in ("ready", "missing")}
    return {"status": report.get("status"), "problems": problems}


# --------------------------------------------------------------------------- #
# GPU
# --------------------------------------------------------------------------- #

def _holders(services: "EngineReadiness") -> dict[str, Any] | None:
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    state = getattr(gpu, "state", None)
    return state() if callable(state) else None


async def _ollama_entries(services: "EngineReadiness") -> tuple[list[dict] | None, str]:
    """(Ollama's loaded models, "ok" | "unreachable" | "slow" | "unknown"); None entries when not read."""
    reader = getattr(getattr(services, "ollama", None), "loaded_models", None)
    if reader is None:
        return None, "unknown"
    try:
        return await asyncio.wait_for(reader(max_age=PS_MAX_AGE_S), timeout=OLLAMA_WAIT_S), "ok"
    except asyncio.TimeoutError:
        return None, "slow"
    except Exception:                                 # not running, refused: the part is unknown
        return None, "unreachable"


def _llama_server(services: "EngineReadiness") -> Any:
    server = getattr(getattr(services, "llamacpp", None), "_server", None)
    return server if server is not None and getattr(server, "alive", False) else None


def _resident(services: "EngineReadiness", entries: list[dict] | None) -> list[dict]:
    """CarlEgid's llama-server and Ollama's loaded models, each with whose it is."""
    rows: list[dict] = []
    server = _llama_server(services)
    if server is not None:
        rows.append({"engine": "llama-server", "model": str(server.model or ""), "owner": "carlegid",
                     "vram_mb": int(server.vram_mb or 0) or None, "pid": server.pid,
                     "context": int(server.context or 0) or None})
    if entries is None:
        return rows
    from engine.llm.engines.ollama_owners import classify

    held = classify(services.ollama, entries)
    for entry in entries:
        name = str(entry.get("name") or entry.get("model") or "")
        owner = "carlegid" if name in held.own else "leaving" if name in held.leaving else "other"
        size, vram = int(entry.get("size") or 0), int(entry.get("size_vram") or 0)
        rows.append({"engine": "ollama", "model": name, "owner": owner, "vram_mb": vram // MB, "size_mb": size // MB,
                     "context": entry.get("context_length") or None})
    return rows


def _servers(lifecycle: Any) -> list[dict]:
    """colibrì / vLLM processes CarlEgid started and that still run (the engine selector's lifecycle, read only)."""
    from engine.llm.engines import SERVERS

    rows = []
    for engine in SERVERS:
        try:
            owned = lifecycle.peek(engine)
        except Exception as exc:                      # an unreadable state file: nothing shown for it
            logger.debug("Monitor: %s not read: %s", engine, exc)
            continue
        if owned:
            rows.append({"engine": engine, "model": owned.get("model_id") or "", "owner": "carlegid",
                         "vram_mb": None, "pid": owned.get("pid")})
    return rows


# --------------------------------------------------------------------------- #
# Turns and jobs
# --------------------------------------------------------------------------- #

def engine_of(model: str, resident: list[dict]) -> str | None:
    """The engine that serves a turn's model now, as far as the monitor can tell (None = cannot tell)."""
    if not model:
        return None
    from engine.llm.engines.ollama_owners import variants

    if "@" in model:                                  # "<id>@colibri", "<id>@vllm", a configured endpoint
        return model.rsplit("@", 1)[1] or None
    names = variants(model)
    for row in resident:
        if names & variants(row.get("model")):
            return str(row["engine"])
    return None


def _served_name(services: "EngineReadiness", model: str) -> str:
    """The name CarlEgid's llama-server serves a chat's model as (a local model's alias: its model), else the name."""
    backend = getattr(services, "llamacpp", None)
    try:
        return str(backend.served_name(model)) if backend is not None and model else model
    except Exception:                                 # a backend without aliases: the name as it is
        return model


def _turns(services: "EngineReadiness", runner: Any, resident: list[dict]) -> dict[str, Any] | None:
    live = getattr(runner, "live_turns", None)
    if live is None:
        return None
    running = live()
    for row in running:
        model = str(row.get("model") or "")
        # an alias ("inkling-2-mini-base") runs on the server as its model ("inkling-2-mini"): named by either
        row["engine"] = engine_of(model, resident) or engine_of(_served_name(services, model), resident)
    recent = list(getattr(runner, "recent_turns", None) or ())[-RECENT_TURNS:]
    return {"running": running, "waiting": sum(1 for row in running if row.get("waiting_slot")),
            "waiting_model": sum(1 for row in running if "waiting_model_s" in row),
            "max_parallel": int(getattr(services.settings.server, "max_parallel_turns", 0) or 0) or None,
            "recent": list(reversed(recent))}


def _jobs(services: "EngineReadiness") -> list[dict] | None:
    scheduler = getattr(services, "scheduler", None)
    if scheduler is None:
        return None
    now = time.time()
    return [{"kind": job.kind, "title": job.title, "detail": job.detail, "tokens": job.tokens or None,
             "elapsed_s": int(max(0.0, now - job.started_at))}
            for job in list(getattr(scheduler, "running", {}).values())]


def _calibration(services: "EngineReadiness") -> dict[str, Any] | None:
    calibrator = getattr(getattr(services, "engines", None), "calibrator", None)
    state = getattr(calibrator, "state", None)
    if not isinstance(state, dict):
        return None
    return {key: state.get(key) for key in CALIBRATION_FIELDS}


def _cloud(services: "EngineReadiness") -> dict[str, Any] | None:
    from engine.agents.strategy.cloud_step.report import monitor_part

    return monitor_part(services.settings, getattr(services, "remote_models", None))


def _containers(services: "EngineReadiness") -> dict[str, Any] | None:
    """From memory only (the registry's snapshot): nothing is asked of Podman or Docker here."""
    if "engine.sandbox.session.manager" not in sys.modules:
        return None                                   # never used since the start: nothing to show
    from engine.sandbox.session.report import monitor_part as containers_part

    return containers_part(services.settings)


def _batches(services: "EngineReadiness") -> list[dict] | None:
    from engine.coding.batch.registry import monitor_part as batches_part

    return batches_part(services)


__all__ = ["engine_of", "snapshot"]
