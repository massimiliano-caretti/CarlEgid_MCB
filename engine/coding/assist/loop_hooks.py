"""
Glue between the agent loop and the model-gap assists (kept here so agent_loop.py has one-line hooks).

  create_session(loop)                 coding turns with assist on: AssistSession (None otherwise)
  start_turn(loop, request_text)       request of the turn: constraints of the request ("standard library only"...)
  after_tool(loop, call, result, denied)
                                       appended to the tool result (part of a NEW tool message: prompt-cache safe):
                                       after an edit the API card, the call sites of a changed signature, the
                                       dependency card and constraint warnings; after a test/command run the
                                       deprecations of the changed files; for small models a "Next step:" line
  stream_guard(loop)                   RepetitionDetector of one model call (None when off)
  after_step(loop, turn, options, step)
                                       tail recap, escalation to a bigger model, candidate fixes, second opinion
  turn_end_gate(loop)                  once per batch of edits: auto-format of the lines written in the turn,
                                       outstanding call sites, constraint violations, runtime probes of the
                                       changed functions; True = a note was added and the model goes on. Only
                                       HIGH-CONFIDENCE findings send the model back (violations of constraints the
                                       user stated, call sites resolved to the changed symbol whose mismatch is
                                       certain, probe crashes on inputs typed by annotations); the rest is added
                                       as information without a new round. Also once per turn: the files changed
                                       outside the request (scope_check: information + card row) and the
                                       self-review note (self_review: the turn's diff + a quality checklist, one
                                       extra round; the model edits or answers "reviewed, nothing to change")
  card_rows(loop)                      rows of the verification card from the assists (files outside the request)

Every hook is a help: failures are logged and never break the turn. What the model reads is bounded
(EDIT_NOTES_CHARS per tool result). Which assist runs for which model: model_profile.POLICY + agent.assist_off.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.coding.assist.model_profile import ModelProfile, profile_of, setting, wants

if TYPE_CHECKING:
    from engine.agents.loop.agent_loop import AgentLoop, ModelTurn
    from engine.tools.framework.base import ToolResult

logger = logging.getLogger(__name__)

EDITING_TOOLS = {"edit_file", "multi_edit", "write_file", "replace_symbol"}
RUN_TOOLS = {"run_tests", "run_shell", "shell_session", "run_python"}
CODE_SUFFIXES = {".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".go"}
EDIT_NOTES_CHARS = 1800            # all the assist notes appended to one tool result, at most
MAX_GATE_ROUNDS = 2                 # turn-end notes that send the model back to work, at most per turn
ESCALATION_CONTEXT = 8192           # context used to judge whether a bigger model fits
OFFLOAD_RAM_SHARE = 0.7             # CPU offload allowed when weights + cache stay within this share of the RAM


class AssistSession:
    """Per-turn state of the assists of one agent loop."""

    def __init__(self, loop: "AgentLoop"):
        from engine.coding.assist.api_cards import ApiCache
        from engine.coding.assist.escalation import EscalationState
        from engine.coding.assist.next_step import LoopFacts
        from engine.coding.assist.recap import RecapPolicy, RecapTracker

        self.settings = loop._services.settings.agent
        self.profile: ModelProfile = profile_of(loop._config.model, self.settings)
        self.root: Path | None = loop._ctx.project_root
        self.context = loop._ctx                # the chat's tool context: its sandbox runs the API card resolution
        self.facts = LoopFacts(tools_available=set(loop._tools), edits_before_test_hint=3, root=self.root)
        self.recap = RecapTracker(RecapPolicy())
        self.escalation = EscalationState.for_model(loop._config.model, self.settings)
        self.api_cache = ApiCache()
        self.request_text = ""
        self.constraints: list[str] = []
        self.gate_rounds = 0
        self.edits_at_gate = -1             # edits of the turn already covered by the turn-end gate
        self.probed = False
        self.reviewed = False               # the self-review note was given (once per turn)
        self.scope_findings: list = []      # scope_check.ScopeFinding of the last gate pass (card rows)
        self.scope_noted = False
        self.format_notes: list[str] = []
        self.missing_api: dict[Path, set[str]] = {}   # file -> names its last edit's API card found NOT to exist
        self._call_sites = self._cards = None
        if self.root is not None:
            from engine.coding.assist.dependency_card import DependencyCardTracker
            from engine.coding.assist.signature_watch import CallSiteTracker
            self._call_sites = CallSiteTracker(self.root)
            self._cards = DependencyCardTracker(self.root)

    def wants(self, name: str) -> bool:
        return wants(name, self.profile, self.settings)

    def python(self) -> str:
        from engine.coding.strategies.test_runner import project_python
        return project_python(self.root, str(self.settings.python_executable)) if self.root else \
            str(self.settings.python_executable)

    def use_model(self, model: Any) -> None:
        """The model changed mid-turn (escalation): help sized to the new one."""
        self.profile = profile_of(model, self.settings)


# --------------------------------------------------------------------------- #
# Turn start
# --------------------------------------------------------------------------- #

def create_session(loop: "AgentLoop") -> AssistSession | None:
    """Coding turns only (main agent and specialists), unless agent.assist is false."""
    if not loop._config.coding or not setting(loop._services.settings.agent, "assist", True):
        return None
    try:
        return AssistSession(loop)
    except Exception as exc:
        logger.warning("Model-gap assists not started: %s", exc)
        return None


def start_turn(loop: "AgentLoop", request_text: str) -> None:
    session = loop.assist
    if session is None:
        return
    session.request_text = session.facts.request = request_text or ""
    if session.wants("constraints"):
        try:
            from engine.coding.assist.import_constraints import detect_constraints
            session.constraints = detect_constraints(session.request_text)
        except Exception as exc:
            logger.debug("Constraints not detected: %s", exc)


def version_note(root: Path | None, python: str) -> str:
    """'Installed versions: ...' of the project's main dependencies (environment note of coding turns)."""
    if root is None:
        return ""
    try:
        from engine.coding.assist.api_cards import version_header
        return version_header(root, python)
    except Exception as exc:
        logger.debug("Version header not built: %s", exc)
        return ""


