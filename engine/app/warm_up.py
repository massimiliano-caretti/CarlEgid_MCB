"""
Engine start-up work that must not delay it, and residency guards for the background jobs.

At start-up, in the background:
  - MCP connectors are started (their tools appear as soon as they are ready);
  - the model list is read (the /api/show calls run together);
  - the embeddings of the tool descriptions are loaded from disk or computed once;
  - the location is looked up;
  - what the first chat turn would load on the event loop (its modules, the interface catalogs, the agent
    manifests) is loaded in a thread (engine/app/turn_warm_up.py, performance.warm_turn_path);
  - the sandbox's effective self-test and the audit chain's checkpoint (SR26-22 / SR26-37, security_checks);
  - optionally (residency.warm_up_default_model) the default model is loaded with the
    context the first turn will need, so the first answer does not wait for the load.

The background jobs that use a model (conversation indexing, document refresh, learning
from feedback) run only when CarlEgid is idle and their model does not evict the loaded one.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Awaitable, Callable

from engine.agents.loop.agent_loop import required_context
from engine.llm.catalogue.model_router import AUTO_MODEL
from engine.core.service_views import ConversationStorage, EngineStartup, ModelAccess, ModelTools, Scheduling, SettingsView

logger = logging.getLogger(__name__)

# Typical size of the system prompt of a first turn (tokens), used to plan the warm-up context
TYPICAL_SYSTEM_PROMPT_TOKENS = 3500


def warm_up_model_name(services: SettingsView) -> str:
    """The configured model of the first turn: the personal conversation model when one is set (measured: qwen3.5:4b was
    warmed while every chat used qwen3.5:9b, and the first answer waited 14 s for the load), else the default model."""
    conversation = str(getattr(services.settings.router, "conversation_model", "") or "")
    if conversation and conversation != AUTO_MODEL:
        return conversation
    name = services.settings.ollama.default_model
    if name == AUTO_MODEL:
        name = services.settings.router.fast_model
    return name


AUTOMATION_TITLE = "⏰%"               # the chats of scheduled tasks say nothing about the next message


def last_chat_model(services: ConversationStorage) -> str:
    """The model of the newest chat ("" = none, or Auto): the best guess of the next message's. A temporary chat never
    says it."""
    database = getattr(services, "database", None)
    if database is None:
        return ""
    try:
        rows = database.query("SELECT model FROM conversations WHERE temporary = 0 AND title NOT LIKE ? "
                              "ORDER BY updated_at DESC LIMIT 1", (AUTOMATION_TITLE,))
    except Exception as exc:                       # a guess: the configured model answers
        logger.debug("The newest chat's model not read: %s", exc)
        return ""
    name = str((rows[0]["model"] if rows else "") or "")
    return "" if name == AUTO_MODEL else name


async def warm_up_default_model(services: EngineStartup) -> bool:
    """Loads the model of the newest chat, else the configured one, with the planned context, then the embedding model
    every request needs. Never evicts another loaded model. True if loaded."""
    last, configured = await asyncio.to_thread(last_chat_model, services), warm_up_model_name(services)
    info = await services.models.get(last) if last and last != configured else None
    name = last if info is not None and info.source == "ollama" else configured
    if not await load_model(services, name):
        return False
    from engine.llm.backends.embed_guard import load_ahead
    try:
        await load_ahead(services.ollama, services.settings.memory.embedding_model)
    except Exception as exc:                       # the first request loads it as before
        logger.info("Embedding model not loaded in advance: %r", exc)
    return True


async def load_model(services: ModelTools, name: str, evict: bool = False,
                     still_idle: Callable[[], bool] | None = None) -> bool:
    """Loads `name` with the planned context (the ON switch passes the selected model). Without `evict` a model that
    would evict the one already loaded is skipped. `still_idle` (the editor pre-warm): when it answers False after the
    load (a turn started meanwhile), the model is not loaded again with a corrected context. True if loaded."""
    model = await services.models.get(name)
    if model is None or model.source != "ollama":
        return False
    residency = getattr(services, "residency", None)
    if not evict and residency is not None and not await residency.fits_alongside(model.name):
        logger.info("Warm-up of %s skipped: it would evict the model already loaded", model.name)
        return False
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    tools = services.tools.select(list(CORE_TOOLS), computer_access=True) if model.has_tools else []
    tools_tokens = len(json.dumps([tool.schema() for tool in tools], ensure_ascii=False)) // 3
    min_ctx = required_context(TYPICAL_SYSTEM_PROMPT_TOKENS + tools_tokens)
    # What the past turns of this model needed (90th percentile, performance.warm_up_learned_context): loaded at that
    # size, the first turn does not reload it larger (engine/llm/context/turn_context_pin.py)
    typical_need = getattr(services.memory_planner, "typical_need", None)
    learned = typical_need(model.name) if typical_need is not None else None
    if isinstance(learned, int) and learned > min_ctx:
        logger.info("Warm-up of %s planned for %d tokens, what its recent turns needed (typical first prompt: %d)",
                    model.name, learned, min_ctx)
        min_ctx = learned
    options = await services.memory_planner.options_for(model, services.context_builder.context_window(model),
                                                        min_ctx=min_ctx)
    # An empty chat request only loads the model (with keep_alive and num_ctx)
    await services.ollama.chat(model.name, [], options={"num_ctx": options["num_ctx"]})
    # Measured at once: partly on the CPU although a smaller context fits whole -> reloaded now with the calibrated
    # context (nobody is waiting for an answer yet)
    after_load = getattr(services.memory_planner, "after_load", None)
    corrected = await after_load(model, services.context_builder.context_window(model), min_ctx=min_ctx) \
        if after_load is not None else None
    if corrected and corrected.get("num_ctx") != options["num_ctx"] and (still_idle is None or still_idle()):
        logger.info("Model %s reloaded with context %d (measured: %d did not fit on the GPU)", model.name,
                    corrected["num_ctx"], options["num_ctx"])
        options = corrected
        await services.ollama.chat(model.name, [], options={"num_ctx": options["num_ctx"]})
        await services.memory_planner.measure(model)          # measured again (a further change waits for a turn)
    if residency is not None:
        residency.invalidate()
    logger.info("Model %s loaded in advance (context %d)", model.name, options["num_ctx"])
    return True


async def _guarded(label: str, work: Awaitable, readiness=None) -> None:
    """Runs one start-up step; a failure is logged and, with `readiness`, recorded for /api/ready (AR-35)."""
    if readiness is not None:
        readiness.step_started(label)
    try:
        result = await work
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Start-up step '%s' failed: %s", label, exc)
        if readiness is not None:
            readiness.step_failed(label, f"{type(exc).__name__}: {exc}")
        return
    if readiness is not None:
        readiness.step_finished(label, result)


ROUTE_WARM_UP_PATH = "/__carlegid_route_warm_up__"


def warm_routes(app) -> int:
    """
    FastAPI builds each route's schema lazily the first time a request walks past it (fastapi 0.142: an included
    router's effective routes, cached under its lock): the first request to a route registered late paid for ~324 of
    them on the loop (/api/system/performance 250 ms, I219-18). One walk over every route with a path no route has
    (Starlette's public BaseRoute.matches) builds them all, in a thread at start-up: then 3.6 ms. The number walked.
    """
    scope = {"type": "http", "path": ROUTE_WARM_UP_PATH, "method": "GET", "headers": [], "query_string": b"",
             "root_path": "", "scheme": "http", "server": ("127.0.0.1", 0)}
    walked = 0
    for route in getattr(getattr(app, "router", None), "routes", []):
        try:
            route.matches(dict(scope))
            walked += 1
        except Exception as exc:  # noqa: BLE001 - a route that cannot be walked is built at its first request
            logger.debug("Route not warmed: %s", exc)
    return walked


async def background_startup(services: EngineStartup, app=None) -> None:
    """Everything the engine prepares after it is already accepting requests."""
    async def start_mcp() -> None:
        await services.mcp.start(services.tools, services.permissions)
        await services.tool_selector.warm_up()             # only the new MCP tools are embedded

    async def read_models() -> None:
        from engine.llm.residency import ollama_tuning
        models = await services.models.refresh()
        logger.info("CarlEgid ready: %d models available", len(models))
        # The Ollama tuning (KV cache type) is detected BEFORE the warm-up plans its context: the memory planner reads
        # the cached result, and a plan made with the default 16-bit cost would pick the wrong context. The
        # configuration is readable without a loaded model; the check is repeated once a model is loaded (the
        # observed cache of a loaded model confirms or corrects it)
        try:
            await ollama_tuning.check(services.ollama, services.settings.ollama.base_url)
        except Exception as exc:
            logger.warning("Ollama tuning check failed: %s", exc)
        if services.settings.residency.warm_up_default_model:
            if await warm_up_default_model(services):
                await ollama_tuning.check(services.ollama, services.settings.ollama.base_url, force=True)

    async def sandbox_isolation() -> str:
        from engine.sandbox.core import log_degraded_isolation
        # says ONCE why only limits apply; the reason ("" when isolated) is the sandbox's readiness
        def probes() -> str:
            from engine.sandbox.core.detection import systemd_scope_works

            reason = log_degraded_isolation(services.settings.agent)
            systemd_scope_works()                       # cached: the first tool call's plan_for never waits for it
            from engine.sandbox.core.plan import warm_limited_network
            warm_limited_network(services.settings.agent)   # the allowlist proxy too (review 2026-10-29)
            return reason
        return await asyncio.to_thread(probes)

    async def italian_words() -> str:
        if getattr(services.settings.agent, "answer_words_check", False):   # PERF1: 120-160 ms on the first check
            def read() -> None:
                from engine.assistant.style.italian_words import available     # imported in the thread too
                available()
            await asyncio.to_thread(read)               # the dictionary read once, never on the loop
        return ""

    async def _routes(application) -> str:
        if application is not None:
            await asyncio.to_thread(warm_routes, application)     # the first request never builds them on the loop
        return ""

    async def agent_triggers() -> str:
        def compile_all() -> None:
            from engine.agents.tool_choice.tool_selector.selector import precompile_keywords
            from engine.domains.framework import on_demand, registry
            from engine.domains.framework.playbooks import detect_domains
            precompile_keywords()                          # the tool selector's keyword patterns (out of the import)
            from engine.memory.date_words import patterns
            patterns()                                     # the date words' 72 patterns (out of the import too)
            on_demand.precompile(registry.candidates(services.settings, False, None))
            detect_domains("", [])
        await asyncio.to_thread(compile_all)            # the first turn's Agent Gate never compiles them on the loop
        return ""

    async def turn_path() -> str:
        def warm() -> None:
            from engine.app import turn_warm_up           # the first turn's modules, catalogs, agent manifests
            if turn_warm_up.warm(services.settings):
                from engine.agents import virtual_context
                virtual_context.prepare(services)         # its tables checked: the first message did it on the loop
        await asyncio.to_thread(warm)                    # its import too: on the loop it stalled it (PERF1)
        return ""

    async def canvas_documents() -> str:
        from engine.assistant.artifacts import canvas_migration
        return await canvas_migration.at_start(services)   # docs/ARTIFACTS.md §9: idempotent, old rows kept

    async def one_after_another(*steps) -> None:
        """The CPU-bound warm-ups in their threads ONE AT A TIME (PERF1): run together, four threads holding the GIL
        in turn stalled the loop (and the first requests) 20-300 ms at a time in the first seconds. The routes first:
        the first request to a late route waits for them on the router's lock."""
        for label, step in steps:
            await _guarded(label, step())

    async def tool_embeddings() -> str:
        ready = await services.tool_selector.warm_up()
        return "" if ready is not False else "tool embeddings not available: tools chosen without them"

    readiness = getattr(services, "readiness", None)
    if readiness is not None:
        readiness.refresh_soon(services)                 # first Ollama / ComfyUI probe: /api/health's cached keys
    services.location.refresh_in_background()
    await asyncio.gather(
        _guarded("sandbox isolation", sandbox_isolation(), readiness),
        _guarded("MCP connectors", start_mcp(), readiness),
        _guarded("model list", read_models(), readiness),
        _guarded("tool embeddings", tool_embeddings(), readiness),
        one_after_another(("API routes", lambda: _routes(app)), ("turn path", turn_path),
                          ("agent triggers", agent_triggers), ("Italian dictionary", italian_words),
                          ("security self-checks", security_checks(services))),     # SR26-22 / 37, after the rest
        _guarded("fine-tuning runs", resumable_runs(services)),     # interrupted runs offered once, never restarted
        _guarded("repairs to check", repairs_to_check(services)),  # made before the computer's restart: named once
        _guarded("canvas documents into artifacts", canvas_documents()),
    )
    await freeze_after_start(getattr(services.settings, "performance", None))


async def freeze_after_start(performance) -> None:
    """The start-up's heap frozen (performance.gc_freeze), then the full collection between chat turns switched on or
    off (PERF-14, performance.gc_idle_collect: engine/core/perf/loop_lag.py IdleHeap). Nothing frozen: it stays off."""
    if not getattr(performance, "gc_freeze", True):
        return
    from engine.core.perf import IDLE_HEAP, freeze_heap

    await asyncio.to_thread(freeze_heap)
    IDLE_HEAP.configure(getattr(performance, "gc_idle_collect", False))


def security_checks(services: SettingsView) -> Callable[[], Awaitable]:
    """The sandbox's effective self-test and the audit chain's checkpoint (engine/maintenance/security_status.py
    background_checks), in a thread: once at start after the warm-ups, then the daily "Security checks" job."""
    async def run() -> str:
        def work() -> str:
            from engine.maintenance.security_status import background_checks
            return str(background_checks(services.settings, getattr(services, "database", None)))
        return await asyncio.to_thread(work)
    return run


async def resumable_runs(services: Scheduling) -> str:
    """The interrupted fine-tuning runs offered once (nothing with the "finetuning" feature off)."""
    import importlib

    from engine.core.features import active

    if "finetuning" not in active(services.settings):
        return "fine-tuning feature off"
    # imported in a thread: on the loop, reading its modules from a disk busy with the model's load stalled it 225 ms
    module = await asyncio.to_thread(importlib.import_module, "engine.domains.science.mlresearch.training.run_record")
    return await module.offer_resumable(services)


async def repairs_to_check(services: Scheduling) -> str:
    """The technician's repairs made before the computer was restarted and never checked (nothing without a case)."""
    def work() -> str:
        on = getattr(getattr(services.settings, "sysadmin", None), "technician", False)
        if not on or not (services.settings.paths.data_dir / "technician" / "cases").is_dir():
            return ""
        from engine.domains.computing.sysadmin.technician import reminders

        return str(reminders.remind(services) or "")
    return await asyncio.to_thread(work)


def idle_only(services: ModelAccess, model: str, job: Callable[[], Awaitable]) -> Callable[[], Awaitable[None]]:
    """A background job that runs only when CarlEgid is idle and `model` does not evict the loaded one."""
    async def run() -> None:
        residency = getattr(services, "residency", None)
        if residency is not None and not await residency.can_run_background(model):
            logger.debug("Background job postponed (busy, or %s would evict the loaded model)", model)
            return
        await job()
    return run


def _register_with_the_power_switch() -> None:
    """The chat bar's ON switch (engine/llm/residency/ollama_power.py) loads the model the way the start-up does; the
    names are read when called, so a test may replace them."""
    from engine.llm.residency import ollama_power

    ollama_power.WARM_UP = (lambda services: warm_up_model_name(services),
                            lambda services, name, evict=False: load_model(services, name, evict=evict))


_register_with_the_power_switch()
