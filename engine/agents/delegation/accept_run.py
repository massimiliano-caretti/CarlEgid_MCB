"""
The acceptance check of a finished sub-agent run and its ONE retry (engine/agents/delegation/acceptance.py holds the
checks; this module runs them on a live AgentLoop for engine/agents/specialists/specialist_runner.py).

  report_check_of(domain, transcript)   the domain agent's own check of its report against its tools' outputs
  accept(...)                           check, then at most one retry:
      - rewrite retry (agent.delegation_rewrite_retry, off by default): a FINISHED run whose only problems come from
        the report check gets ONE side question without tools that rewrites the report (its tool results are already
        in the transcript), also with fast effort; the rewrite is kept only when the check finds fewer problems,
        and then recorded in the run's transcript (its request, then the report as a final answer), so a later
        continue of the run starts from it;
      - otherwise the continuation with tools (agent.delegation_retry), its note telling a report-text problem from
        missing work, and kept_outcome: a retry that stops without fixing anything keeps the finished report.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from pathlib import Path
from typing import Any

from engine.agents.delegation.acceptance import (accepted_value, deterministic_problems, judged_verdict, kept_outcome,
                                                 retry_note, retry_steps, retryable, rewrite_request, verdict_parts,
                                                 worth_judging)
from engine.agents.delegation.brief import success_criteria
from engine.agents.delegation.budget import turn_effort
from engine.agents.delegation.helpers import remaining_steps
from engine.agents.delegation.options import acceptance_enabled, retry_allowed, retry_mode, RETRY_OFF
from engine.agents.delegation.outcome import FINISHED, SpecialistOutcome
from engine.agents.delegation.outcome import from_loop as outcome_from_loop
from engine.agents.loop import chat_budget
from engine.agents.review.verdict import Verdict, could_not_verify, exception_reason, failed, passed
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

REWRITE_TOKENS = 1500


def report_check_of(domain: Any, transcript: Any):
    """The domain agent's own check of its report against its tools' outputs (None = the agent declares none).
    Its verdict: passed, failed (its problems) or could not verify (it raised): a crash is never a clean report."""
    check = getattr(getattr(domain, "agent", None), "report_check", None)
    if check is None:
        return None

    def run(report: str) -> Verdict:
        try:
            problems = [str(p) for p in check(report or "", transcript.tool_outputs()) or []]
        except Exception as exc:                          # never a reason to fail the delegation, never a pass either
            logger.warning("Report check of %s failed: %s", domain.agent.name, exc)
            return could_not_verify(exception_reason(exc))
        return failed(problems) if problems else passed()
    return run


def rewrite_retry_enabled(settings: Any) -> bool:
    agent = getattr(settings, "agent", None)
    return (getattr(agent, "delegation_rewrite_retry", False) is True and acceptance_enabled(settings)
            and retry_mode(settings) != RETRY_OFF)


def _outcome(first: SpecialistOutcome, loop: Any, report: str, started: float, computing: set[str] | None,
             model: str) -> SpecialistOutcome:
    return outcome_from_loop(first.agent, loop, report, [Path(f["path"]) for f in loop.produced_files],
                             seconds=time.monotonic() - started, run_id=first.run_id, kind=first.kind,
                             computing=computing, model=model)


def _record_rewrite(loop: Any, problems: list[str], report: str) -> None:
    """
    The kept rewrite in the run's transcript as the loop records a final answer (side_query itself saves nothing),
    after the request that asked for it: a later continue of the run sees this report, not the one it replaced.
    """
    transcript = getattr(loop, "_transcript", None)
    if transcript is None:
        return
    note = getattr(transcript, "add_step_note", None)
    if note is not None:
        note(rewrite_request(problems))
    transcript.add_assistant(report, "", [], loop._config.model.name, new_id())
    loop._last_answer_text = report                        # what the run's progress and the next recall read


async def _rewrite(outcome: SpecialistOutcome, loop: Any, problems: list[str], checked) -> SpecialistOutcome:
    """The tool-free rewrite of a finished report; the first outcome (with its problems) when it does not help."""
    try:
        report = (await loop.side_query(rewrite_request(problems), REWRITE_TOKENS, with_tools=False)).strip()
    except Exception as exc:                              # the first report stays, with its problems
        logger.info("Rewrite of the %s report failed: %s", outcome.agent, exc)
        report = ""
    if report:
        rewritten = dataclasses.replace(outcome, report=report, retried=True)
        rewritten.problems, rewritten.unverified, _ = checked(rewritten)
        if len(rewritten.problems) < len(problems):
            rewritten.accepted = accepted_value(rewritten.problems, rewritten.unverified)
            _record_rewrite(loop, problems, report)
            trace = getattr(loop, "_trace", None)
            if trace is not None:
                trace.event("rewrite_retry", f"report rewritten without tools: {len(problems)} -> "
                            f"{len(rewritten.problems)} problems", problem=False)
            return rewritten
    outcome.retried = True
    outcome.accepted = False
    return outcome


async def accept(outcome: SpecialistOutcome, loop: Any, task: str, context: Any, started: float,
                 computing: set[str] | None, model: str, domain: bool, report_check=None) -> SpecialistOutcome:
    """Acceptance check, then ONE retry as a continuation of the same run when it fails and the policy allows it."""
    services: SettingsView = context.services
    turn = getattr(context, "delegation", None)
    criteria = success_criteria(turn.contract()) if turn is not None else []
    effort = turn_effort(context)

    def checked(result: SpecialistOutcome) -> tuple[list[str], list[str], bool]:
        """(problems, could-not-verify reasons, every problem is in the report's text: the report check's only)."""
        found = deterministic_problems(result, criteria=criteria, task=task, numbers_must_be_computed=domain,
                                       attachments=getattr(turn, "attachments", None) or (),
                                       pictures_read=bool(getattr(turn, "readings", None)))
        if report_check is None:
            return found, [], False
        more, unverified = verdict_parts(report_check(result.report), "report check")
        return found + more, unverified, bool(more) and not found and result.status == FINISHED

    problems, unverified, rewrite = checked(outcome)
    if not problems and outcome.status == FINISHED and worth_judging(task, effort, criteria):
        problems, judged = verdict_parts(await judged_verdict(loop), "acceptance judgement")
        unverified += judged
    outcome.problems, outcome.unverified = problems, unverified
    outcome.accepted = accepted_value(problems, unverified)
    if rewrite and rewrite_retry_enabled(services.settings):
        await context.status(msg("Agent {agent}: the result is not accepted yet, one more attempt",
                                 agent=outcome.agent))
        return await _rewrite(outcome, loop, problems, checked)
    # A helper's retry fits in what its caller has left after the steps this run already made (charged at its end)
    remaining = remaining_steps(getattr(context, "delegation_loop", None))
    remaining = None if remaining is None else max(0, remaining - loop.steps)
    chat_steps = chat_budget.retry_steps(loop)             # a chat turn: the retry stays within the run's own budget
    if chat_steps is not None:
        remaining = chat_steps if remaining is None else min(remaining, chat_steps)
    if not (problems and retryable(outcome) and retry_allowed(services.settings, effort) and remaining != 0):
        return outcome
    steps = retry_steps(outcome.max_steps)
    steps = min(steps, remaining) if remaining is not None else steps
    await context.status(msg("Agent {agent}: the result is not accepted yet, one more attempt", agent=outcome.agent))
    before = loop.steps
    report = await loop.continue_with(retry_note(problems, steps, rewrite=rewrite), steps)
    retried = _outcome(outcome, loop, report, started, computing, model)
    retried.retried = True
    # The run's whole budget: in a chat turn the steps it really had (a step limit is then steps == max_steps)
    retried.max_steps = before + steps if chat_steps is not None else outcome.max_steps + steps
    retried.problems, retried.unverified, _ = checked(retried)
    retried.accepted = accepted_value(retried.problems, retried.unverified)
    return kept_outcome(outcome, retried)


__all__ = ["accept", "report_check_of", "rewrite_retry_enabled"]