# --------------------------------------------------------------------------- #
# After every tool call
# --------------------------------------------------------------------------- #

async def after_tool(loop: "AgentLoop", call: dict, result: "ToolResult", denied: bool) -> None:
    """Notes appended to the tool result the model is about to read (never raises)."""
    session = loop.assist
    if session is None or denied:
        return
    notes: list[str] = []
    try:
        name = call["name"]
        if name == "install_package" and result.ok:
            session.api_cache.clear()                     # new or upgraded packages: signatures read again
        edit = getattr(result, "edit_texts", None)
        if result.ok and edit is not None:
            notes += await _edit_notes(loop, session, *edit)
        elif name in RUN_TOOLS and loop.modified_files and session.wants("deprecations") and session.root:
            note = await asyncio.to_thread(_deprecation_note, loop, session, result.output or "")
            if note:
                notes.append(note)
        if session.wants("next_step"):
            from engine.coding.assist.next_step import advise
            session.facts.tools_available = set(loop._tools)
            session.facts.tests_known = session.facts.tests_known or bool(loop.verification is not None)
            hint = advise(session.facts, name, call.get("arguments") or {}, result.ok, result.output or "")
            if hint:
                notes.append(hint)
    except Exception as exc:
        logger.warning("Assist notes not added after %s: %s", call.get("name"), exc, exc_info=True)
    if notes:
        result.output = f"{result.output}\n\n" + _fit("\n\n".join(notes), EDIT_NOTES_CHARS)


