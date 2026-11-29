"""
End of a coding turn: verification, independent review, honest report, verification card.

Order (engine/agents/chat/runner.py calls these after the agent loop ended):
  1. remind_unfinished_todos  one reminder when items are still open and the turn used the list or changed files
  2. review_coding_turn       checks + fix rounds (shared budget: at most MAX_FIX_ROUNDS for the whole turn)
       light     diagnostics, tests, side-question review (today's cheap verifier)
       standard  diagnostics, tests, independent reviewer (fresh context, read-only tools + run_tests)
       thorough  as standard with a larger reviewer budget
     high/medium findings go back to the main agent; low ones are only reported (a `maintainability` finding, always
     low, goes back too when the project's review guidelines ask for it: checks.maintainability_requested).
     The reviewer's brief carries the project root, the turn's test command, the file with the whole diff and the
     knowledge file's conventions (reviewer.brief_context); the review is skipped, with the reason in the card, when
     less than agent.review_min_budget_share of the turn's time budget is left (levels.low_budget_reason).
     The requirements checklist of the turn (engine/agents/modes/requirements.py, loop.requirements) is checked in the
     same rounds: unmet requirements go back to the agent within the same shared budget.
     agent.fix_rounds_adaptive (off by default): when the rounds of the level are used up, more rounds while
     the failure count keeps decreasing and the turn's time budget allows (levels.extra_fix_round), up to
     agent.fix_rounds_ceiling; no progress or no time left stops them.
  3. claim check              the final answer's claims about tests/verification vs the evidence: a correction
                              block is appended under the answer (visible and stored), never hiding text; still
                              unmet requirements are added to it
  4. verification card        attached to the last answer of the turn (with the "Requirements" section)

Commands quoted in the request (Intent Contract, engine/coding/verification/intent_checks.py): run in the sandbox at
every check of step 2 (cached while nothing changed); a failed one is a blocking finding inside the same shared budget,
each one is a requirement-like row of the card and a not-run one a "skipped" row (never "passed").

Ripple checklist (engine/coding/analysis/ripple/): after the first check, the dependent artifacts that may need updating
(tests, docs, i18n catalogs, sample config, changelog, stubs/schemas, dependency manifests) are given to the agent
ONCE, within the same shared fix-round budget; they are checked again at the end and listed in the card
("ripple" rows). Only missing dependency declarations and i18n keys of projects that check them are blocking.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from engine.agents.review import levels
from engine.agents.review.card import build_card, card_worth_showing
from engine.agents.review.claims import HONEST_REPORT_RULE, ClaimReport, check_claims
from engine.agents.strategy.fix_round_budget import fix_round_late
from engine.agents.review.evidence_port import TurnEvidence, collect_evidence, record_check_crash
from engine.agents.review.findings import MAINTAINABILITY, Finding, attach_snippets
from engine.agents.review.reviewer import (IndependentReviewer, ReviewInputs, SessionFactory, brief_context,
                                           default_session_factory, maintainability_enabled)
from engine.agents.review.todos import TODO_STORE
from engine.core import service_views, stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.context.context_builder import estimate_text_tokens

logger = logging.getLogger(__name__)

FIX_NOTE = (
    "[Automatic verification and independent review] Before delivering, fix these problems (round {round} of "
    "{max_rounds}):\n{problems}\n"
    "Fix them with the tools, run the tests again, then give the final answer. If a reported problem is not real, "
    "explain briefly why. " + HONEST_REPORT_RULE
)

# Verifies the code of the turn: (loop, context, request, answer, model, review) -> problems
VerifyFn = Callable[..., Awaitable[list[str]]]


@dataclass
class TurnReview:
    final_text: str
    level: str
    rounds: int = 0
    findings: list[Finding] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    claims: ClaimReport | None = None
    evidence: TurnEvidence | None = None
    card: dict | None = None
    skipped: list[Any] = field(default_factory=list)
    correction: str = ""
    review_info: dict = field(default_factory=lambda: {"ran": False})
    sent_to_fix: set[int] = field(default_factory=set)      # indexes of `findings` given back to the agent
    requirements: list[dict] = field(default_factory=list)  # checked requirements of the turn (card rows)
    ripple: Any = None                                      # RippleReport of the turn (engine/coding/analysis/ripple/)
    ripple_sent: bool = False                               # the ripple items were given to the agent (once)


async def remind_unfinished_todos(loop, conversation_id: str, emit=None) -> str | None:
    """Unfinished todo items at the end of the turn: ONE reminder to the model. Returns the new final text or None."""
    note = TODO_STORE.take_reminder(conversation_id, worked=bool(getattr(loop, "modified_files", None)))
    if not note:
        return None
    if emit is not None:
        await emit(stream_events.status(msg("Some items of the todo list are still open: finishing them")))
    loop.add_note(note)
    return await loop.run()


def unfinished_todos(conversation_id: str) -> list[dict]:
    return [item.to_dict() for item in TODO_STORE.unfinished(conversation_id)]


def _tokens_per_s(loop) -> float | None:
    seconds = getattr(loop, "eval_seconds", 0.0) or 0.0
    return (loop.output_tokens / seconds) if seconds > 0 else None


def _verification_findings(evidence: TurnEvidence) -> list[Finding]:
    """Findings of the verification package (regressions, ineffective tests...) in the reviewer's format."""
    result = []
    for raw in evidence.findings:
        severity = str(raw.get("severity") or "").lower()
        # The package decides what blocks (an app that did not start is an "error" that does not block)
        blocking = bool(raw["blocking"]) if "blocking" in raw else severity in ("error", "high")
        tests = raw.get("test_ids") or []
        files = raw.get("files") or []
        evidence_text = ", ".join(tests[:3]) or ", ".join(files[:3]) or str(raw.get("kind") or "verification")
        message = str(raw.get("message") or raw.get("details") or raw.get("kind") or "")
        if not message:
            continue
        result.append(Finding(severity="high" if blocking else ("medium" if severity in ("warning", "medium")
                                                                and "blocking" not in raw else "low"),
                              message=message[:600], evidence=evidence_text[:200],
                              category=str(raw.get("kind") or "verification"), source="verification",
                              key=str(raw.get("message_key") or raw.get("key") or ""),
                              params=dict(raw.get("message_params") or raw.get("params") or {})))
    return result


