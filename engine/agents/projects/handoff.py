"""
The hand-off contract of a project's tasks (PC-7.2): what a role receives and what it gives back.

Every task of a project (engine/agents/projects) goes to a role (planner, implementer, tester, reviewer, bug
reproducer, ...) as a TaskBrief: the goal, the snapshot it starts from (a commit), the files it may change, the tools
it may use, its budget and the criterion that says it succeeded. Every role answers with a RoleResult: a status,
the diff or artefact it produced, the evidence (commands run and their output, tests, screenshots), the blockers,
and the snapshot it actually checked. The coordinator, the board and the integrator read only these two shapes, so a
new role plugs in without changing them.

  TaskBrief.render()            the brief as the role's first message (plain text, stable order, nothing invented)
  RoleResult.from_text(text)    the result block a role writes at the end of its answer (```handoff-result JSON```);
                                no block = status "unclear" with the text kept as the summary, never a guessed "done";
                                evidence= adds what the engine measured itself (the tests it ran)
  RoleResult.to_dict / from_dict, TaskBrief.to_dict / from_dict   the stored form (JSON in the project's tables)
  TaskBrief.inputs              structured inputs a role's code reads (the patch integrator's worker patches); render()
                                names them only, the role's runner turns them into facts (engine/agents/roles)
  RoleResult.artifact_json(kind) the JSON artefact of that kind a role returned (the planner's plan...), or None
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any

# A role's status. "done" only with evidence; "blocked" = needs a decision or a missing condition; "failed" = tried
# and could not; "unclear" = the role gave no result block (never read as done).
STATUSES = ("done", "blocked", "failed", "unclear")
RESULT_FENCE = "handoff-result"
_BLOCK = re.compile(r"```" + RESULT_FENCE + r"\s*\n(.*?)\n```", re.S)
SUMMARY_CHARS = 2000


MET, NOT_MET, OPEN = "met", "not met", "open"
_UNMET = re.compile(r"(not met|unmet|not satisfied|no\b|false\b|fail)", re.I)
_UNCHECKED = re.compile(r"(not (checked|verified|tested|run)|unchecked|unverified|unknown|partial)", re.I)


def _answers(value: Any) -> dict[str, str]:
    """The role's "criteria", an object by number or by text, or a list in order."""
    if isinstance(value, list):
        value = {str(number): item for number, item in enumerate(value, 1)}
    if not isinstance(value, dict):
        return {}
    return {str(key).strip().rstrip("."): " ".join(str(item).split())[:300] for key, item in list(value.items())[:40]}


@dataclass
class Budget:
    """A task's share of the project's budget; 0 = no limit of that kind."""
    seconds: int = 0
    tokens: int = 0
    attempts: int = 1


@dataclass
class TaskBrief:
    task_id: str
    project_id: str
    role: str
    goal: str
    snapshot: str = ""                         # the commit the task starts from ("" = the working tree as it is)
    local_changes: list[str] = field(default_factory=list)  # the folder's uncommitted files that commit includes
    files: list[str] = field(default_factory=list)          # paths, folders ("src/api/") or globs it may change
    tools: list[str] = field(default_factory=list)          # [] = the role's own tools, within the project's rights
    perimeter: list[str] = field(default_factory=list)      # what else limits it: no tool at all, no web (perimeter.py)
    budget: Budget = field(default_factory=Budget)
    success: list[str] = field(default_factory=list)        # acceptance criteria, each checkable
    context: str = ""                          # what earlier tasks gave this one (their summaries), already short
    inputs: dict[str, Any] = field(default_factory=dict)    # structured inputs for the role's code (not rendered)

    def render(self) -> str:
        lines = [f"Task {self.task_id} of project {self.project_id} — role: {self.role}", "", f"Goal: {self.goal}"]
        if self.snapshot:
            lines.append(f"Start from commit: {self.snapshot}" + (
                f" (local changes included: {', '.join(self.local_changes[:12])}"
                + (", ..." if len(self.local_changes) > 12 else "") + ")" if self.local_changes else ""))
        if self.files:
            lines.append("You may change only: " + ", ".join(self.files))
        if self.tools:
            lines.append("Tools allowed: " + ", ".join(self.tools))
        lines += self.perimeter
        limits = [f"{self.budget.seconds} s" if self.budget.seconds else "",
                  f"{self.budget.tokens} tokens" if self.budget.tokens else "",
                  f"{self.budget.attempts} attempt(s)" if self.budget.attempts else ""]
        if any(limits):
            lines.append("Budget: " + ", ".join(x for x in limits if x))
        if self.success:
            lines += ["Done when:"] + [f"{number}. {item}" for number, item in enumerate(self.success, 1)]
        if self.context:
            lines += ["", "From earlier tasks:", self.context]
        if self.inputs:
            lines.append("Structured inputs (read by code): " + ", ".join(sorted(map(str, self.inputs))))
        lines += ["", f"End your answer with a ```{RESULT_FENCE}``` block holding JSON: "
                      '{"status": "done|blocked|failed", "summary": "...", "diff": "...", "artifacts": [...], '
                      '"evidence": [{"kind": "command|test|screenshot|note", "text": "..."}], "blockers": [...], '
                      '"checked_snapshot": "..."' + (', "criteria": {"1": "met|not met|not checked: how you know", ...}'
                                                     if self.success else "") + '}. "done" only with evidence' + (
                          ", and never with a criterion not met." if self.success else ".")]
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskBrief":
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in (data or {}).items() if k in known}
        values["budget"] = Budget(**{k: v for k, v in (values.get("budget") or {}).items()
                                     if k in {f.name for f in fields(Budget)}})
        return cls(**values)


