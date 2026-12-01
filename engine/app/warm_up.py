"""
Engine start-up work that must not delay it, and residency guards for the background jobs.

At start-up, in the background:
  - MCP connectors are started (their tools appear as soon as they are ready);
  - the model list is read (the /api/show calls run together);
  - the embeddings of the tool descriptions are loaded from disk or computed once;
  - the location is looked up;
  - optionally (residency.warm_up_default_model) the default model is loaded with the
    context the first turn will need, so the first answer does not wait for the load.

The background jobs that use a model (conversation indexing, document refresh, learning
from feedback) run only when CarlEgid is idle and their model does not evict the loaded one.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Awaitable, Callable

from engine.agents.loop.agent_loop import required_context
from engine.llm.catalogue.model_router import AUTO_MODEL
from engine.core.service_views import ModelTools, SettingsView

if TYPE_CHECKING:
    from engine.app.container import EngineServices

logger = logging.getLogger(__name__)

# Typical size of the system prompt of a first turn (tokens), used to plan the warm-up context
TYPICAL_SYSTEM_PROMPT_TOKENS = 3500


def warm_up_model_name(services: SettingsView) -> str:
    """The model the first turn will most likely use: the personal conversation model when one is set (the owner's
    chats with his person go there: live 2026-11-06 17:07, qwen3.5:4b was warmed while every chat used qwen3.5:9b,
    and the first answer waited 14 s for the load), else the default model."""
    conversation = str(getattr(services.settings.router, "conversation_model", "") or "")
    if conversation and conversation != AUTO_MODEL:
        return conversation
    name = services.settings.ollama.default_model
    if name == AUTO_MODEL:
        name = services.settings.router.fast_model
    return name


async def warm_up_default_model(services: ModelTools) -> bool:
    """Loads the default model with the planned context. Never evicts another loaded model. True if loaded."""
    return await load_model(services, warm_up_model_name(services))


async def load_model(services: ModelTools, name: str, evict: bool = False) -> bool:
    """Loads `name` with the planned context (the ON switch passes the selected model). Without `evict` a model that
    would evict the one already loaded is skipped. True if loaded."""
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
    if corrected and corrected.get("num_ctx") != options["num_ctx"]:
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


ROUTES_WAIT_S = 10.0                    # a request never waits longer for the route walk (it then builds its own)


class RoutesWarmGate:
    """
    PERF1: a request that arrives while warm_routes walks the routes in its thread waits for the walk on the loop
    (awaiting, the loop free), instead of walking them itself on the loop's thread: there it built every router before
    its own and blocked on the lock of the one the thread was building (FastAPI's threading lock, held by the thread).
    The walk's end is an asyncio.Event on the app's state, made by background_startup (no event: nothing waits).
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            ready = getattr(getattr(scope.get("app"), "state", None), "routes_warm", None)
            if ready is not None and not ready.is_set():
                try:
                    await asyncio.wait_for(ready.wait(), ROUTES_WAIT_S)
                except asyncio.TimeoutError:
                    logger.warning("A request went on before the route walk ended (%.0f s)", ROUTES_WAIT_S)
        await self.app(scope, receive, send)


async def background_startup(services: "EngineServices", app=None) -> None:
    """Everything the engine prepares after it is already accepting requests."""
    routes_warm = asyncio.Event() if app is not None else None
    if app is not None:                     # before the first await: set before the server accepts a request
        app.state.routes_warm = routes_warm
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
            from engine.assistant.style.italian_words import available
            await asyncio.to_thread(available)          # the dictionary read once, never on the loop
        return ""

    async def _routes(application) -> str:
        try:
            if application is not None:
                await asyncio.to_thread(warm_routes, application)     # the first request never builds them on the loop
        finally:
            if routes_warm is not None:
                routes_warm.set()                                     # RoutesWarmGate: the waiting requests go on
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

    async def avatar_instance() -> str:
        from engine.integrations import avatar_photo
        return await avatar_photo.start(services.settings)   # CarlEgid's own AvaSynPer, when the photo is on

    async def aligned_voices() -> str:
        from engine.integrations import avatar_photo
        tts = getattr(services, "tts", None)
        if tts is not None and avatar_photo.visemes_on(services.settings):   # her lips: the Piper copies made ahead
            await asyncio.to_thread(tts.prepare_aligned)   # only starts its own low-priority thread
        return ""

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
        _guarded("Italian dictionary", italian_words()),
        _guarded("agent triggers", agent_triggers()),
        _guarded("API routes", _routes(app)),
        _guarded("fine-tuning runs", resumable_runs(services)),     # interrupted runs offered once, never restarted
        _guarded("AvaSynPer instance", avatar_instance()),
        _guarded("aligned Piper voices", aligned_voices()),
    )
    if getattr(getattr(services.settings, "performance", None), "gc_freeze", True):
        from engine.core.perf import freeze_heap
        await asyncio.to_thread(freeze_heap)


async def resumable_runs(services: "EngineServices") -> str:
    """The interrupted fine-tuning runs offered once (nothing with the "finetuning" feature off)."""
    import importlib

    from engine.core.features import active

    if "finetuning" not in active(services.settings):
        return "fine-tuning feature off"
    # imported in a thread: on the loop, reading its modules from a disk busy with the model's load stalled it 225 ms
    module = await asyncio.to_thread(importlib.import_module, "engine.domains.science.mlresearch.training.run_record")
    return await module.offer_resumable(services)


def idle_only(services: "EngineServices", model: str, job: Callable[[], Awaitable]) -> Callable[[], Awaitable[None]]:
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
