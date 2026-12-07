"""
Acceptance check of a sub-agent run and its one retry (I184, D53).

Deterministic first (no model call):
  - the run did not finish (step limit, stuck, model errors);
  - an empty report;
  - files it produced that do not exist or are empty, absolute paths its report cites that do not exist;
  - a run with nothing to show: its report refuses, asks back or only promises, or it made no tool call (or only failed
    reads of sources) on a task that needs one (engine/agents/delegation/no_work.py);
  - a domain agent ("numbers come from your tools, never made up") whose report gives several decimal numbers while
    none of its computing tools succeeded and it read no source (a figure quoted from a page is not made up);
  - a success criterion of the Intent Contract naming a file type that the DELEGATED TASK also names, and that the
    run did not produce (the user's overall criteria may belong to the main agent's part of the work).
Then, only when that passes, the task is not trivial and the effort is normal or higher: ONE side question on the
sub-agent's own loop (AgentLoop.side_query: its prompt cache is reused) - "does the report satisfy the task?".
Every check has three outcomes (engine/agents/review/verdict.py): passed, failed (its problems), could not verify (the
domain's report_check crashed, the side question failed or its answer is not a valid verdict). "Could not verify" is
never a pass: the run is not accepted as checked (accepted None, outcome.unverified says why, header "NOT VERIFIED").

A failed check gets ONE retry as a continuation of the same run (AgentLoop.continue_with) with the problems as a note;
never with fast effort (agent.delegation_retry auto), never for a question to the user or a run without a model.
Problems found only by the domain's report_check are in the report's TEXT (rows, figures, lines its tools already
wrote): the note then says to rewrite from the results above, not to call tools again (live 2026-11-15: told "fix them
with your tools", a run that had finished searched again for its 5 retry steps and stopped at the limit), and a retry
that stops without fixing anything never replaces the finished report it was meant to improve (kept_outcome).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Iterable

from engine.agents.delegation.no_work import no_work_problems
from engine.agents.delegation.outcome import (ERROR, FINISHED, NO_MODEL, QUESTION, STEP_LIMIT, STUCK, TIME_LIMIT,
                                              SpecialistOutcome)
from engine.agents.review.verdict import Verdict, could_not_verify, exception_reason, parse_model_verdict

logger = logging.getLogger(__name__)

# Tools that compute (a domain agent's own tools are added per run); reading tools never count as computing
GENERIC_COMPUTING = frozenset({"run_python", "python_session", "julia_session", "run_shell", "shell_session", "math",
                               "run_r", "r_session"})
NON_COMPUTING = frozenset({"web_search", "fetch_webpage", "view_webpage", "read_file", "list_directory", "inspect_file",
                           "search_documents", "show_to_user", "update_working_memory", "recall", "find_files",
                           "download_file", "locate_me", "ask_user", "write_file"})
DECIMAL = re.compile(r"(?<![\w.,])\d+[.,]\d+(?![\w.,]*\d)")
MIN_UNCOMPUTED_NUMBERS = 2
CITED_PATH = re.compile(r"(?:(?<=[\s`'\"(])|^)(/[^\s`'\"()<>]+?\.[A-Za-z0-9]{1,8})(?=[\s`'\")<>,;:]|\.?\s|\.?$)",
                        re.MULTILINE)
MAX_CITED = 3
FILE_TYPES = ("pdf", "docx", "xlsx", "pptx", "csv", "png", "svg", "jpg", "mp3", "wav", "mp4", "epub", "html", "tex",
              "gcode", "stl", "ics", "json", "kml", "gpx", "fit", "mid")
MIN_JUDGED_WORDS = 30
JUDGED_EFFORTS = ("normal", "deep", "heavy")
RETRY_MIN_STEPS = 4
JUDGE_REQUEST = (
    "[Automatic acceptance check, not written by the user] Act now as the reviewer of your own work. Do NOT call "
    "tools. Does your final report fully satisfy the task you were given (the delegated task at the start; the "
    "user's context below it is background, not extra work): every part of it, the files it asked for, numbers "
    "computed with your tools? Be practical: report only real and important problems.\n"
    'Reply ONLY with JSON: {"ok": true|false, "problems": ["concrete problem 1", ...]}'
)
RETRY_NOTE = (
    "[Acceptance check of your work, not written by the user] Your run is not accepted yet:\n{problems}\n"
    "Fix these problems now with your tools (you have {steps} more steps), then write the complete final report again."
)
REWRITE_NOTE = (
    "[Acceptance check of your work, not written by the user] Your report is not accepted yet:\n{problems}\n"
    "What is missing is already in the results of your tools above: do NOT call tools again. Write the complete final "
    "report again now, with these problems fixed."
)
REWRITE_REQUEST = (
    "[Automatic acceptance check, not written by the user] Your final report is not accepted yet:\n{problems}\n"
    "What is missing is already in the results of your tools above. Do NOT call tools. Reply ONLY with the complete "
    "final report again, with these problems fixed, in the same language as before."
)
RETRY_STOPPED = "its retry stopped before it fixed them ({reason})"
STATUS_PROBLEMS = {
    STEP_LIMIT: "it stopped at its step limit before finishing",
    TIME_LIMIT: "the time of the chat turn ran out before it finished",
    STUCK: "it got stuck (no progress) before finishing",
    ERROR: "the model calls failed",
}


def computing_tools(own: set[str], allowed: set[str]) -> set[str]:
    """The tools whose success counts as a computed result for an agent: its own and allowed tools, minus readers."""
    return (set(own) | set(allowed) | GENERIC_COMPUTING) - NON_COMPUTING


def _file_problems(files: list[Path], report: str) -> list[str]:
    problems = []
    for path in files:
        if not path.exists():
            problems.append(f"the file {path.name} is reported as produced but does not exist")
        elif path.is_file() and path.stat().st_size == 0:
            problems.append(f"the file {path.name} is empty")
    known = {str(path) for path in files}
    missing = []
    for match in CITED_PATH.finditer(report or ""):
        cited = match.group(1).rstrip(".,;:")
        if cited not in known and not Path(cited).exists() and cited not in missing:
            missing.append(cited)
    if missing:
        problems.append("the report cites files that do not exist: " + ", ".join(missing[:MAX_CITED]))
    return problems


def _names_type(text: str, kind: str) -> bool:
    return re.search(rf"(?<![\w]){kind}(?![\w])", text.lower()) is not None


def _criteria_problems(criteria: list[str], files: list[Path], task: str) -> list[str]:
    produced = {path.suffix.lower().lstrip(".") for path in files}
    problems = []
    for criterion in criteria:
        for kind in FILE_TYPES:
            if _names_type(criterion, kind) and _names_type(task, kind) and kind not in produced:
                problems.append(f"the user wants a .{kind} file and the run produced none")
                break
    return problems


def deterministic_problems(outcome: SpecialistOutcome, *, criteria: list[str] | None = None, task: str = "",
                           numbers_must_be_computed: bool = False, attachments: Iterable[Any] = (),
                           pictures_read: bool = False) -> list[str]:
    """The problems found without a model ([] = nothing found). attachments: the files of the turn's brief."""
    problems = []
    if outcome.status in STATUS_PROBLEMS:
        problems.append(STATUS_PROBLEMS[outcome.status])
    if not (outcome.report or "").strip():
        problems.append("the report is empty")
    if outcome.status == FINISHED:
        problems += no_work_problems(outcome.report, outcome.tool_calls, task, attachments, pictures_read,
                                     outcome.failed_reads)
    problems += _file_problems(outcome.files, outcome.report)
    if (numbers_must_be_computed and outcome.computed is False and not outcome.sourced
            and len(DECIMAL.findall(outcome.report or "")) >= MIN_UNCOMPUTED_NUMBERS):
        problems.append("the report gives numbers but none of your computing tools ran successfully: compute them "
                        "with your tools, never by hand")
    problems += _criteria_problems(list(criteria or []), outcome.files, task)
    return problems


