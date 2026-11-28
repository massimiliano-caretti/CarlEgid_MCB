"""
Code verification before the final answer (coding mode).

When the agent has changed files, before delivering:
  1. diagnostics (linter) on all the changed files
  2. tests: if the project has them and the agent has not run them after the last
     change, they are run now; if they fail it is a problem
  3. review of the diff by the model with a checklist
     (request satisfied? obvious bugs? code left half-done? missing imports?)
The problems found are returned to the review layer (engine/agents/review/coordinator.py), which gives the agent its
fix rounds. The review is asked as a side question at the end of the conversation of the turn
(AgentLoop.side_query): the backend reuses the prompt cache of the conversation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from engine.agents.review.evidence_port import record_unverified, record_verification_run
from engine.agents.review.verdict import could_not_verify, exception_reason, parse_model_verdict
from engine.coding.analysis.diagnostics import diagnose_file
from engine.coding.strategies.test_runner import plan_tests
from engine.core.i18n import msg
from engine.tools.files.edit import unified_diff
from engine.core.service_views import ModelAccess, PermissionsSandbox

if TYPE_CHECKING:
    from engine.agents.loop.agent_loop import AgentLoop
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)

MAX_REVIEW_DIFF_CHARS = 7000

REVIEW_PROMPT = """You are a demanding but practical code reviewer. Check the changes made for this request.

REQUEST:
{request}

CHANGES (diff):
{diff}

ASSISTANT'S ANSWER:
{answer}

Checklist:
- do the changes really do what was asked, completely?
- are there obvious bugs (logic, edge cases already mentioned in the request, type errors)?
- is there code left half-done (TODO, pass, NotImplementedError, placeholders)?
- is there leftover debug code, TODO or instrumentation (print, breakpoints, timing, commented-out code)?
- does a new helper duplicate a function that already exists in the project?
- are imports missing or are names used that do not exist?
- was something changed that should not have been touched?
Report only real and important problems, concretely (file, what, why).
Answer ONLY with JSON: {{"ok": true|false, "problems": ["..."]}}"""

# Same review, asked at the end of the conversation of the turn (request and answer are already above)
IN_CONTEXT_REVIEW_PROMPT = """[Automatic code review, not written by the user] Act now as a demanding but practical code
reviewer of the changes made in this turn (the user's request and your final answer are above). Do NOT call tools.

CHANGES (diff):
{diff}

Checklist:
- do the changes really do what was asked, completely?
- are there obvious bugs (logic, edge cases already mentioned in the request, type errors)?
- is there code left half-done (TODO, pass, NotImplementedError, placeholders)?
- is there leftover debug code, TODO or instrumentation (print, breakpoints, timing, commented-out code)?
- does a new helper duplicate a function that already exists in the project?
- are imports missing or are names used that do not exist?
- was something changed that should not have been touched?
Report only real and important problems, concretely (file, what, why).
Answer ONLY with JSON: {{"ok": true|false, "problems": ["..."]}}"""

async def verify_code(loop: "AgentLoop", context: "ToolContext", request: str, answer: str, model_name: str,
                      review: bool = True) -> list[str]:
    """
    Problems found in the changes of the turn (empty list = everything is fine).
    review=False skips the side-question review of the diff (the independent reviewer of
    engine/agents/review/ does it instead, at the standard and thorough verification levels).
    """
    problems: list[str] = []
    for path in loop.modified_files:
        if path.exists():
            problems += [f"{path.name}: {line}" for line in await diagnose_file(path)]

    root = context.code_root
    # the framework detection walks the project: in a thread, not on the event loop (review 2026-10-29)
    if loop.modified_files and await asyncio.to_thread(plan_tests, root, "", "python", root / ".x") is not None:
        if not loop.tests_after_last_edit:
            from engine.tools.code.tests import RunTestsTool
            await context.status(msg("Verification: running the project's tests"))
            result = await RunTestsTool().run({}, context)
            record_verification_run(loop, result.output, result.ok)      # evidence of the turn (claim checker, card)
            if not result.output.startswith("ERROR"):
                loop.last_test_ok, loop.tests_after_last_edit = result.ok, True
            if not result.ok:
                problems.append(f"The project's tests fail after the changes:\n{result.output[:2500]}")
        elif loop.last_test_ok is False:
            problems.append("The last test run failed and was not fixed.")

    if not review:
        return problems
    review_problems = await _review_diff(context, request, answer, model_name, ask=getattr(loop, "side_query", None),
                                         loop=loop)
    return problems + review_problems


def turn_diff(context: "ToolContext", max_chars: int = MAX_REVIEW_DIFF_CHARS) -> str:
    """Unified diff of the files changed in the current turn (from its restore point), cut to max_chars."""
    services: PermissionsSandbox = context.services
    store = services.checkpoints
    changes = store.turn_changes(context.conversation_id) if store else []
    root = context.project_root
    diffs = []
    for path, original in changes:
        try:
            current = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
        except OSError as exc:                            # unreadable now (permissions, a folder): not in the diff
            logger.debug("Changed file not read for the review diff: %s", exc)
            continue
        try:
            name = str(path.relative_to(root)) if root else path.name
        except ValueError:
            name = path.name
        diffs.append(unified_diff(original or "", current, name))
    return "\n\n".join(d for d in diffs if d)[:max_chars]


async def _review_diff(context: "ToolContext", request: str, answer: str, model_name: str, ask=None,
                       loop=None) -> list[str]:
    """
    ask: side question to the main model in the conversation of the turn (prompt cache reused). The problems found;
    a review that gives no valid verdict is recorded on the loop as "not verified" (card), never read as clean.
    """
    diff_text = turn_diff(context)
    if not diff_text:
        return []
    await context.status(msg("Verification: reading the changes again"))
    try:
        if ask is not None:
            content = await ask(IN_CONTEXT_REVIEW_PROMPT.format(diff=diff_text))
        else:
            prompt = REVIEW_PROMPT.format(request=request[:2500], diff=diff_text, answer=answer[:2000])
            services: ModelAccess = context.services
            reply = await services.ollama.chat(model_name, [{"role": "user", "content": prompt}], think=False,
                                                       options={"temperature": 0.1})
            content = reply.get("content", "")
        verdict = parse_model_verdict(content)
    except Exception as exc:
        logger.warning("Diff review failed: %s", exc)
        verdict = could_not_verify(exception_reason(exc))
    if not verdict.verified:
        logger.info("Diff review: could not verify (%s)", verdict.reason)
        if loop is not None:
            record_unverified(loop, "diff review", verdict.reason)
        return []
    return list(verdict.problems)[:6]