@dataclass
class Evidence:
    kind: str                                   # command | test | screenshot | note
    text: str


@dataclass
class RoleResult:
    status: str
    summary: str = ""
    diff: str = ""
    artifacts: list[str] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    checked_snapshot: str = ""                  # the commit / tree the verdict is about (tester, reviewer)
    criteria: dict[str, str] = field(default_factory=dict)      # "Done when" number -> what the role says of it

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            self.status = "unclear"
        if self.status == "done" and not self.evidence:
            self.status = "unclear"            # never a "done" without evidence (a false "completed" is the worst)

    @classmethod
    def from_text(cls, text: str, evidence: list[Evidence] | None = None) -> "RoleResult":
        """evidence: what the engine itself measured for the task (tests it ran), added to the role's own before
        the "done only with evidence" rule is applied."""
        measured = [{"kind": item.kind, "text": item.text} for item in evidence or []]
        found = _BLOCK.findall(text or "")
        if found:
            try:
                data = json.loads(found[-1])
                if isinstance(data, dict):
                    data = {**data, "evidence": [*(data.get("evidence") or []), *measured]}
                return cls.from_dict(data)
            except (ValueError, TypeError):
                pass
        return cls(status="unclear", summary=(text or "").strip()[:SUMMARY_CHARS],
                   evidence=[Evidence(**item) for item in measured])

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RoleResult":
        data = data if isinstance(data, dict) else {}
        evidence = [Evidence(kind=str(e.get("kind", "note")), text=str(e.get("text", "")))
                    for e in data.get("evidence") or [] if isinstance(e, dict)]
        artifacts = [a if isinstance(a, str) else json.dumps(a, ensure_ascii=False, sort_keys=True)
                     for a in data.get("artifacts") or []]          # a JSON artefact written as an object stays JSON
        return cls(status=str(data.get("status", "unclear")), summary=str(data.get("summary", ""))[:SUMMARY_CHARS],
                   diff=str(data.get("diff", "")), artifacts=artifacts,
                   evidence=evidence, blockers=[str(b) for b in data.get("blockers") or []],
                   checked_snapshot=str(data.get("checked_snapshot", "")), criteria=_answers(data.get("criteria")))

    def criteria_of(self, success: list[str]) -> list[tuple[int, str, str, str]]:
        """[(number, criterion, met | not met | open, the role's words)]: one it did not answer is open, never met."""
        rows = []
        for number, text in enumerate(success, 1):
            said = str(self.criteria.get(str(number)) or self.criteria.get(text) or "").strip()
            state = OPEN if not said or _UNCHECKED.match(said) else NOT_MET if _UNMET.match(said) else MET
            rows.append((number, text, state, said))
        return rows

    def artifact_json(self, kind: str) -> dict[str, Any] | None:
        """The last artefact that is a JSON object with this "kind" (a plan, a reproduction...), or None."""
        for artifact in reversed(self.artifacts):
            try:
                value = json.loads(artifact)
            except (ValueError, TypeError):
                continue
            if isinstance(value, dict) and value.get("kind") == kind:
                return value
        return None
