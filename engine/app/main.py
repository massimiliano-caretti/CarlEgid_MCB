"""
Entry point of the CarlEgid engine (FastAPI API).

Start:
    python -m engine.main          (the Python environment of requirements/engine.conda.yml)

The web interface is a separate application (interface/ folder) that talks
to the engine only through these HTTP APIs.
"""

from __future__ import annotations

import asyncio
import faulthandler
import inspect
import logging
import os
import signal
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from engine.agents.chat.runner import ChatRunner
from engine.api.errors import install_error_handlers
from engine.api.network_gate import InterfaceCorsMiddleware, NetworkGateMiddleware
from engine.integrations.browser_extension import BrowserExtensionCorsMiddleware
from engine.core.background_tasks import background as background_tasks
from engine.core.i18n import mark
from engine.core.logging_setup import configure_logging
from engine.core.platform.network import lan_ipv4_addresses
from engine.core.settings import get_settings, integration_options
from engine.core.platform.tls import ensure_certificate
from engine.security.auth import local_proof
from engine.integrations.mcp_bridge import McpBridge
from engine.llm.residency import quiet
from engine.assistant.scheduler.scheduler_service import SchedulerService
from engine.assistant.scheduler.task_store import TaskStore
from engine.app.container import EngineServices, build_services
from engine.core.service_views import EngineShutdown, ModelAccess

logger = logging.getLogger("carlegid")
# The database's write-ahead log is folded back and truncated at start and then once a day
DATABASE_CHECKPOINT_INTERVAL_S = 24 * 3600
# updates.notify (FEAT-2): the update check looks every 15 minutes (the first look 15 minutes after start) whether its
# daily check is due (engine/app/updates.py NOTICE_INTERVAL_S)
UPDATE_NOTICE_TICK_S = 900
# engines.selector (off by default): the engine calibration looks this often whether the GPU stayed free and something
# is left to measure (engine/llm/engines/calibration.py)
ENGINE_CALIBRATION_TICK_S = 120
# Shutdown (AR-18): each awaited stop step gets this long, then it is cancelled (with a short grace) and logged
SHUTDOWN_STEP_DEADLINE_S = 10.0
SHUTDOWN_CANCEL_GRACE_S = 1.0
BACKGROUND_TASKS_TIMEOUT_S = 5.0     # the tracked fire-and-forget tasks (engine/core/background_tasks.py), cancelled together


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    if data_dir is not None:
        from engine.core import accounts_folder            # the old folder name -> accounts/, first
        try:
            accounts_folder.migrate(data_dir)
        except Exception:                                  # never blocks the start: the old folder is still read
            logger.warning("The accounts folder rename failed", exc_info=True)
        from engine.core import persons                    # CarlEgid: no persons, the Entity lives in the data
        legacy = bool(getattr(getattr(settings, "storage", None), "legacy_persons", False))   # folder itself
        if not legacy:                                     # nothing of a person read, created or moved
            persons.configure(data_dir, legacy=False)
        else:                                              # the rollback: the legacy profiles, as before
            from engine.core import person_roles, stand_in_chats
            persons.configure(data_dir, person_roles.admin_account(settings.paths.database_file) or None, legacy=True)
            if getattr(settings.paths, "person_dir", None) is None:
                settings.paths.person_id = persons.MAIN
                stand_in_chats.adopt(data_dir, persons.MAIN)   # a new installation's first chats follow its owner
    services = build_services(settings)
    app.state.services = services
    quiet.watch(getattr(getattr(settings, "engines", None), "quiet_lock_files", None) or ())
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    if gpu is not None and hasattr(gpu, "bind"):           # the helper workers' threads reach the GPU coordination
        gpu.bind(asyncio.get_running_loop())
    chat_runner: ChatRunner | None = None
    startup: asyncio.Task | None = None
    # Everything started from here on is stopped by shutdown_services even when a later start-up step raises (AR-18)
    try:
        from engine.core.perf import PHASES, LoopLagMonitor                   # measuring the engine itself (I217 M0)
        from engine.core.settings import PerformanceSettings
        performance = getattr(settings, "performance", None) or PerformanceSettings()
        PHASES.enabled = bool(performance.phase_timings)
        app.state.loop_lag = LoopLagMonitor(performance.loop_lag_ms)
        app.state.loop_lag.start()
        from engine.integrations.openai_api_key import migrate_api_key       # the /v1 key out of settings.yaml, once
        try:
            migrate_api_key(settings)
        except Exception:                                                      # never blocks the start: the key still works
            logger.warning("The OpenAI API key migration failed", exc_info=True)
        chat_runner = app.state.chat_runner = ChatRunner(services)
        services.scheduler = SchedulerService(services, TaskStore(services.database))
        services.scheduler.attach_runner(chat_runner)
        services.scheduler.tasks.on_notify = services.push.schedule_send     # every notification also goes to subscribed devices
        from engine.agents.runs.turn_journal import recover_interrupted_work      # crash-safe resume: work cut by a crash/stop
        recovered = recover_interrupted_work(services, chat_runner.journal)
        from engine.agents.runs import auto_resume                            # a message cut by the stop: answered
        app.state.auto_resume = auto_resume.schedule(services, chat_runner, recovered)
        register_system_jobs(services)
        services.scheduler.start()
        # Remote chat channels (Telegram, Discord, Matrix, Signal, email): opt-in, outgoing connections only
        from engine.integrations.channels.manager import ChannelManager
        services.channels = ChannelManager(services, chat_runner)
        services.telegram = services.channels.get("telegram")
        await services.channels.start_all()
        from engine.integrations.mcp_project import connector_configs     # + approved projects' .mcp.json servers
        services.mcp = McpBridge(connector_configs(services), oauth=services.mcp_oauth,
                                 options=integration_options(services.settings, "mcp_bridge"),
                                 cache_path=services.settings.paths.data_dir / "mcp" / "tools_cache.json")
        # MCP connectors, model list, tool embeddings and model warm-up: in the background (the engine answers at once)
        from engine.app.warm_up import background_startup
        startup = asyncio.create_task(background_startup(services, app))
        yield
    finally:
        await shutdown_services(services, chat_runner, startup)
        if getattr(app.state, "loop_lag", None) is not None:
            await app.state.loop_lag.stop()