def fix_note(problems: list[str], findings: list[Finding], round_number: int, max_rounds: int,
             verification_note: str = "", requirement_lines: list[str] | None = None, ripple: Any = None,
             command_lines: list[str] | None = None) -> str:
    """
    verification_note: the verification package's own note (failure details); its findings are not repeated.
    requirement_lines: unmet requirements of the turn (engine/agents/modes/requirements.py).
    ripple: RippleReport whose items are given to the agent with this note (engine/coding/analysis/ripple/).
    command_lines: failed command checks with their output (intent_checks.py); their findings are not repeated.
    """
    from engine.coding.verification.intent_checks import CATEGORY as COMMAND_CHECK

    lines = [f"- {p}" for p in problems] + [f"- {f.as_line()}" for f in findings
                                            if not (verification_note and f.source == "verification")
                                            and not (command_lines and f.category == COMMAND_CHECK)]
    lines += [f"- {line}" for line in requirement_lines or []]
    lines += [f"- {line}" for line in command_lines or []]
    if verification_note:
        lines.append(verification_note)
    if ripple is not None and ripple.items:
        from engine.coding.analysis.ripple import ripple_note
        lines.append(ripple_note(ripple))
    return FIX_NOTE.format(problems="\n".join(lines), round=round_number, max_rounds=max_rounds)


RippleFn = Callable[..., Awaitable[Any]]


async def _ripple_report(loop, context, ripple_fn: RippleFn | None):
    """Ripple report of the turn (None when disabled or not available). Never raises."""
    if ripple_fn is None:
        from engine.coding.analysis.ripple import ripple_for_turn
        ripple_fn = ripple_for_turn
    try:
        return await ripple_fn(context, ask=getattr(loop, "side_query", None))
    except Exception as exc:                                  # a help: never break the turn
        logger.warning("Ripple check failed: %s", exc)
        return None


