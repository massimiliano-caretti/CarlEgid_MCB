"""
The structured outcome of a sub-agent run (I184) and the header the main agent reads above the report.

Before, delegate_task returned "Report of the X agent:\n<text>": the stop reason, the steps and the failed tools were
lost, and a run that hit its step limit came back with the notice "I reached the limit of 20 steps..." as its report,
which a small orchestrator could present as done. The header states the status in words the model cannot miss and
tells it what to do with an incomplete run. agent.delegation_acceptance: false = the old text, byte-identical.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FINISHED, STEP_LIMIT, STUCK, QUESTION, ERROR, NO_MODEL = "finished", "step_limit", "stuck", "question", "error", "no_model"
# A run of a chat turn stopped by the turn's time budget (agent.chat_turn_seconds, loop/chat_budget.py): the loop's
# stop_reason stays "step_limit" (task store, labels), the outcome tells the true reason (live 2026-11-17: "stopped at
# its step limit · 5/16 steps" for a researcher stopped by the 300 s of the turn)
TIME_LIMIT = "time_limit"
STATUS_OF_STOP = {"": FINISHED, "finished": FINISHED, "step_limit": STEP_LIMIT, "stuck": STUCK, "strategy_stop": STUCK,
                  "question": QUESTION, "error": ERROR}
STATUS_TEXT = {
    FINISHED: "COMPLETE",
    STEP_LIMIT: "INCOMPLETE (stopped at its step limit)",
    TIME_LIMIT: "INCOMPLETE (stopped at the time limit of the chat turn, not at its step limit)",
    STUCK: "INCOMPLETE (stuck: no progress)",
    QUESTION: "WAITING (it asked the user a question)",
    ERROR: "FAILED (model errors)",
    NO_MODEL: "FAILED (no model with tool support)",
}
MAX_PROBLEMS = 4


@dataclass
class SpecialistOutcome:
    agent: str
    report: str = ""
    files: list[Path] = field(default_factory=list)
    status: str = FINISHED
    steps: int = 0
    max_steps: int = 0
    model: str = ""
    seconds: float = 0.0
    tool_calls: int = 0
    failed_calls: int = 0
    failed_reads: int = 0                 # failed calls of the tools that read sources (SOURCE_TOOLS): nothing obtained
    computed: bool | None = None          # domain agents: one of their computing tools succeeded (None = not judged)
    sourced: bool = False                 # a tool that reads sources (web, files, documents) succeeded
    run_id: str = ""
    kind: str = "specialist"              # specialist | domain | custom | explorer
    retried: bool = False
    accepted: bool | None = None          # acceptance check: None = not checked (or could not verify: unverified)
    problems: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)   # checks that gave no verdict (crashed, unreadable): why
    helper_of: str = ""                   # nested delegation: the caller agent (depth 2)
    question: str = ""                    # WAITING: the question the run asked the user (ask_user)
    choices: list[str] = field(default_factory=list)                 # ...and its clickable options
    choice_previews: list[str] | None = None
    choice_questions: list[dict] | None = None   # ...in full (ask_user: recommended option, descriptions, multi)
    last_call: bool = False               # a chat turn: this agent is not asked again (helpers.repeat_refusal)

    @property
    def complete(self) -> bool:
        return self.status == FINISHED and self.accepted is not False

    @property
    def not_verified(self) -> bool:
        """Finished with no problem found, but a check of the acceptance could not give a verdict: never clean."""
        return self.complete and self.accepted is not True and bool(self.unverified)

    def header(self, resumable: bool = False) -> str:
        """The lines above the report: status, steps, tool errors, what to do when it is not complete."""
        status = STATUS_TEXT.get(self.status, self.status.upper())
        if self.status == FINISHED and self.accepted is False:
            status = "DONE BUT NOT ACCEPTED (the acceptance check found problems)"
        elif self.not_verified:
            status = "DONE BUT NOT VERIFIED (a check of the acceptance could not give a verdict)"
        elif self.status == TIME_LIMIT and self.seconds:
            status = f"{status[:-1]}, after {round(self.seconds)} s)"
        parts = [f"agent {self.agent}", f"status {status}"]
        if self.run_id:
            parts.insert(1, f"run {self.run_id}")
        if self.max_steps:
            parts.append(f"{self.steps}/{self.max_steps} steps")
        parts.append(f"{self.tool_calls} tool calls ({self.failed_calls} failed)")
        if self.retried:
            parts.append("retried once")
        lines = ["[Delegation outcome] " + " · ".join(parts)]
        if self.problems:
            lines.append("Problems: " + "; ".join(self.problems[:MAX_PROBLEMS]))
        if self.unverified:
            lines.append("Not verified: " + "; ".join(self.unverified[:MAX_PROBLEMS]))
        if self.status == QUESTION and self.question:
            lines.append("The user now sees this question with its options and the turn ends here: do not answer for "
                         "the user; their reply continues this same run.")
        elif self.not_verified:
            lines.append("Do NOT present this result as checked: tell the user it could not be verified, or verify "
                         "it yourself with your tools.")
        elif not self.complete and self.status != QUESTION:
            advice = ("Do NOT present this as done: tell the user what is missing, or delegate the missing part again "
                      "with a narrower task")
            if self.last_call and self.status not in (ERROR, NO_MODEL):
                return "\n".join([*lines, "Do NOT present this as done and do not ask this agent again in this turn: "
                                           "answer now with what it found and tell the user what is missing."])
            if resumable and self.run_id:
                advice += f" (delegate_task with continue='{self.run_id}' continues this same run)"
            lines.append(advice + ".")
        elif resumable and self.run_id:
            lines.append(f"A follow-up question to this agent: delegate_task with continue='{self.run_id}'.")
        return "\n".join(lines)

    def text_for_model(self, resumable: bool = False) -> str:
        return f"{self.header(resumable)}\nReport of the {self.agent} agent:\n{self.report}"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["files"] = [str(path) for path in self.files]
        data["report"] = self.report[:300]
        data["seconds"] = round(self.seconds, 1)
        return data


def counts(tool_log: list[tuple[str, bool]]) -> tuple[int, int]:
    """(tool calls, failed tool calls) of a loop's tool log."""
    return len(tool_log), sum(1 for _, ok in tool_log if not ok)


