"""
The report of a merge of isolated runs: per run, merged / merged with resolved conflicts (each file and how) / left
for the user (why, with the conflict). text() is what the model reads; to_dict() what the interface shows (the reasons
carry their msg() key and parameters, so the card translates them).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.core.i18n import localization_fields

MERGED, RESOLVED, LEFT = "merged", "merged_resolved", "left"

# How a file got into the project (the interface translates the same words: arena_card.js MERGE_HOW)
AS_IS, GIT_MERGE, TEXT_MERGE, UNION_KEYS, UNION_LINES, REBUILT, MODEL = (
    "applied as is", "3-way merge (git)", "3-way merge", "union of keys", "union of lines",
    "rebuilt by the project's command", "resolved by the model, both intents kept")
RESOLVED_HOW = (UNION_KEYS, UNION_LINES, REBUILT, MODEL)
CONFLICT_CHARS = 1200


@dataclass
class FileMerge:
    path: str
    how: str


@dataclass
class RunOutcome:
    run_id: str
    task: str
    status: str = LEFT
    files: list[FileMerge] = field(default_factory=list)
    reason: str = ""                                 # LEFT: why (a msg(): translated by the interface)
    conflict: str = ""                               # LEFT: the conflict as the model / the user should see it
    tests: str = ""                                  # the tests run after the merge (a msg(); "" = not asked)
    note: str = ""

    def to_dict(self) -> dict:
        return {"run_id": self.run_id, "task": self.task, "status": self.status,
                "files": [{"path": f.path, "how": f.how} for f in self.files], "reason": str(self.reason),
                **localization_fields(self.reason, "reason_"), "conflict": self.conflict[:CONFLICT_CHARS],
                "tests": str(self.tests), **localization_fields(self.tests, "tests_"), "note": str(self.note),
                **localization_fields(self.note, "note_")}


@dataclass
class MergeReport:
    project: str
    engine: str = ""                                 # git merge-file | 3-way text merge
    order: list[str] = field(default_factory=list)
    outcomes: list[RunOutcome] = field(default_factory=list)
    checkpoint_id: int | None = None

    @property
    def merged(self) -> list[RunOutcome]:
        return [outcome for outcome in self.outcomes if outcome.status != LEFT]

    @property
    def left(self) -> list[RunOutcome]:
        return [outcome for outcome in self.outcomes if outcome.status == LEFT]

    def to_dict(self) -> dict:
        return {"project": self.project, "engine": self.engine, "order": self.order,
                "checkpoint_id": self.checkpoint_id, "outcomes": [outcome.to_dict() for outcome in self.outcomes]}

    def text(self) -> str:
        """The report for the model and the user (facts only, the order of the merge)."""
        lines = [f"Merge of {len(self.outcomes)} isolated runs into {self.project} ({self.engine or 'nothing merged'}), "
                 f"one at a time in this order: {', '.join(self.order)}."]
        for outcome in self.outcomes:
            head = {MERGED: "MERGED", RESOLVED: "MERGED WITH RESOLVED CONFLICTS", LEFT: "LEFT FOR THE USER"}[outcome.status]
            lines.append(f"\n{head}: run {outcome.run_id} ({outcome.task[:120]})")
            lines += [f"- {item.path}: {item.how}" for item in outcome.files]
            if outcome.tests:
                lines.append(f"- tests: {outcome.tests}")
            if outcome.note:
                lines.append(f"- note: {outcome.note}")
            if outcome.status == LEFT:
                lines.append(f"- why: {outcome.reason}")
                if outcome.conflict:
                    lines.append(f"- conflict:\n{outcome.conflict[:CONFLICT_CHARS]}")
        if self.merged and self.checkpoint_id is not None:
            lines.append(f"\nRestore point {self.checkpoint_id}: undo_changes takes back every merged run at once. "
                         "Nothing was committed.")
        if self.left:
            lines.append("The runs left for the user were not applied (their files are untouched); their cards still "
                         "offer apply or discard.")
        return "\n".join(lines)