async def _edit_notes(loop: "AgentLoop", session: AssistSession, path: Path, before: str | None,
                      after: str) -> list[str]:
    """API card, call sites of changed signatures, dependency card and constraint warnings of one edit."""
    path = Path(path)
    notes: list[str] = []
    root = session.root or loop._ctx.code_root
    code = path.suffix.lower() in CODE_SUFFIXES
    if session.constraints or loop.requirements:          # reads project files: off the event loop
        notes += await asyncio.to_thread(_constraint_warnings, loop, session, path, before, after, root)
    if code and session._call_sites is not None and session.wants("signature_watch"):
        note = await asyncio.to_thread(session._call_sites.on_edit, path, before, after)
        if note:
            notes.append(note)
    if code and session.wants("api_card") and loop._ctx.computer_access and not loop._ctx.restricted:
        from engine.coding.assist.api_cards import api_card
        note = await asyncio.to_thread(api_card, root, path, before, after, session.api_cache, session.python(),
                                       int(setting(session.settings, "api_card_chars", 900)), context=session.context)
        procedure = getattr(loop, "procedure", None)     # a NOT INSTALLED library: a blocking note first
        from engine.coding.assist.own_modules import own_card
        note = await asyncio.to_thread(own_card, note, root, str(path), session.facts.request)
        missing = session.missing_api[path] = missing_api_names(note)
        stop = procedure.observe_card(path, note or "") if procedure is not None else ""
        if stop:
            notes.append(stop)
        if missing:
            notes.append(missing_api_warning(missing))
        if note:
            notes.append(note)
    if code and session._cards is not None and session.wants("dependency_card"):
        note = await asyncio.to_thread(session._cards.on_edit, path, before, after)
        if note:
            notes.append(note)
    return notes


def _deprecation_note(loop: "AgentLoop", session: AssistSession, output: str) -> str:
    """Deprecations located on the lines the turn wrote (a warning on an untouched line is not this change's)."""
    from engine.coding.assist.deprecations import changed_line_map, deprecation_note
    lines = changed_line_map(_turn_changes(loop), session.root)
    return deprecation_note(output, loop.modified_files, session.root, changed_lines=lines)


def _constraint_warnings(loop: "AgentLoop", session: AssistSession, path: Path, before: str | None, after: str,
                         root: Path) -> list[str]:
    from engine.coding.assist.import_constraints import (
        edit_time_warning, protected_edit_warning, protected_paths_of,
    )
    warnings = []
    if session.constraints:
        warnings.append(edit_time_warning(session.constraints, path, before, after, root))
    if loop.requirements:
        warnings.append(protected_edit_warning(protected_paths_of(loop.requirements), path, root))
    return [w for w in warnings if w]


# --------------------------------------------------------------------------- #
# Model calls: repetition guard
# --------------------------------------------------------------------------- #

def stream_guard(loop: "AgentLoop"):
    """A RepetitionDetector for one model call (content and thinking each get their own)."""
    session = loop.assist
    if session is None or not session.wants("repetition_guard"):
        return None
    from engine.coding.assist.repetition_guard import RepetitionDetector
    return RepetitionDetector()


# --------------------------------------------------------------------------- #
# Step boundaries: tail recap and escalation
# --------------------------------------------------------------------------- #

async def after_step(loop: "AgentLoop", turn: "ModelTurn", options: dict, step: int) -> None:
    session = loop.assist
    if session is None:
        return
    try:
        _maybe_recap(loop, session, turn, options, step)
        await _maybe_escalate(loop, session)
        from engine.coding.strategies import candidate_fixes, second_opinion
        await candidate_fixes.after_step(loop, turn, options)   # CODE-NBEST: candidates at the first red (off)
        await second_opinion.after_step(loop, turn, options)    # CODE-SECOND: a larger model when stuck (off)
        from engine.agents.strategy.cloud_step.step import after_step as cloud_step
        await cloud_step(loop, session)                 # PC-2.1: the last step, a remote model (off by default)
    except Exception as exc:
        logger.warning("Assist step hook failed: %s", exc, exc_info=True)