def _session_of(loop, verification: Any):
    """The verification session of the turn (engine/coding/verification, loop.verification) or the given source."""
    return verification if verification is not None else getattr(loop, "verification", None)


async def _finalize_session(session) -> str:
    """Final verification of the session when files changed since its last one; its fix note ("" when clean)."""
    finalize = getattr(session, "finalize", None)
    if finalize is None:
        return ""
    try:
        report = await finalize()
    except Exception as exc:                                  # the verification is a help: never break the turn
        logger.warning("Final verification failed: %s", exc)
        return ""
    if report is None or not getattr(report, "blocking", None):
        return ""
    return report.note_for_model(fix=True)


async def _command_checks(loop, context, emit) -> list:
    """Commands quoted in the request run as checks (intent_checks.py); [] without them. Never raises."""
    if getattr(loop, "intent", None) is None:
        return []
    from engine.coding.verification import intent_checks

    async def status(text) -> None:
        await emit(stream_events.status(text))
    try:
        return await intent_checks.run_checks(loop, context, status=status)
    except Exception as exc:                                  # never breaks the turn, never a clean pass either
        logger.warning("Command checks failed: %s", exc)
        record_check_crash(loop, "command checks", exc)
        return []


async def check_turn_requirements(loop, context, evidence: TurnEvidence | None, findings: list[Finding] | None = None,
                                  diff_fn: Callable[[Any], str] | None = None, judge: bool = True) -> list:
    """
    Checks the requirements checklist of the turn (loop.requirements) against the changed files, the diff, the test
    evidence and the blocking findings; judge=False: deterministic checks only (no model question).
    Returns the unmet requirements ([] when the turn has no checklist). Never raises.
    """
    requirements = getattr(loop, "requirements", None)
    if not requirements:
        return []
    from engine.agents.modes.requirements import TurnFacts, changed_files_of, check_requirements
    from engine.coding.strategies.code_verifier import turn_diff

    try:
        diff = (diff_fn or turn_diff)(context) or ""
    except Exception as exc:
        logger.warning("Diff of the turn not read for the requirements: %s", exc)
        diff = ""
    localization = getattr(loop, "localization", None)
    facts = TurnFacts(changed_files=changed_files_of(context, getattr(loop, "modified_files", None)), diff=diff,
                      evidence=evidence, findings=[f.as_line() for f in findings or [] if f.blocking],
                      contract=getattr(loop, "intent", None),       # goal scope notes (informational, P16)
                      related_files=[c.path for c in getattr(localization, "files", None) or []])
    try:
        return await check_requirements(requirements, facts, ask=getattr(loop, "side_query", None) if judge else None)
    except Exception as exc:                                  # never breaks the turn, never a clean pass either
        logger.warning("Requirements check failed: %s", exc)
        record_check_crash(loop, "requirements check", exc)
        return []


def plan_text(services: service_views.MemoryKnowledge, conversation_id: str) -> str:
    """The plan the agent followed: the Plan section of the working memory and the todo list, if any."""
    parts = []
    try:
        memory = services.working_memory.get(conversation_id) or ""
    except Exception:
        memory = ""
    if "## Plan" in memory:
        section = memory.split("## Plan", 1)[1].split("\n## ", 1)[0].strip()
        if section:
            parts.append(section)
    items = TODO_STORE.board(conversation_id).items
    if items:
        parts.append("\n".join(f"- [{item.status}] {item.text}" for item in items))
    return "\n\n".join(parts)