async def shutdown_services(services: EngineShutdown, chat_runner: ChatRunner | None,
                            startup: asyncio.Task | None = None) -> None:
    """
    Stops everything in order. Every step runs even when an earlier one fails or hangs (the failure is logged; an
    awaited step gets SHUTDOWN_STEP_DEADLINE_S, then it is cancelled and the next step runs): one component that
    cannot stop must never leave the memory files unwritten or the database open. A component that was never
    started (a start-up step raised before it) is skipped.
    """
    async def step(name: str, action) -> None:
        if action is None:
            return
        try:
            result = action()
            if not inspect.isawaitable(result):
                return
            task = asyncio.ensure_future(result)
            done, _ = await asyncio.wait({task}, timeout=SHUTDOWN_STEP_DEADLINE_S)
            if not done:
                task.cancel()
                await asyncio.wait({task}, timeout=SHUTDOWN_CANCEL_GRACE_S)
                logger.error("Shutdown: %s did not finish within %.0f s (cancelled; continuing with the next steps)",
                             name, SHUTDOWN_STEP_DEADLINE_S)
                return
            task.result()
        except Exception:
            logger.exception("Shutdown: %s failed (continuing with the next steps)", name)

    def method(owner, name: str):
        return getattr(owner, name, None) if owner is not None else None

    if startup is not None and not startup.done():
        startup.cancel()
        await asyncio.wait({startup}, timeout=5)
    await step("scheduler", method(services.scheduler, "stop"))

    from engine.core.features import active as active_features
    await step("chat channels", method(getattr(services, "channels", None), "stop_all"))
    # Turns first (marked interrupted, resumable at the next start), while their tools are still alive
    await step("chat turns", method(chat_runner, "shutdown"))
    # Fire-and-forget tasks (push sends, the saved-voice worker's idle stop): cancelled and awaited
    await step("background tasks", lambda: background_tasks.cancel_all(BACKGROUND_TASKS_TIMEOUT_S))
    await step("Garmin live session", method(getattr(services, "garmin_live", None), "stop"))
    await step("Python kernels", method(services.kernels, "shutdown"))
    if (notebook_kernels := sys.modules.get("engine.tools.code.notebook_kernel")) is not None:
        await step("CodiCEBook kernels", notebook_kernels.shutdown_all)        # loaded only once a notebook ran

    async def stop_julia() -> None:
        from engine.domains.computing.julia.session import shutdown_all
        await shutdown_all()                    # persistent Julia sessions of the chats (engine/domains/computing/julia)

    if "coding" in active_features(getattr(services, "settings", None)):   # no coding tools: no Julia session
        await step("Julia sessions", stop_julia)
    await step("terminals", method(services.shells, "shutdown"))

    async def stop_session_containers() -> None:
        from engine.sandbox.session.lifecycle import close_all
        await close_all()                       # the coding sessions' containers (none outlives the engine)

    await step("session containers", stop_session_containers)
    if (remote_jobs := sys.modules.get("engine.coding.remote.background")) is not None:
        await step("remote background processes", remote_jobs.stop_all)     # started over SSH by this engine (PC-3.3)
    await step("browser sessions", method(services.browsers, "shutdown"))     # browser agent sessions (engine/integrations/browser)

    async def stop_language_servers() -> None:
        from engine.coding.lsp import shutdown_all
        await shutdown_all()                    # language servers started by code_navigation / refactor

    await step("language servers", stop_language_servers)
    await step("MCP connectors", method(services.mcp, "stop"))
    await step("ComfyUI", method(services.comfy_server, "stop"))

    async def stop_avatar() -> None:
        from engine.integrations.avatar_instance import INSTANCE
        await INSTANCE.stop()                   # CarlEgid's own avatar instance (only if this engine started it)

    await step("Avatar instance", stop_avatar)
    await step("colibrì / vLLM", method(getattr(services, "engines", None), "shutdown"))   # only those CarlEgid started
    await step("llama.cpp server", method(services.llamacpp, "shutdown"))  # optional llama.cpp server (only if CarlEgid started one)
    await step("reranker server", method(getattr(services, "knowledge", None), "shutdown_reranker"))   # if started

    def stop_helper_workers() -> None:
        """The Parakeet, Granite-Docling, claim NLI, PostgreSQL vector store and repository index scan helpers, when
        one was started: ended with a request in progress too (a page on the CPU takes minutes), so the thread waiting
        for the answer returns and no helper works on after the engine. Nothing is imported for a worker never used."""
        import sys
        end = method(getattr(services, "stt", None), "shutdown_parakeet")
        if end is not None:
            end()
        for name in ("knowledge.granite_docling", "knowledge.claim_nli", "knowledge.vector_stores.pgvector_store",
                     "coding.repo_index.scan_pool"):
            if (workers := sys.modules.get(f"engine.{name}")) is not None:
                workers.stop_workers()

    await step("helper workers", stop_helper_workers)
    await step("steering worker", method(services.steering, "shutdown"))   # optional steering worker (only if a steered model was used)
    await step("Ollama client", method(services.ollama, "aclose"))            # pooled HTTP connections to Ollama
    await step("memory files", method(services.long_term_memory, "flush_mirror"))   # files still waiting for their debounced write
    await step("database", method(services.database, "close"))


