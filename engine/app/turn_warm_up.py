"""
The first chat turn after a start as fast as the next ones (TODO_LIST L2.2, performance.warm_turn_path, on).

Measured offline (bench/latency/engine_overhead.py: the real ChatRunner, a scripted model that answers at once), the
first turn after a start took 270-780 ms against 30-90 ms for the next ones, and held the event loop 130-270 ms at a
time while it loaded what nothing had loaded before:
  - the engine modules of the turn path (about 140 for a chat turn, 140 more for a coding turn), imported on the loop
    thread the first time a phase reached them (the Agent Gate, the final checks, the coding verification...);
  - the interface catalogs (engine/core/i18n.py: interface/i18n/<code>.json, about 700 KB each) that the cue phrases
    read in every language (self_claim_words) at the end of the first answer;
  - the domain agents' manifests (engine/domains/framework/manifests.py: a glob of every agent's folder), which the
    custom-agent offer reads at the first tool selection even with the domain agents off.
warm() loads the same things in a thread of the background start-up (engine/app/warm_up.py), before the heap is
frozen: a turn then finds them loaded and does exactly what it did before. The modules of the coding turn are imported
only when the coding feature runs; with a profile other than full or coding nothing is imported here (a minimal engine
loads only what its turns ask for). A name no longer in the engine is skipped. The lists are what the turns import
with the shipped settings, in import order: refresh them with `python bench/latency/turn_modules.py` when the turn
path changes (tests/unit/app/test_turn_warm_up.py checks that every name still imports).
"""

from __future__ import annotations

import importlib
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

# 142 modules: a light chat turn
CHAT_TURN_MODULES: tuple[str, ...] = (
    "engine.agents.strategy.effort_names", "engine.llm.residency.chat_priority", "engine.llm.residency.cpu_lane",
    "engine.llm.residency.beside_lane", "engine.llm.catalogue.model_queue", "engine.agents.delegation.run_records",
    "engine.agents.strategy.harness_choice", "engine.coding.workspace.hook_events",
    "engine.coding.workspace.copy_setup", "engine.coding.workspace.claude_hooks",
    "engine.integrations.mcp_duplicates", "engine.domains.framework.manifests",
    "engine.domains.framework.gate_certainty", "engine.domains.framework.offer_order",
    "engine.domains.framework.agent_gate", "engine.agents.loop.harness_delegation",
    "engine.domains.framework.gate_learning", "engine.domains.framework.checks", "engine.domains.everyday.presence",
    "engine.domains.everyday.presence.cue_words", "engine.domains.everyday.presence.register",
    "engine.domains.everyday.presence.tone", "engine.domains.everyday.presence.person_reading",
    "engine.domains.everyday.presence.emotion_causes", "engine.domains.everyday.presence.irony_words",
    "engine.domains.everyday.presence.pragmatics", "engine.domains.everyday.presence.irony_context",
    "engine.domains.everyday.presence.here_now", "engine.memory.correction_learner.early",
    "engine.agents.intent.stray_words", "engine.agents.intent.resolve", "engine.agents.intent.stray_message",
    "engine.agents.intent.stray_context", "engine.agents.intent.stray_notes", "engine.agents.intent.stray_turn",
    "engine.agents.custom.file_commands", "engine.agents.custom.slash_invocation",
    "engine.assistant.style.name_use", "engine.agents.tool_choice.tool_fit",
    "engine.coding.analysis.failing_test_reproduced", "engine.agents.modes.debug_mode.detection",
    "engine.agents.modes.debug_mode.protocol", "engine.agents.modes.debug_mode.sessions",
    "engine.agents.modes.debug_mode", "engine.coding.turn.task_ledger", "engine.agents.loop.task_ledger_hooks",
    "engine.agents.loop.impasse_hooks", "engine.coding.assist.model_profile", "engine.coding.assist.self_review",
    "engine.coding.assist.missing_api", "engine.coding.assist.loop_hooks", "engine.coding.strategies.probe_scripts",
    "engine.agents.loop.finish_rules", "engine.agents.loop.narration_repeats", "engine.tools.code.test_rerun_cache",
    "engine.coding.strategies.procedure_gates", "engine.agents.workflows", "engine.agents.workflows.ultra",
    "engine.agents.intent.clarify", "engine.agents.strategy.architect_editor",
    "engine.agents.strategy.expert_call.config", "engine.agents.strategy.expert_call.payload",
    "engine.agents.strategy.expert_call.session", "engine.agents.strategy.expert_call.turn",
    "engine.agents.strategy.expert_call", "engine.agents.loop.echo_guard", "engine.agents.loop.offer_assent",
    "engine.agents.loop.harness_announced", "engine.agents.loop.delivery_check",
    "engine.agents.loop.harness_search", "engine.llm.residency.ollama_clients",
    "engine.llm.residency.external_turns", "engine.agents.loop.edit_blocks", "engine.llm.catalogue.edit_stats",
    "engine.coding.assist.edit_format", "engine.agents.runs.prefix_memory", "engine.agents.loop.answer_rewrite",
    "engine.agents.loop.date_check", "engine.llm.residency.slow_mode", "engine.agents.loop.claim_rewrite",
    "engine.agents.loop.edit_claims", "engine.agents.loop.single_reply", "engine.agents.loop.capability_check",
    "engine.agents.loop.final_rewrites", "engine.agents.loop.harness_show", "engine.agents.loop.results_asked",
    "engine.agents.loop.closing_promise", "engine.agents.loop.live_data_check",
    "engine.assistant.language.self_claim_words", "engine.memory.answer_names",
    "engine.assistant.style.self_addressee", "engine.assistant.style.gender_agreement",
    "engine.assistant.style.self_gender", "engine.agents.review.present_world", "engine.agents.loop.program_run",
    "engine.agents.loop.visual_words", "engine.agents.loop.visual_claims", "engine.assistant.style.sentence_cut",
    "engine.agents.loop.value_check", "engine.agents.loop.self_numbers", "engine.agents.loop.owner_state_check",
    "engine.agents.loop.uncertain_place", "engine.agents.loop.trip_over", "engine.agents.loop.acronym_check",
    "engine.agents.loop.source_check", "engine.agents.loop.citation_check", "engine.agents.loop.named_methods",
    "engine.agents.loop.named_method_check", "engine.agents.loop.coding_language",
    "engine.agents.loop.reading_line", "engine.agents.loop.answer_gates", "engine.agents.loop.art_kind",
    "engine.agents.loop.deflection", "engine.agents.loop.formal_you", "engine.agents.loop.grammar_slips",
    "engine.agents.loop.kin_names", "engine.agents.loop.multi_part", "engine.agents.loop.music_asked",
    "engine.agents.loop.non_words", "engine.agents.loop.own_deeds", "engine.agents.loop.own_name",
    "engine.agents.loop.owner_echo", "engine.agents.loop.person_swap", "engine.agents.loop.personal_table",
    "engine.agents.loop.rewrite_fidelity", "engine.agents.loop.stale_topic", "engine.agents.loop.stray_english",
    "engine.assistant.corrections.languages.phrases", "engine.assistant.style.address_slips",
    "engine.assistant.style.speech_slips", "engine.agents.loop.failure_report", "engine.agents.loop.claim_words",
    "engine.agents.loop.past_claims", "engine.agents.loop.claim_evidence", "engine.agents.loop.self_correction",
    "engine.agents.loop.help_line",
    "engine.agents.loop.finish_notes", "engine.memory.label_meanings",
    "engine.agents.intent.written_for.standing", "engine.agents.loop.written_for_line",
    "engine.domains.everyday.presence.proactive",
    "engine.domains.everyday.presence.reflection", "engine.domains.everyday.presence.diary",
    "engine.agents.delegation.offers", "engine.llm.catalogue.model_tasks", "engine.agents.runs.solution_cost",
)