async def review_coding_turn(loop, context, *, user_text: str, final_text: str, model_name: str, level: str, emit,
                             verify: VerifyFn | None = None, session_factory: SessionFactory | None = None,
                             diff_fn: Callable[[Any], str] | None = None, review_max_seconds: float | None = None,
                             verification: Any = None, ripple_fn: RippleFn | None = None) -> TurnReview:
    """
    Checks the changes of the turn and gives the agent up to `levels.fix_rounds_for(level)` rounds to fix the
    blocking problems (shared by verification and review). Returns the final text and what was found.
    """
    from engine.coding.strategies.code_verifier import turn_diff, verify_code

    verify = verify or verify_code
    diff_fn = diff_fn or turn_diff
    outcome = TurnReview(final_text, level)
    if level == levels.OFF:
        return outcome
    max_rounds = levels.fix_rounds_for(level)
    session = _session_of(loop, verification)
    # Project review checks (.agents/checks): extra criteria; their allowlists / turn limits only restrict
    from engine.agents.review.checks import load_checks, maintainability_requested, restricted_tools, step_limit
    from engine.agents.review.reviewer import REVIEW_TOOLS
    settings = getattr(getattr(context, "services", None), "settings", None)
    checks = load_checks(getattr(context, "project_root", None), settings)
    reviewer = IndependentReviewer(session_factory or default_session_factory(context, restricted_tools(checks, REVIEW_TOOLS)),
                                   maintainability=maintainability_enabled(settings))
    review_runs, review_seconds = 0, 0.0
    review_info: dict = {"ran": False}
    sent_to_fix: set[int] = set()
    all_findings: list[Finding] = []
    guidelines: list = []                                     # "Review guidelines" of the project (checks.py), when reviewed
    # Adaptive fix rounds (off by default): failure count at every check, measured duration of the last round
    adaptive = levels.adaptive_enabled(settings)
    ceiling = max(max_rounds, levels.fix_rounds_ceiling(settings)) if adaptive else max_rounds
    failure_counts: list[int] = []
    round_started: float | None = None
    while True:
        await emit(stream_events.status(msg("Checking the code changes...")))
        verification_note = await _finalize_session(session) if session is not None else ""
        problems = await verify(loop, context, user_text, outcome.final_text, model_name, review=level == levels.LIGHT)
        evidence = collect_evidence(loop, verification=session)
        findings = _verification_findings(evidence)
        command_checks = await _command_checks(loop, context, emit)
        if command_checks:
            from engine.coding.verification.intent_checks import findings_of
            findings += findings_of(command_checks)            # a failed command blocks like a regression
        independent = level in (levels.STANDARD, levels.THOROUGH)
        rounds_left = max(outcome.rounds, int(getattr(session, "fix_rounds", 0) or 0)) < max_rounds
        # The reviewer runs once, and again only when its findings can still be fixed
        if independent and (review_runs == 0 or rounds_left) and review_runs < max(1, max_rounds):
            diff = diff_fn(context)
            if not diff:
                outcome.skipped.append(msg("Independent review skipped: no file changes to review"))
            else:
                plan = levels.plan_review(level, _tokens_per_s(loop), estimate_text_tokens(diff) + 1500,
                                          review_max_seconds, spent_seconds=review_seconds)
                # Less than agent.review_min_budget_share of the turn's time budget left: no fix round could follow
                low_budget = levels.low_budget_reason(levels.budget_left(loop), levels.min_budget_share(settings))
                if low_budget:
                    plan = levels.ReviewPlan(False, reason=low_budget)
                if not plan.run:
                    outcome.skipped.append(plan.reason)
                    logger.info("Independent review skipped: %s", plan.reason)
                    _record_decision(loop, "review_skipped", str(plan.reason))
                else:
                    await emit(stream_events.status(msg("Independent review of the changes...")))
                    from engine.agents.review.checks import changed_paths, load_guidelines
                    guidelines = load_guidelines(getattr(context, "project_root", None), changed_paths(diff), settings)
                    result = await reviewer.review(ReviewInputs(user_text, diff, plan_text(context.services, context.conversation_id),
                                                                evidence, outcome.final_text,
                                                                spec=str(getattr(loop, "behaviour_spec", "") or ""),
                                                                checks=checks, guidelines=guidelines,
                                                                **brief_context(context, evidence, diff, settings)),
                                                   step_limit(checks, plan.steps))
                    review_runs += 1
                    review_seconds += result.seconds
                    review_info = {"ran": True, "model": result.model, "seconds": round(result.seconds, 1),
                                   "summary": result.summary, "runs": review_runs}
                    if result.error:
                        outcome.skipped.append(msg("Independent review not completed: {error}", error=result.error))
                    await _check_findings(loop, context, result.findings, evidence, diff, emit)
                    findings += result.findings
                    evidence = collect_evidence(loop, verification=session)   # the reviewer may have run tests
        # Findings of this check replace the previous ones; the ones already sent to a fix stay listed
        base = len(all_findings)
        all_findings += findings
        blocking = [f for f in findings if f.blocking]
        if maintainability_requested(guidelines):              # the project's guidelines ask: fixed like the blocking ones
            blocking += [f for f in findings if f.category == MAINTAINABILITY and f not in blocking]
        if command_checks:
            from engine.coding.verification.intent_checks import annotate_evidence
            annotate_evidence(evidence, command_checks)        # not run -> skipped rows of the card
        outcome.problems, outcome.evidence = problems, evidence
        unmet = await check_turn_requirements(loop, context, evidence, findings, diff_fn)
        if outcome.ripple is None and not outcome.ripple_sent:
            outcome.ripple = await _ripple_report(loop, context, ripple_fn)     # dependent artifacts, once per turn
        ripple = outcome.ripple if outcome.ripple is not None and outcome.ripple.items and not outcome.ripple_sent else None
        # Rounds are shared with the verification package's own gate inside the loop (session.fix_rounds)
        used = max(outcome.rounds, int(getattr(session, "fix_rounds", 0) or 0))
        if getattr(loop, "closed_by_system", False):
            break                                             # the agent asked the user / stopped: no fix round
        allowed = used < max_rounds
        if adaptive:
            count = _failure_count(evidence, problems, blocking, unmet)
            if not failure_counts:                            # rounds of the in-loop gate: the test runs tell
                failure_counts += _previous_count(evidence, count)
            failure_counts.append(count)
            if (problems or blocking or unmet or ripple) and not allowed:
                allowed = _extend_fix_rounds(loop, failure_counts, used=used, base_rounds=max_rounds,
                                             ceiling=ceiling, round_started=round_started)
        late = fix_round_late(loop) if (problems or blocking or unmet or ripple) and allowed else ""
        if late:                                          # the round would not fit the time left (P2-10)
            outcome.skipped.append(late)
            break
        if (problems or blocking or unmet or ripple) and allowed:
            outcome.rounds = used + 1
            if session is not None and hasattr(session, "fix_rounds"):
                session.fix_rounds = outcome.rounds
            sent_to_fix.update(base + i for i, f in enumerate(findings) if f in blocking)
            logger.info("Verification round %d: %d problems, %d blocking findings", outcome.rounds, len(problems), len(blocking))
            _record_decision(loop, "fix_round", f"fix round {outcome.rounds}: {len(problems)} problems, "
                             f"{len(blocking)} blocking findings, {len(unmet)} unmet requirements"
                             + (", ripple items" if ripple else ""), round=outcome.rounds,
                             reasons=[f.as_line() for f in blocking][:6] + [str(p)[:200] for p in problems][:4])
            await emit(stream_events.status(msg("The check found something to fix, correcting it...")))
            from engine.coding.verification.intent_checks import fix_lines as command_fix_lines
            loop.add_note(fix_note(problems, blocking, outcome.rounds, max(max_rounds, outcome.rounds), verification_note,
                                   requirement_lines=loop.requirements.fix_lines() if unmet else None, ripple=ripple,
                                   command_lines=command_fix_lines(command_checks)))
            outcome.ripple_sent = outcome.ripple_sent or ripple is not None
            round_started = time.monotonic()
            outcome.final_text = await loop.run()
            if getattr(loop, "closed_by_system", False):
                break                                         # the fix round ended with a question to the user
            continue
        break
    if outcome.ripple_sent:
        outcome.ripple = await _ripple_report(loop, context, ripple_fn)   # what is still pending after the fix rounds
    outcome.rounds = max(outcome.rounds, int(getattr(session, "fix_rounds", 0) or 0))
    outcome.findings = _dedupe(all_findings)
    attach_snippets(outcome.findings, context.project_root or context.code_root)
    outcome.review_info = review_info
    requirements = getattr(loop, "requirements", None)
    outcome.requirements = requirements.rows() if requirements and requirements.checked else []
    fixed_ids = {id(all_findings[j]) for j in sent_to_fix}
    outcome.sent_to_fix = {i for i, f in enumerate(outcome.findings) if id(f) in fixed_ids}
    return outcome