def _maybe_recap(loop: "AgentLoop", session: AssistSession, turn: "ModelTurn", options: dict, step: int) -> None:
    if not session.wants("recap"):
        return
    tokens = turn.prompt_eval_count or turn.estimated_tokens
    if not session.recap.check(tokens, int(options.get("num_ctx") or 0), step):
        return
    from engine.coding.assist.recap import build_recap
    root = session.root or loop._ctx.code_root
    changed = [_relative(p, root) for p in loop.modified_files]
    note = build_recap(session.request_text, loop.requirements.numbered() if loop.requirements else "", changed,
                       _failing_tests(loop), **_contract_recap(loop))
    if note:
        loop.add_note(note)
        session.recap.done(tokens, step)


def _contract_recap(loop: "AgentLoop") -> dict:
    """Goal and constraints of the Intent Contract for the recap ({} without one: the recap as before)."""
    intent = getattr(loop, "intent", None)
    if intent is None:
        return {}
    goal = f"{intent.follows_up} (now: {intent.goal})" if intent.follows_up else intent.goal
    # The requirements list already carries the request's constraints; inherited ones are not in it
    constraints = intent.constraints if intent.follows_up or not loop.requirements else []
    return {"goal": goal, "constraints": constraints}


def _failing_tests(loop: "AgentLoop") -> list[str]:
    if loop.last_test_ok is not False:
        return []
    from engine.coding.assist.next_step import first_failing_test
    for output in reversed(loop.tool_outputs[-6:]):
        name, _, _ = first_failing_test(output or "")
        if name:
            return [name]
    return []


async def _maybe_escalate(loop: "AgentLoop", session: AssistSession) -> None:
    state = session.escalation
    resets = loop.attempts.resets if loop.attempts is not None else 0
    rounds = getattr(loop.verification, "fix_rounds", 0) if loop.verification is not None else 0
    if not state.should_escalate(resets, rounds, loop._steps_without_progress):
        return
    from engine.coding.assist.escalation import pick_escalation_model_async
    services = loop._services
    try:
        installed = await services.models.list_models()
    except Exception as exc:
        logger.warning("Escalation: models not listed: %s", exc)
        state.mark_unavailable()
        return
    allow_offload = bool(setting(session.settings, "escalation_allow_offload", True))

    async def can_run(model) -> bool:
        return await _can_run(services, model, allow_offload) and _worth_its_cost(loop, model)

    target = await pick_escalation_model_async(loop._config.model, installed, can_run, session.settings)
    if target is None:
        state.mark_unavailable()
        loop._trace.event("escalation_unavailable", state.reason, problem=False)
        return
    previous = loop._config.model.name
    await loop.switch_model(target, state.reason)
    state.mark_escalated(target.name)
    session.use_model(target)
    from engine.coding.assist.escalation import carry_over_on, remember_escalation
    if carry_over_on(session.settings):
        remember_escalation(getattr(loop._ctx, "conversation_id", "") or "", previous, target.name)


def _worth_its_cost(loop: "AgentLoop", model) -> bool:
    """
    performance.cost_aware_escalation (on by default): the rest of the turn on `model`, predicted from its measured
    speeds (strategy_budget.TurnBudget.escalation), must fit the time left in the turn's budget. A traced escalation
    to a 30B model mostly on the CPU took 556-850 s per step and still failed.
    """
    performance = getattr(getattr(loop._services, "settings", None), "performance", None)
    budget = getattr(loop, "strategy_budget", None)
    if not bool(getattr(performance, "cost_aware_escalation", True)) or budget is None:
        return True
    try:
        from engine.llm.context.context_builder import estimate_tokens

        messages = (loop._last_request or ([], {}))[0]
        prompt = sum(estimate_tokens(m) for m in messages) + loop._tools_tokens()
        steps_left = int(getattr(loop._config, "max_steps", 0) or 0) - int(loop.steps or 0)
        reason = budget.escalation(model.name, prompt, steps_left)
    except Exception as exc:                                        # an estimate: never blocks the escalation
        logger.debug("Escalation cost not estimated: %s", exc)
        return True
    if reason:
        loop._trace.event("escalation_cost", reason, problem=False, model=model.name)
    return not reason