# 100 modules: what a coding turn on a project adds
CODING_TURN_MODULES: tuple[str, ...] = (
    "engine.coding.verification.adapters", "engine.coding.verification.adapters.common",
    "engine.coding.verification.adapters.discovery", "engine.coding.verification.adapters.detection",
    "engine.coding.verification.adapters.commands", "engine.coding.verification.adapters.results",
    "engine.coding.verification.adapters.selection", "engine.coding.verification.build_adapters",
    "engine.coding.verification.frameworks.cargo", "engine.coding.verification.frameworks.common",
    "engine.coding.verification.frameworks.detection", "engine.coding.verification.frameworks.parse",
    "engine.coding.verification.frameworks.plan", "engine.coding.verification.frameworks",
    "engine.coding.knowledge.instruction_lint", "engine.coding.language_packs.julia",
    "engine.coding.language_packs.python", "engine.coding.language_packs.pack_kit",
    "engine.coding.language_packs.javascript", "engine.coding.language_packs.sql",
    "engine.coding.language_packs.jvm", "engine.coding.language_packs.cfamily",
    "engine.coding.language_packs.dotnet", "engine.coding.language_packs.go", "engine.coding.language_packs.rust",
    "engine.coding.language_packs.php", "engine.coding.language_packs.ruby", "engine.coding.language_packs.shell",
    "engine.coding.language_packs.dart", "engine.coding.language_packs.r", "engine.coding.language_packs.census",
    "engine.coding.workspace.environment.facts", "engine.coding.workspace.environment.ecosystems",
    "engine.coding.workspace.environment.collection", "engine.coding.workspace.environment.versions",
    "engine.coding.workspace.environment", "engine.tools.code.python_shims", "engine.coding.verification.impact",
    "engine.coding.verification.acceptance", "engine.coding.verification.history",
    "engine.coding.verification.failure_classes", "engine.coding.verification.redgreen",
    "engine.coding.verification.security.common", "engine.coding.verification.security.dependencies",
    "engine.coding.verification.check_status", "engine.coding.verification.security.licenses",
    "engine.coding.verification.security.sast", "engine.coding.verification.security.vulnerabilities",
    "engine.coding.verification.security.outcome", "engine.coding.verification.security.gate",
    "engine.coding.verification.security.sbom", "engine.coding.verification.security_gate",
    "engine.coding.verification.static_parsers", "engine.coding.verification.static_checks.common",
    "engine.coding.verification.static_checks.problems", "engine.coding.verification.static_checks.report",
    "engine.coding.verification.static_checks.checker", "engine.coding.verification.static_checks",
    "engine.coding.verification.findings", "engine.coding.verification.session_report",
    "engine.coding.verification.session_checks", "engine.coding.verification.coverage",
    "engine.coding.verification.integrity_facts", "engine.coding.verification.integrity_guard",
    "engine.coding.verification.session_final", "engine.coding.verification.classification",
    "engine.coding.verification.session_runs", "engine.coding.verification.session",
    "engine.coding.verification.loop_hooks", "engine.coding.assist.escalation", "engine.coding.assist.next_step",
    "engine.coding.assist.recap", "engine.coding.assist.dependency_card",
    "engine.coding.assist.signature_watch.signatures", "engine.coding.assist.signature_watch.facts",
    "engine.coding.assist.signature_watch.calls", "engine.coding.assist.signature_watch.tracker",
    "engine.coding.assist.signature_watch", "engine.coding.assist.import_constraints",
    "engine.coding.turn.project_requests", "engine.agents.modes.blueprint_turn", "engine.coding.assist.carry_over",
    "engine.coding.assist.repetition_guard", "engine.agents.intent.links", "engine.agents.loop.media_duration",
    "engine.agents.loop.sense_consent", "engine.security.permissions.impact.model",
    "engine.security.permissions.impact.words", "engine.security.permissions.impact.commands",
    "engine.security.permissions.impact.calls", "engine.security.permissions.impact",
    "engine.security.permissions.write_scope", "engine.coding.workspace.project_alias",
    "engine.maintenance.audit_chain", "engine.core.platform.secret_seal", "engine.agents.loop.made_files",
    "engine.agents.loop.coding_close", "engine.coding.verification.intent_checks",
    "engine.coding.knowledge.init_draft", "engine.coding.knowledge.auto_init",
)