def _failure_count(evidence, problems: list, blocking: list, unmet: list) -> int:
    """What still fails at a check: failing tests of the last run + problems + blocking findings + unmet requirements."""
    last = getattr(evidence, "last_run", None)
    failing = int(getattr(last, "failures", 0) or 0) if last is not None else 0
    return failing + len(problems) + len(blocking) + len(unmet or [])


def _previous_count(evidence, count: int) -> list[int]:
    """
    The count before the last test run, at the first check of the coordinator (the fix rounds of the verification
    gate inside the loop happened before it): the failing tests of the run before, with today's other problems.
    """
    runs = list(getattr(evidence, "test_runs", None) or [])
    if len(runs) < 2:
        return []
    return [max(0, count - runs[-1].failures + runs[-2].failures)]


def _extend_fix_rounds(loop, failure_counts: list[int], *, used: int, base_rounds: int, ceiling: int,
                       round_started: float | None) -> bool:
    """One more fix round beyond the level's (agent.fix_rounds_adaptive): levels.extra_fix_round decides."""
    from engine.agents.strategy import strategy_budget

    budget = strategy_budget.gate(loop)
    remaining = budget.remaining() if budget is not None and budget.budget_s > 0 else None
    round_seconds = time.monotonic() - round_started if round_started is not None else None
    if round_seconds is None and budget is not None:
        # No round of the coordinator measured yet (the rounds were the in-loop gate's): the turn so far shared by
        # its runs, an over-estimate of one round (conservative)
        round_seconds = max(0.0, budget.clock() - budget.started) / max(1, used + 1)
    grant, reason = levels.extra_fix_round(used=used, base_rounds=base_rounds, ceiling=ceiling,
                                           failure_counts=failure_counts, round_seconds=round_seconds,
                                           remaining_s=remaining)
    if reason:
        logger.info("Adaptive fix rounds: %s %s", "extra round granted:" if grant else "stop:", reason)
        _record_decision(loop, "fix_round_budget", ("extra fix round: " if grant else "no extra fix round: ") + reason,
                         granted=grant, failures=failure_counts[-2:], used=used, ceiling=ceiling)
    return grant