async def _can_run(services: ModelAccess, model, allow_offload: bool) -> bool:
    """On the GPU, or (when allowed) partly offloaded to the CPU within a share of the RAM."""
    try:
        estimate = await services.memory_planner.fit_estimate(model, ESCALATION_CONTEXT)
    except Exception as exc:
        logger.debug("Fit of %s not estimated: %s", getattr(model, "name", model), exc)
        return False
    if estimate.get("fits"):
        return True
    if not allow_offload:
        return False
    from engine.sandbox.core import total_memory_mb
    needed = int(estimate.get("needed_mb") or 0)
    gpu = int(estimate.get("available_mb") or 0)
    return 0 < needed <= gpu + total_memory_mb() * OFFLOAD_RAM_SHARE


# --------------------------------------------------------------------------- #
# Turn end
# --------------------------------------------------------------------------- #

async def turn_end_gate(loop: "AgentLoop") -> bool:
    """
    Once per batch of edits, before the other turn-end checks: True when a HIGH-CONFIDENCE finding asks the model to
    go on, at most MAX_GATE_ROUNDS times per turn:
      - violations of the constraints the user stated ("standard library only", "no new files"...)
      - call sites resolved to the changed symbol (same module / import / self) whose mismatch is certain
      - probe crashes on inputs whose types come from annotations (or defaults), not guessed from names
      - agent.near_variant_checks (off by default): inputs close to the examples that the change left out, once a turn
    Everything else (possible call sites, timeouts, growth, behaviour changes, formatting) is added as information
    without sending the model back: a false alarm costs a small model more than a missed one.
    The self-review note (once per turn, after the deterministic checks are settled) is the one exception that sends
    the model back without a finding: it reads its own diff and edits, or answers "reviewed, nothing to change".
    """
    session = loop.assist
    if session is None or not loop.modified_files:
        return False
    notes: list[str] = []
    if session.edits_at_gate != loop._edits_done:          # new edits since the last pass: the deterministic checks
        session.edits_at_gate = loop._edits_done
        blocking: list[str] = []
        try:
            changes = _turn_changes(loop)
            notes += await _format_turn(loop, session, changes)
            if session._call_sites is not None:
                pending = session._call_sites.pending_note()
                if pending:
                    blocking.append(pending)
                possible = session._call_sites.possible_note()
                if possible:
                    notes.append(possible)
            if session.constraints and session.root is not None:
                from engine.coding.assist.import_constraints import turn_end_violations
                violations = await asyncio.to_thread(turn_end_violations, session.constraints, changes, session.root)
                if violations:
                    blocking.append("Constraints of the request not respected:\n" + "\n".join(f"- {v}" for v in violations))
            blocking += await asyncio.to_thread(_written_code_problems, session, changes)
            probe_blocking, probe_info = await _probe_turn(loop, session, changes)
            blocking += probe_blocking
            from engine.coding.assist.probes.near_variants import end_note      # agent.near_variant_checks (off)
            blocking += await end_note(loop, session, changes)
            notes += probe_info
            notes += await _scope_notes(loop, session, changes)
        except Exception as exc:
            logger.warning("Assist turn-end checks failed: %s", exc, exc_info=True)
            return False
        if blocking and session.gate_rounds < MAX_GATE_ROUNDS:
            session.gate_rounds += 1
            loop.add_note("[Checks before your final answer]\n" + "\n\n".join(notes + blocking)
                          + "\nFix what is wrong (or explain why it is intended), then give the final answer.")
            return True
        if blocking:
            # the rounds are used up: the findings are still reported (information) and traced, never dropped
            loop._trace.event("assist_unresolved", "\n".join(blocking)[:300], problem=True)
            notes += blocking
    if await _self_review(loop, session, notes):
        return True
    if notes:
        # information only: the model reads it if anything else sends it back; the trace keeps it in any case
        loop.add_note("[Checks of this turn (information, no action required)]\n" + "\n\n".join(notes))
        loop._trace.event("assist_info", "\n".join(notes)[:300], problem=False)
    return False