def engine_calibration_wanted(services: ModelAccess) -> bool:
    """The "Engine calibration" job: engines.calibration on and either engines.selector on, or llamacpp.draft_rule on
    with a llamacpp.local_models entry that declares a draft (owner's decision, 2026-12-09: the default n-gram
    speculation alone never starts a GPU measure; the same test as calibration_drafters.wanted, without its import)."""
    engines = getattr(services.settings, "engines", None)
    if not bool(getattr(engines, "calibration", True)):
        return False
    if bool(getattr(engines, "selector", False)):
        return True
    backend = getattr(services, "llamacpp", None)
    return bool(getattr(services.settings.llamacpp, "draft_rule", False)) and backend is not None \
        and bool(backend.explicit_drafts())


def register_system_jobs(services: EngineServices) -> None:
    """Maintenance jobs run in the background by the scheduler (the interface shows and translates their names)."""
    from engine.core.features import active as active_features
    running = active_features(getattr(services, "settings", None))
    on = running.__contains__                          # the jobs of the features the profile runs (I217 M2)

    async def backup_if_due() -> None:
        if services.backups.is_due():
            await asyncio.to_thread(services.backups.create_backup)

    services.scheduler.add_system_job(mark("Daily backup"), 3600, backup_if_due, run_soon=True)

    async def checkpoint_database() -> None:
        await asyncio.to_thread(services.database.checkpoint)

    services.scheduler.add_system_job(mark("Database checkpoint"), DATABASE_CHECKPOINT_INTERVAL_S, checkpoint_database,
                                      run_soon=True)

    update_notice: list = []                         # the NoticeCheck, made at the first look with the setting on

    async def check_updates_if_due() -> None:
        # updates.notify (off by default): GitHub asked at most once a day, off the event loop; off = nothing read or
        # imported (engine/app/updates.py stays out of the start)
        if getattr(getattr(services.settings, "updates", None), "notify", False) is not True:
            return
        from engine.app import updates

        if not update_notice:
            update_notice.append(updates.NoticeCheck(services.settings))
        await asyncio.to_thread(update_notice[0].run_if_due)

    services.scheduler.add_system_job(mark("Update check"), UPDATE_NOTICE_TICK_S, check_updates_if_due)

    def engine_calibration_on() -> bool:
        return engine_calibration_wanted(services)

    async def calibrate_engines() -> None:
        # engines.selector (off by default) + engines.calibration: while the GPU stays free, the engines of the same
        # weights measured and a faster one proposed (engine/llm/engines/calibration.py); llamacpp.draft_rule: the
        # drafters measured with and without them per kind of turn (calibration_drafters.py; selector off: only a
        # local model's declared draft); switched off: returns at once
        if not engine_calibration_on():
            return
        from engine.llm.engines.calibration import calibrator_of

        logger.debug("Engine calibration: %s", await calibrator_of(services).tick())

    if engine_calibration_on():                        # off (the default): no job, nothing imported (as Garmin's)
        services.scheduler.add_system_job(mark("Engine calibration"), ENGINE_CALIBRATION_TICK_S, calibrate_engines)
    from engine.app.warm_up import idle_only, security_checks          # SR26-22 / 37: daily, off the event loop
    services.scheduler.add_system_job(mark("Security checks"), 24 * 3600, security_checks(services))
    if getattr(getattr(services.settings, "engines", None), "page_cache_warm", False):   # RT-5, off: nothing imported
        from engine.llm.engines.page_cache_warm import start
        start(services)                                # the idle loop keeping the cold-loaded GGUFs in the page cache

    from engine.maintenance.embedding_migration import migrate_embeddings_if_needed
    services.scheduler.start_background_job(
        mark("Embedding migration"), "system", None, lambda progress: migrate_embeddings_if_needed(services, progress),
    )

    async def refresh_knowledge() -> None:
        # Folders with sync on and older than their interval (knowledge_sources.refresh_hours, default 6 h)
        for source in services.knowledge.due_sources():
            await services.knowledge.index_source(source["id"])

    # Jobs that use a model run only when idle and without evicting the loaded model (engine/llm/residency/residency.py)
    embedding_model = services.settings.memory.embedding_model
    if services.knowledge is not None:                 # a profile without documents: no index to keep fresh
        services.scheduler.add_system_job(mark("Document index refresh"), 3600,
                                          idle_only(services, embedding_model, refresh_knowledge))

    async def upgrade_knowledge() -> None:
        # Files indexed by an older index format (e.g. without contextual headers): re-embedded while idle, resumable
        await services.knowledge.upgrade_outdated()

    if services.knowledge is not None:
        services.scheduler.add_system_job(mark("Document index upgrade"), 1800,
                                          idle_only(services, embedding_model, upgrade_knowledge), run_soon=True)

    # Garmin watch plugged in over USB: its new FIT files imported by themselves (garmin.usb_auto_import, off)
    if on("agents"):
        from engine.domains.everyday.garmin.auto_import import register as register_garmin_import
        register_garmin_import(services)

    if getattr(services.settings.interface, "notebook_kernel", False):      # CodiCEBook's machine kernels
        async def close_idle_notebook_kernels() -> None:
            if (kernels := sys.modules.get("engine.tools.code.notebook_kernel")) is not None:
                await kernels.close_idle()

        services.scheduler.add_system_job(mark("Close idle CodiCEBook kernels"), 60, close_idle_notebook_kernels)

    if on("coding"):                                   # the code tools' sessions (run_python, Julia, terminals)
        services.scheduler.add_system_job(mark("Close idle Python sessions"), 300, services.kernels.close_idle)
        if (services.settings.integrations.get("openai_api") or {}).get("python_sessions") is True:   # A63-10, off: no job
            from engine.api.compat.python_session_store import sweep as expire_api_sessions

            async def expire_api_python_sessions() -> None:
                await expire_api_sessions(services)

            services.scheduler.add_system_job(mark("Expire API Python sessions"), 60, expire_api_python_sessions)
        from engine.domains.computing.julia.session import idle_seconds as julia_idle_s
        from engine.domains.computing.julia.session import manager as julia_sessions

        async def close_idle_julia() -> None:
            await julia_sessions().close_idle(julia_idle_s(services.settings))

        services.scheduler.add_system_job(mark("Close idle Julia sessions"), 300, close_idle_julia)
        services.scheduler.add_system_job(mark("Close idle terminals"), 300, services.shells.close_idle)
        # sandbox.session_container (off by default): the containers a previous run left go, the idle ones stop
        from engine.sandbox.session.lifecycle import IDLE_TICK_S, system_job as session_container_job
        if (containers_job := session_container_job(services.settings)) is not None:
            services.scheduler.add_system_job(mark("Session containers"), IDLE_TICK_S, containers_job, run_soon=True)
    if on("browser"):
        services.browsers.idle_timeout_s = float(services.settings.browser_agent.idle_timeout_s)
        services.user_browser.sessions.idle_timeout_s = services.browsers.idle_timeout_s

        async def close_idle_browsers() -> None:
            await services.browsers.close_idle()
            await services.user_browser.sessions.close_idle()      # CarlEgid stops using the tab; the tab stays open

        services.scheduler.add_system_job(mark("Close idle browser sessions"), 60, close_idle_browsers)

    async def clean_arena_worktrees() -> None:
        """Isolated copies left by an engine that stopped halfway, and Arena records older than two weeks (a project's
        integrated patch stays as long as its project: engine/agents/projects/integration.py)."""
        if services.arenas and services.worktrees:
            from engine.agents.projects.integration import kept_records

            services.arenas.mark_interrupted(running=services.worktrees.active_groups)
            services.arenas.remove_old(keep=kept_records(services.database))
            await services.worktrees.cleanup_stale()

    if on("coding"):
        services.scheduler.add_system_job(mark("Arena worktree cleanup"), 3600, clean_arena_worktrees, run_soon=True)
    if getattr(services.settings.agent, "project_long_runs", False) is True:    # A63-01, off: no job
        from engine.agents.projects.long_run_resume import resume_interrupted

        async def resume_long_runs() -> None:
            await resume_interrupted(services, services.scheduler.runner)

        services.scheduler.add_system_job(mark("Resume long project runs"), 60, resume_long_runs)
    # Already existing chats become searchable a little at a time (48 exchanges every 10 minutes)
    if on("memory") and services.recall is not None:
        services.scheduler.add_system_job(mark("Conversation indexing"), 600,
                                          idle_only(services, embedding_model, services.recall.index_pending))

    async def describe_chats() -> None:
        """Chat archive: topics + one-line summary of the changed chats (keywords at once, the model when idle)."""
        if services.chat_topics is None:
            return
        residency = services.residency
        await services.chat_topics.refresh(use_model=not quiet.active() and (residency is None or residency.is_idle()))

    services.scheduler.add_system_job(mark("Chat topics for the archive"), 300, describe_chats, run_soon=True)

    async def remove_old_temporary_chats() -> None:
        """Temporary chats are not kept: abandoned ones go with their rows and TEMPORARY_CHAT folder (removal.py)."""
        from engine.api.chat_deletion import sweep_temporary
        await sweep_temporary(services, float(getattr(services.settings.server, "temporary_chat_hours", 24) or 24))

    services.scheduler.add_system_job(mark("Temporary chat cleanup"), 3600, remove_old_temporary_chats, run_soon=True)

    # Deletion guard: snapshots left by a crash are CarlEgid's own; approved deletes leave the trash after trash_days
    from engine.security.guards.deletion_net import clean_stale
    from engine.storage.trash import Trash
    if not services.settings.safety.deletion_guard:
        logger.warning("safety.deletion_guard is OFF in the configuration: CarlEgid may delete user files without "
                       "an explicit confirmation (turned off by the owner in config/settings.yaml)")
    clean_stale(services)

    async def trash_retention() -> None:
        await asyncio.to_thread(Trash.for_services(services).purge_expired)

    services.scheduler.add_system_job(mark("Trash retention"), 24 * 3600, trash_retention, run_soon=True)

    from engine.memory.feedback_learner import FeedbackLearner

    async def learn_from_feedback() -> None:
        """Waits for idle; then the learning model if it fits next to the loaded one, otherwise the loaded model."""
        aux = services.settings.ollama.title_model
        if services.residency is None:
            await FeedbackLearner(services, aux).learn_all()
            return
        await services.residency.run_aux(aux, lambda choice: FeedbackLearner(services, choice.model).learn_all(),
                                         max_wait_s=12 * 3600)

    if on("memory"):
        services.scheduler.add_system_job(mark("Learning from feedback"), 24 * 3600, learn_from_feedback)

    # "Process this folder tonight": batch jobs run only in their idle window and while CarlEgid is idle
    if on("automations"):
        from engine.assistant.scheduler.batch_jobs import BatchJobRunner
        services.batch_jobs = BatchJobRunner(services)
        services.scheduler.add_system_job(mark("Nightly batch jobs"), services.settings.batch_jobs.check_interval_s,
                                          services.batch_jobs.tick)

    # /v1 batches left by a stop go on, the API's webhook events due are sent (A63-07: no job while both are off)
    if on("api"):
        from engine.api.compat import batch_worker
        if batch_worker.wanted(services.settings):
            services.scheduler.add_system_job(mark("API batches and events"), 30,
                                              lambda: batch_worker.system_tick(services), run_soon=True)

    # "To do for you": the owner's pending commands seeded once; due items reminded at most once a day each
    from engine.memory.user_actions import seed_owner_actions, send_due_reminders
    try:
        seed_owner_actions(services)
    except Exception as exc:                       # a help: never blocks the start
        logger.warning("To-do seed not applied: %s", exc)

    async def remind_user_actions() -> None:
        await send_due_reminders(services)

    services.scheduler.add_system_job(mark("To-do reminders"), 3600, remind_user_actions, run_soon=True)

    # Morning briefing, "Picking up where you left off" (memory.briefing_pick_up): cards rebuilt while idle, no model
    from engine.assistant.personal.pick_up import refresh_all as refresh_pick_up

    async def refresh_pick_up_cards() -> None:
        await refresh_pick_up(services)

    if on("automations"):
        services.scheduler.add_system_job(mark("Briefing cards"), 1800, refresh_pick_up_cards)

    # Presence agent (engine/domains/everyday/presence/proactive.py): proactive messages in pauses and the consolidation of past diaries
    # while idle, no model; returns at once while presence.proactive and presence.diary are off
    if on("agents"):
        from engine.domains.everyday.presence.proactive import TICK_S as PRESENCE_TICK_S, tick as presence_tick

        async def presence_job() -> None:
            await presence_tick(services)

        services.scheduler.add_system_job(mark("Presence"), PRESENCE_TICK_S, presence_job)

    # Pull request reviews (integrations.forge_watch, off by default): new PRs of the watched repositories reviewed
    # while idle as drafts; the job returns at once while the setting is off
    if on("coding"):
        from engine.integrations.forge.watcher import TICK_INTERVAL_S, forge_watcher
        services.scheduler.add_system_job(mark("Pull request reviews"), TICK_INTERVAL_S, forge_watcher(services).tick)
        # The @carlegid bot (agent.forge_bot, off by default): mentions on the watched repositories become drafts
        from engine.integrations.forge.bot import TICK_INTERVAL_S as BOT_TICK_S, forge_bot
        services.scheduler.add_system_job(mark("@carlegid bot"), BOT_TICK_S, forge_bot(services).tick)
        # The deep review at night (agent.deep_review, off by default: no job then; RG-7)
        if getattr(services.settings.agent, "deep_review", False) is True:
            from engine.assistant.scheduler.deep_review import TICK_INTERVAL_S as DEEP_TICK_S, tick as deep_review_tick
            services.scheduler.add_system_job(mark("Deep review"), DEEP_TICK_S, lambda: deep_review_tick(services))


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="CarlEgid engine", version="1.0", lifespan=lifespan)
    port = settings.server.interface_port
    lan_access = settings.server.lan_access
    # Extra names of this computer (e.g. a local DNS name used on the network), besides its addresses and host name
    extra_names = tuple(getattr(settings.server, "allowed_hosts", None) or ())
    from engine.core.platform.network import configure_vpn_access
    configure_vpn_access(getattr(settings.server, "vpn_access", True))     # peers of a private VPN (they still sign in)
    extension_origins = (settings.integrations.get("browser_extension") or {}).get("allowed_origins") or []
    _add_v1_monitor(app, settings)                 # innermost: it sees the status the error handlers gave
    from engine.llm.speeds import inference_metrics
    inference_metrics.reset()                      # a fresh application: its own live metrics (the Metrics page)
    app.state.local_proof = local_proof.LocalProof.from_settings(settings)   # SEC-16b: "this computer" proves it
    # First the network gate (Host / Origin / who is asking), then CORS (added last = outermost: refusals have it too)
    app.add_middleware(NetworkGateMiddleware, interface_port=port, lan_access=lan_access,
                       extension_origin=BrowserExtensionCorsMiddleware(None, extension_origins).allows,
                       extra_host_names=extra_names, local_proof=app.state.local_proof,
                       trusted_proxies=tuple(getattr(settings.server, "trusted_proxy", None) or ())
                       + (("127.0.0.1/32", "::1/128") if getattr(settings.server, "single_address", False) else ()))
    # The interface is opened at an address of this computer (on the network e.g. https://192.168.1.10:8781)
    app.add_middleware(InterfaceCorsMiddleware, interface_port=port, lan_access=lan_access, extra_host_names=extra_names)
    # Browser extension: its origins are allowed on /api/browser/ only (outermost, before the CORS of the interface)
    app.add_middleware(BrowserExtensionCorsMiddleware, allowed_origins=extension_origins)
    # The artifacts origin (server.artifacts_port): outermost, its socket serves the artifact pages and nothing else
    from engine.api.artifacts_origin import ArtifactsOriginMiddleware, artifacts_port
    app.add_middleware(ArtifactsOriginMiddleware, artifacts_port=artifacts_port(settings.server))
    # One error body (engine/api/errors.py): "detail" as before (a msg() detail also carries template and parameters,
    # so the interface can translate it) and "error": {"code", "message"}
    install_error_handlers(app)
    # Ogg Vorbis / Opus get the AI-generated mark without mutagen (the storage layer cannot import formats)
    from engine.formats.audio.ogg import edit_comment_fields
    from engine.storage.ai_mark import add_ogg_writer
    add_ogg_writer(edit_comment_fields)

    # The routers of the active features (features.profile; engine/app/features.py), in their registration order
    from engine.app.features import include_routers
    include_routers(app, settings)
    return app