def worth_judging(task: str, effort: str, criteria: list[str] | None = None) -> bool:
    """The side question is asked only for non-trivial tasks with effort normal or higher."""
    return str(effort or "normal") in JUDGED_EFFORTS and (bool(criteria) or len(str(task or "").split()) >= MIN_JUDGED_WORDS)


async def judged_verdict(loop: Any) -> Verdict:
    """The sub-agent's own verdict on its report (one side question): passed, failed or could not verify."""
    try:
        return parse_model_verdict(await loop.side_query(JUDGE_REQUEST, max_answer_tokens=300))
    except Exception as exc:                              # never a reason to fail the delegation, never a pass either
        logger.info("Acceptance side question failed: %s", exc)
        return could_not_verify(exception_reason(exc))


def verdict_parts(verdict: Verdict, label: str) -> tuple[list[str], list[str]]:
    """(problems, could-not-verify reasons) of one check's verdict; label names the check in the reason."""
    if verdict.failed:
        return list(verdict.problems)[:4], []
    return [], ([] if verdict.verified else [f"{label}: {verdict.reason}"])


def accepted_value(problems: list[str], unverified: list[str]) -> bool | None:
    """True only when every check gave a verdict and none found a problem; None = could not verify."""
    return False if problems else (None if unverified else True)