def _record_decision(loop, kind: str, text: str, **data) -> None:
    """A decision of the review layer on the Run page of the turn (task_store.py), when the turn is recorded."""
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.decision(kind, text, **data)


async def _check_findings(loop, context, findings: list[Finding], evidence, diff: str, emit) -> None:
    """Re-check of the medium/high reviewer findings (finding_check.py): unconfirmed ones are not sent to fix."""
    from engine.agents.review.finding_check import verify_findings

    if not any(f.blocking for f in findings):
        return
    await emit(stream_events.status(msg("Checking the review findings against the code...")))
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    counts = await verify_findings(findings, root, evidence, ask=getattr(loop, "side_query", None), diff=diff)
    if counts["checked"]:
        logger.info("Review findings re-checked: %d confirmed, %d unverified", counts["confirmed"], counts["unverified"])
        _record_decision(loop, "finding_check", f"review findings re-checked: {counts['confirmed']} confirmed, "
                         f"{counts['unverified']} unverified (not sent to fix)", **counts)


def _dedupe(findings: list[Finding]) -> list[Finding]:
    # The latest copy of a finding wins (kept at the place of the first): one still there after the last round is
    # open, not "sent to fix"
    latest: dict[tuple[str, str], Finding] = {}
    for finding in findings:
        latest[(finding.evidence, finding.message[:80])] = finding
    return list(latest.values())