def _add_v1_monitor(app: FastAPI, settings) -> None:
    """The API monitor's probe on /v1 (UNS-21, engine/api/compat/monitor_middleware.py) when the API feature runs;
    its log (integrations.openai_api.monitor_size, 0 = off) is app.state.v1_monitor."""
    from engine.app.features import active

    if "api" not in active(settings):
        return
    from engine.api.compat import monitor
    from engine.api.compat.monitor_middleware import V1MonitorMiddleware

    app.state.v1_monitor = monitor.reset(monitor.configured_size(settings))
    app.add_middleware(V1MonitorMiddleware, log=app.state.v1_monitor)


_CRASH_FILE = None                                     # kept open: a native crash can still write to it


def _crash_report(settings) -> None:
    """A native crash (segmentation fault, abort, bus error) writes every thread's stack to <data>/logs/
    engine_crash.log: the engine stopped twice with no line in engine.log (23/11 07:33, 24/11 06:57)."""
    global _CRASH_FILE
    try:
        folder = Path(settings.paths.data_dir) / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        _CRASH_FILE = open(folder / "engine_crash.log", "a", encoding="utf-8")   # noqa: SIM115 - lives as long as the process
        _CRASH_FILE.write(f"--- engine started {time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()}\n")
        _CRASH_FILE.flush()
        faulthandler.enable(file=_CRASH_FILE, all_threads=True)
    except (OSError, AttributeError, TypeError) as exc:   # diagnostics only: never stops the start
        logging.getLogger(__name__).warning("Crash report not set up: %s", exc)