def retryable(outcome: SpecialistOutcome) -> bool:
    """A retry can help: not a question to the user, not a run without a model or with failing model calls."""
    return outcome.status not in (QUESTION, NO_MODEL, ERROR)


def retry_steps(max_steps: int) -> int:
    """Steps of the retry: a third of the run's budget, at least RETRY_MIN_STEPS."""
    return max(RETRY_MIN_STEPS, int(max_steps or 0) // 3)


def _listed(problems: list[str]) -> str:
    return "\n".join(f"- {p}" for p in problems)


def retry_note(problems: list[str], steps: int, rewrite: bool = False) -> str:
    """The note of the retry; rewrite: every problem is in the report's text (the results are already there)."""
    return REWRITE_NOTE.format(problems=_listed(problems)) if rewrite else \
        RETRY_NOTE.format(problems=_listed(problems), steps=steps)


def rewrite_request(problems: list[str]) -> str:
    """The side question of a tool-free rewrite (agent.delegation_rewrite_retry)."""
    return REWRITE_REQUEST.format(problems=_listed(problems))


def content_problems(problems: list[str]) -> list[str]:
    """The problems of a report's content: without the ones that only say how the run stopped."""
    stops = set(STATUS_PROBLEMS.values())
    return [problem for problem in problems if problem not in stops]


def kept_outcome(first: SpecialistOutcome, retried: SpecialistOutcome) -> SpecialistOutcome:
    """
    The outcome a retry leaves: the retry's, unless the first run had FINISHED, the retry did not (step or time limit,
    stuck) and it fixed none of the problems: then the finished report stays, with the retry's counts and a problem
    that says the retry stopped. A retry never makes the outcome worse than the run it was meant to fix.
    """
    if first.status != FINISHED or retried.status == FINISHED or \
            len(content_problems(retried.problems)) < len(first.problems):
        return retried
    first.retried = True
    first.steps, first.max_steps, first.seconds = retried.steps, retried.max_steps, retried.seconds
    first.tool_calls, first.failed_calls, first.files = retried.tool_calls, retried.failed_calls, retried.files
    first.failed_reads = retried.failed_reads
    first.computed = retried.computed if retried.computed is not None else first.computed
    first.sourced = first.sourced or retried.sourced
    reason = STATUS_PROBLEMS.get(retried.status, retried.status)
    first.problems = [*first.problems, RETRY_STOPPED.format(reason=reason)]
    first.unverified = list(first.unverified) + [u for u in retried.unverified if u not in first.unverified]
    first.accepted = False
    return first