# Claims that assert the task is done (claims.py kinds): "I ran the tests" alone is not a claim of success
DONE_CLAIMS = {"tests_pass", "fixed", "verified", "build_ok", "complete"}


async def attach_card(services: service_views.ConversationStorage, conversation_id: str, card: dict, emit) -> None:
    """The card goes with the last answer of the turn (it reappears when the chat is reloaded)."""
    messages = services.conversations.list_messages(conversation_id)
    last_assistant = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    if last_assistant:
        services.conversations.append_attachment(last_assistant["id"], card)
    await emit(stream_events.attachment(card))


async def finish_coding_turn(loop, context, *, transcript=None, user_text: str, final_text: str, model_name: str,
                             level: str, emit, modified: bool, **options) -> TurnReview:
    """
    The whole end of a coding turn: review rounds (only when files changed), claim check, correction block,
    verification card. Never raises: a failure of the review layer leaves the answer as it is.
    """
    services = context.services
    conversation_id = context.conversation_id
    outcome = TurnReview(final_text, level)
    try:
        if modified and level != levels.OFF:
            outcome = await review_coding_turn(loop, context, user_text=user_text, final_text=final_text,
                                               model_name=model_name, level=level, emit=emit, **options)
        if level == levels.OFF:
            return outcome
        if outcome.ripple is None and getattr(loop, "modified_files", None) and not getattr(loop, "closed_by_system", False):
            # No review rounds (fast effort, plan...): the ripple checklist is only reported in the card
            outcome.ripple = await _ripple_report(loop, context, options.get("ripple_fn"))
        evidence = outcome.evidence or collect_evidence(loop, verification=_session_of(loop, options.get("verification")))
        outcome.evidence = evidence
        command_checks = []
        if getattr(loop, "intent", None) is not None and not getattr(loop, "closed_by_system", False):
            # Commands quoted in the request: the results of the review rounds, or a report-only run (no rounds)
            from engine.coding.verification import intent_checks
            command_checks = await _command_checks(loop, context, emit)
            intent_checks.annotate_evidence(evidence, command_checks)
            if not (modified and level != levels.OFF):
                outcome.findings = list(outcome.findings) + intent_checks.findings_of(command_checks)
        requirements = getattr(loop, "requirements", None)
        if requirements and not requirements.checked:
            # No review rounds ran (nothing changed, fast effort, stopped turn): deterministic checks only, report only
            await check_turn_requirements(loop, context, evidence, diff_fn=options.get("diff_fn"), judge=False)
        if requirements and requirements.checked:
            outcome.requirements = requirements.rows()
            await emit(stream_events.attachment(requirements.card(f"requirements-{new_id()}")))   # live panel update
        outcome.claims = check_claims(outcome.final_text, evidence)
        if requirements and requirements.checked:
            outcome.claims.extra = requirements.correction_lines()
        outcome.claims.extra += [item["text"] for item in evidence.check_crashes if item.get("text")]
        if getattr(loop, "intent", None) is not None:
            from engine.coding.verification import intent_checks
            if command_checks:
                outcome.requirements = list(outcome.requirements) + intent_checks.card_rows(command_checks,
                                                                                            outcome.requirements)
                outcome.claims.extra += intent_checks.report_lines(command_checks)
            outcome.claims.extra += intent_checks.measurement_lines(loop)     # P10: non-blocking report line
        outcome.correction = outcome.claims.correction_block(getattr(context, "language", None))
        if outcome.correction:
            logger.info("Claim check: %d claims not supported by the evidence", len(outcome.claims.corrections))
            if transcript is not None:
                message_id = new_id()
                await emit(stream_events.message_start(message_id, model_name))
                await emit(stream_events.token(outcome.correction))
                saved = transcript.add_assistant(outcome.correction, "", [], model_name, message_id)
                await emit(stream_events.message_end(saved))
        card = build_card(level=level, evidence=evidence, findings=outcome.findings,
                          sent_to_fix=outcome.sent_to_fix, problems=outcome.problems,
                          claims=outcome.claims, todos_unfinished=unfinished_todos(conversation_id),
                          skipped=outcome.skipped, rounds=outcome.rounds,
                          max_rounds=max(levels.fix_rounds_for(level), outcome.rounds),
                          review=outcome.review_info, requirements=outcome.requirements)
        ripple_rows = outcome.ripple.rows(outcome.ripple_sent) if outcome.ripple is not None else []
        from engine.coding.assist.loop_hooks import card_rows as assist_card_rows
        ripple_rows += assist_card_rows(loop)          # files changed outside the request (kind "scope", never blocking)
        card["ripple"] = ripple_rows
        if any(row["blocking"] for row in ripple_rows) and card["status"] != "issues":
            card["status"] = "issues"                  # a missing dependency declaration / i18n key is still open
        if modified:                               # CA-3: the evidence bound to the tree it was proven on
            from engine.coding.verification import proof as proof_block
            root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
            try:
                card["proof"] = await asyncio.to_thread(proof_block.build, card,
                                                        _session_of(loop, options.get("verification")), root)
            except Exception as exc:               # the proof is an extra: the card stays
                logger.warning("Proof block not built: %s", exc, exc_info=True)
            recorder = getattr(loop, "task_recorder", None)
            if recorder is not None and card.get("proof"):
                recorder.set_part("proof", card["proof"])
        if modified or card_worth_showing(card) or ripple_rows:
            outcome.card = card
            await attach_card(services, conversation_id, card, emit)
    except Exception as exc:                       # the review layer is an extra: the answer stays
        logger.warning("Review layer failed: %s", exc, exc_info=True)
        record_check_crash(loop, "review layer", exc)     # "not verified" (delivery report, trace), never a clean finish
    try:
        loop.turn_review = outcome                 # read by the delivery report (delivery.py)
    except AttributeError:
        pass
    _record_outcome(loop, outcome)
    return outcome