def failed_reads(tool_log: list[tuple[str, bool]]) -> int:
    """
    The failed calls of the tools that read sources (a denied or missing file, a page that did not load): such a
    failure obtained nothing. A failed run_tests / run_shell is not counted: failing tests or an error message are
    themselves the result a task may ask for.
    """
    return sum(1 for name, ok in tool_log if not ok and name in SOURCE_TOOLS)


def computed_with(tool_log: list[tuple[str, bool]], computing: set[str] | None) -> bool | None:
    """True when one of the computing tools succeeded; None when the agent has no computing tools to judge by."""
    if not computing:
        return None
    return any(ok and name in computing for name, ok in tool_log)


SOURCE_TOOLS = frozenset({"web_search", "fetch_webpage", "view_webpage", "read_file", "inspect_file", "download_file",
                          "search_documents", "deep_research", "ocr_document", "read_email"})


def sourced_from(tool_log: list[tuple[str, bool]]) -> bool:
    """True when a tool that reads sources succeeded (numbers may then be quoted, not computed)."""
    return any(ok and name in SOURCE_TOOLS for name, ok in tool_log)


def _status(loop: Any) -> str:
    status = STATUS_OF_STOP.get(str(getattr(loop, "stop_reason", "") or ""), ERROR)
    return TIME_LIMIT if status == STEP_LIMIT and getattr(loop, "_closed_by_time", False) is True else status


def from_loop(agent: str, loop: Any, report: str, files: list[Path], *, seconds: float = 0.0, run_id: str = "",
              kind: str = "specialist", computing: set[str] | None = None, model: str = "") -> SpecialistOutcome:
    """The outcome of a finished AgentLoop run."""
    tool_log = list(getattr(loop, "tool_log", []) or [])
    calls, failed = counts(tool_log)
    config = getattr(loop, "_config", None)
    asked = getattr(loop, "question", None)
    asked = asked if isinstance(asked, dict) else {}            # the question that closed the run (WAITING)
    return SpecialistOutcome(
        agent=agent, report=report or "", files=list(files), steps=int(getattr(loop, "steps", 0) or 0),
        status=_status(loop),
        max_steps=int(getattr(config, "max_steps", 0) or 0), model=model, seconds=seconds, tool_calls=calls,
        failed_calls=failed, failed_reads=failed_reads(tool_log), computed=computed_with(tool_log, computing), sourced=sourced_from(tool_log),
        run_id=run_id, kind=kind, question=str(asked.get("text") or ""), choices=list(asked.get("choices") or []),
        choice_previews=asked.get("previews"), choice_questions=asked.get("questions"))