def main() -> None:
    configure_logging()
    # Diagnostics: "kill -USR1 <pid>" writes the stack of every thread to the log (useful when the engine hangs)
    if hasattr(signal, "SIGUSR1"):                     # POSIX only (Windows has no SIGUSR1)
        faulthandler.register(signal.SIGUSR1, all_threads=True)
    settings = get_settings()
    _crash_report(settings)
    from engine.app import run_marker                  # the previous engine's unclean end, said in this log
    data_dir = getattr(getattr(settings, "paths", None), "data_dir", None)
    marker = run_marker.begin(data_dir) if data_dir else None
    if marker is not None:
        marker.end_on_sigterm()                        # a stop (SIGTERM) is a clean end too (run_marker.py)
    try:
        _serve(settings)
    finally:                                           # a native crash, a SIGKILL or a power cut never get here
        if marker is not None:
            marker.end()


def _serve(settings) -> None:
    server = settings.server
    tls = {}
    if server.tls_enabled:
        certificate, key = ensure_certificate(settings.paths.data_dir, bool(getattr(server, "tls_local_authority", True)))
        tls = {"ssl_certfile": str(certificate), "ssl_keyfile": str(key)}
    if server.lan_access:
        logger.info("Multi-user on the local network active: %s", ", ".join(lan_ipv4_addresses()) or "no address")
    local_proof.at_start(settings)          # SEC-16b: the key of the local programs, made at the first start
    # proxy_headers=False: uvicorn would otherwise trust X-Forwarded-For from 127.0.0.1 by itself; the network gate
    # decides with server.trusted_proxy (engine/security/auth/access_policy.py forwarded_client)
    # Two sockets, one server: the engine's port and the artifacts origin (engine/app/listeners.py)
    from engine.app.listeners import serve
    serve(create_app(), server.bind_host, server.engine_port, int(getattr(server, "artifacts_port", 0) or 0),
          log_level="warning", proxy_headers=False, **tls)


if __name__ == "__main__":
    main()