def claims_state(claims: ClaimReport | None) -> dict | None:
    """
    The claim-check outcome kept in the task state (part "claims"; the benchmark reads it): claimed_done = the
    final report asserts success (tests pass, fixed, verified, build ok), whatever the evidence says; verified = it
    does AND every such claim is supported by the evidence (never with zero test results: claims.judge).
    """
    if claims is None:
        return None
    rows = [{"kind": c.kind, "status": c.status, "sentence": c.sentence[:160]} for c in claims.claims]
    done = [c for c in claims.claims if c.kind in DONE_CLAIMS]
    return {"claimed_done": bool(done), "verified": bool(done) and all(c.status == "supported" for c in done),
            "supported": sum(1 for c in claims.claims if c.status == "supported"),
            "unsupported": sum(1 for c in claims.claims if c.status == "unsupported"),
            "contradicted": sum(1 for c in claims.claims if c.status == "contradicted"),
            "claims": rows[:8]}


def _record_outcome(loop, outcome: TurnReview) -> None:
    """Task state (claims) and trace (problem events) of a coding turn that ended badly. Never raises."""
    try:
        recorder = getattr(loop, "task_recorder", None)
        state = claims_state(outcome.claims)
        if recorder is not None and state is not None:
            recorder.set_part("claims", state)
        trace = getattr(loop, "trace", None)
        if trace is None:
            return
        if state and state["contradicted"]:
            trace.event("claims_contradicted", f"{state['contradicted']} claims of the report contradicted by the evidence")
        sent = outcome.sent_to_fix or set()
        open_findings = [f for i, f in enumerate(outcome.findings or []) if getattr(f, "blocking", False) and i not in sent]
        if open_findings:
            trace.event("blocking_findings_left", f"{len(open_findings)} blocking findings still open at the end")
        trace.flush()                                # the end-of-turn checks are written with the turn
    except Exception as exc:
        logger.debug("Outcome of the coding turn not recorded: %s", exc)