WARMED_PROFILES = ("full", "coding")
DOMAINS = "engine.domains."                 # the agents feature's packages


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "performance", None), "warm_turn_path", True))


def modules_for(settings: Any) -> tuple[str, ...]:
    """The modules warm() imports with these settings: none outside the full and coding profiles, the coding turn's
    only with the coding feature, the domain packages' only with the agents feature."""
    from engine.core import features

    if not enabled(settings) or features.profile(settings) not in WARMED_PROFILES:
        return ()
    active = features.active(settings)
    names = CHAT_TURN_MODULES + (CODING_TURN_MODULES if "coding" in active else ())
    return names if "agents" in active else tuple(name for name in names if not name.startswith(DOMAINS))


def import_all(names: tuple[str, ...]) -> int:
    """Imports every module of `names` (one that fails is skipped, logged at debug); returns how many imported."""
    imported = 0
    for name in names:
        try:
            importlib.import_module(name)
            imported += 1
        except Exception as exc:  # noqa: BLE001 - a warm-up: the turn imports (or reports) it itself
            logger.debug("Turn module %s not warmed: %s", name, exc)
    return imported


def warm(settings: Any) -> str:
    """
    The turn path loaded, in the calling thread (never call it on the event loop). Returns what was loaded ("" when
    off): N modules, catalogs, agent manifests and the seconds it took.
    """
    if not enabled(settings):
        return ""
    from engine.core import features, i18n

    started = time.perf_counter()
    modules = import_all(modules_for(settings))
    catalogs = i18n.load_catalogs()
    if "engine.agents.loop.written_for_line" in modules_for(settings):
        from engine.agents.intent.written_for import cues, line
        cues.warm()                                  # SG-10's cue lists and its line's pattern, made once
        line.pattern()
    agents = 0
    if "agents" in features.active(settings):
        try:
            from engine.domains.framework import registry

            agents = len(registry.manifests())
        except Exception as exc:  # noqa: BLE001 - the first turn reads them itself
            logger.debug("Domain agent manifests not warmed: %s", exc)
    done = f"{modules} modules, {catalogs} catalogs, {agents} agent manifests in {time.perf_counter() - started:.2f} s"
    logger.info("Turn path loaded at start-up: %s", done)
    return done