from engine.coding.assist.self_review import reviewed_reply  # noqa: E402,F401  (the agent loop imports it here)
from engine.coding.assist.missing_api import (  # noqa: E402,F401  (moved out; the names stay importable here)
    MISSING_API, _used_names, _written_code_problems, missing_api_names, missing_api_warning)
from engine.core.service_views import ModelAccess


def _turn_changes(loop: "AgentLoop") -> list[tuple[Path, str | None]]:
    from engine.coding.verification.final_gate import turn_changes
    return turn_changes(loop)


async def _format_turn(loop: "AgentLoop", session: AssistSession, changes) -> list[str]:
    if not changes or session.root is None or not session.wants("auto_format"):
        return []
    from engine.coding.assist.auto_format import format_turn_for_context
    report = await format_turn_for_context(loop._ctx, changes)
    note = report.note() if report is not None else ""
    if note:
        loop._trace.event("auto_format", note[:300], problem=False)
    return [note] if note else []


async def _probe_turn(loop: "AgentLoop", session: AssistSession, changes) -> tuple[list[str], list[str]]:
    """
    Runtime probes of the changed Python functions, once per turn (verification standard or thorough):
    (blocking notes, information notes). Only crashes on inputs typed by annotations / defaults block.
    """
    if session.probed or session.root is None or not session.wants("probes") or not loop._ctx.computer_access:
        return [], []
    if getattr(loop._ctx, "verification_level", "standard") not in ("standard", "thorough"):
        return [], []
    python_changes = [(p, o) for p, o in changes if Path(p).suffix == ".py"]
    if not python_changes:
        return [], []
    session.probed = True
    from engine.agents.reasoning.edge_probes import options_for          # RSN-7: {} unless reasoning.edge_probes
    from engine.coding.assist.probes import probe_changes
    from engine.coding.assist.probes.kept_behaviour import probe_kwargs, settle   # agent.kept_behaviour_check
    from engine.core.i18n import msg
    await loop._ctx.status(msg("Checking the changed functions on edge-case inputs"))
    report = await probe_changes(loop._ctx, session.root, python_changes, **probe_kwargs(loop, options_for(loop)))
    loop._trace.event("probes", f"{len(report.probed)} probed, {len(report.findings)} findings", problem=False)
    return await settle(loop, session, python_changes, report)   # typed crashes block; changes when results are kept


async def _scope_notes(loop: "AgentLoop", session: AssistSession, changes) -> list[str]:
    """
    Files changed outside the request (agent.unrelated_hunks_note): information once per turn, never blocking. The
    findings of the last pass stay on the session for the verification card (card_rows).
    """
    if not changes or session.root is None or not session.wants("unrelated_hunks") \
            or not bool(setting(session.settings, "unrelated_hunks_note", True)):
        return []
    try:
        from engine.coding.assist.scope_check import scope_note, unrelated_changes
        named = _named_files(loop, session)
        localized = _localized_files(loop)
        session.scope_findings = await asyncio.to_thread(unrelated_changes, session.root, changes, named, localized,
                                                         session.request_text or "")
    except Exception as exc:                            # information only: never costs the other checks their findings
        logger.warning("Unrelated-hunks check failed: %s", exc, exc_info=True)
        return []
    from engine.coding.verification import final_gate      # small models: the final gate's scope line instead
    if not session.scope_findings or getattr(session, "scope_noted", False) or final_gate.active(loop):
        return []
    session.scope_noted = True
    loop._trace.event("unrelated_hunks", ", ".join(f"{f.path} ({f.hunks})" for f in session.scope_findings)[:300],
                      problem=False)
    return [scope_note(session.scope_findings)]


def _named_files(loop: "AgentLoop", session: AssistSession) -> list[str]:
    """Files the request names: in its text, in the requirements checklist and in the Intent Contract."""
    from engine.agents.modes.requirements import files_in
    named = files_in(session.request_text)
    requirements = getattr(loop, "requirements", None)
    named += list(getattr(requirements, "request_files", None) or [])
    intent = getattr(loop, "intent", None)
    if intent is not None:
        for text in [getattr(intent, "goal", "") or "", *(getattr(intent, "context_refs", None) or [])]:
            named += files_in(str(text))
    return list(dict.fromkeys(named))


def _localized_files(loop: "AgentLoop") -> list[str]:
    localization = getattr(loop, "localization", None)
    if localization is None:
        return []
    files = [c.path for c in getattr(localization, "files", None) or []]
    files += list(getattr(localization, "tests", None) or [])
    files += [r.path for r in getattr(localization, "ranges", None) or []]
    return [f for f in dict.fromkeys(files) if f]


async def _self_review(loop: "AgentLoop", session: AssistSession, notes: list[str]) -> bool:
    """
    The self-review note (agent.self_review), once per turn: the turn's diff (capped) + the quality checklist, with the
    information notes of this pass in the same message. True = the model goes on (edits, or answers "reviewed").
    """
    from engine.coding.verification import final_gate
    if not session.wants("self_review") or getattr(session, "reviewed", False) or final_gate.active(loop):
        return False                                    # a small model: the deterministic final gate instead
    from engine.coding.assist import self_review
    try:
        changes = _turn_changes(loop)
        lines = await asyncio.to_thread(self_review.diff_line_count, changes) if changes else 0
        if not self_review.due(session.settings, str(getattr(loop._ctx, "effort", "normal") or "normal"),
                               str(getattr(loop._ctx, "verification_level", "standard") or "standard"), lines,
                               lean=bool(getattr(loop._config, "lean", False))):
            return False
        from engine.coding.strategies.code_verifier import turn_diff
        diff_text, truncated = self_review.capped(await asyncio.to_thread(turn_diff, loop._ctx, self_review.DIFF_CHARS * 2))
        if not diff_text:
            return False
        duplicates = self_review.duplicate_helpers(loop.tool_outputs)
    except Exception as exc:
        logger.warning("Self-review note not built: %s", exc, exc_info=True)
        return False
    session.reviewed = True
    session.answer_before_review = getattr(loop, "_last_answer_text", "") or ""   # the turn's answer (reviewed_reply)
    from engine.core.i18n import msg
    await loop._ctx.status(msg("Self-review of the changes before the final answer"))
    note = self_review.review_note(diff_text, duplicates, truncated)
    if notes:
        note = "[Checks of this turn (information, no action required)]\n" + "\n\n".join(notes) + "\n\n" + note
    loop.add_note(note)
    loop._trace.event("self_review", f"{lines} changed lines, {len(duplicates)} duplicate notes", problem=False)
    return True


def card_rows(loop: Any) -> list[dict]:
    """Rows of the verification card from the assists: the files changed outside the request (never raises)."""
    session = getattr(loop, "assist", None)
    if session is None or not getattr(session, "scope_findings", None):
        return []
    try:
        from engine.coding.assist.scope_check import card_rows as scope_rows
        return scope_rows(session.scope_findings, session.scope_noted)
    except Exception as exc:
        logger.debug("Scope rows not built for the card: %s", exc)
        return []


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _relative(path: Path, root: Path | None) -> str:
    try:
        return str(Path(path).relative_to(root)) if root else str(path)
    except ValueError:
        return str(path)


def _fit(text: str, budget: int) -> str:
    return text if len(text) <= budget else text[:budget - 20].rsplit("\n", 1)[0] + "\n[... assist notes cut]"
