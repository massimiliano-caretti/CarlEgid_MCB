"""
Harness-driven sequential decomposition of a multi-file coding task (agent.sequential_decomposition, off by default).

The measured traces show that the models never split a multi-file task by themselves (no delegate_task, no plan
followed file by file): they read everything, then edit in bursts and lose track of what is left. Here the HARNESS
splits it, deterministically and without a model call, and walks the turn through the parts one after the other in
the SAME agent loop (one GPU, one cache slot: no sub-agent with a fresh context, the chat's prompt stays the prefix of
every step; the notes are appended like every step note):

  plan     the files the request names (engine/agents/modes/requirements.py files_in), mapped to files of the open project
           (engine/coding/analysis/localization/ map_to_repo), without the ones the request protects ("... without changing
           b.py"); at least MIN_PARTS files (else nothing happens), at most MAX_PARTS. Order: the order of the
           request, then a file imported by another part before it (Python imports, plain text match; a cycle keeps the
           request's order), test files last
  start    one note before the first step: the numbered parts and "now part 1 only"
  progress after every successful file change (agent loop, tool results) the changed file's part is done; when the
           CURRENT part is done one note names the next part not done yet; when every part is done one note asks to
           verify the whole change. Files outside the plan change nothing; a part edited early simply counts as done
  never    for fast effort, Plan first, lean turns, resumed turns, sub-agents, a turn whose safe mode already changed
           files, or a request without at least two project files

Decision of the run ("sequential_parts" event with the parts) and a trace event at every note.
Design note: sub-agents per part (team_mode.py / delegate_task) would give each part a fresh context but cost a
cold prompt per part on one slot and lose the turn's evidence; they stay the model's (or the user's) choice.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

logger = logging.getLogger(__name__)

AUTO, OFF = "auto", "off"
MIN_PARTS = 2
MAX_PARTS = 8
MAX_SCAN_FILES = 20000
IMPORT_BYTES = 200_000                              # a part larger than this is not scanned for imports

PLAN_NOTE = ("[Harness plan] This task changes {count} files. Work on them ONE AT A TIME, in this order, finishing each "
             "before starting the next (read it, change it, check it):\n{parts}\nNow: part 1 of {count}, {first}. "
             "Change only this file until its part is done.")
NEXT_NOTE = ("[Harness plan] Part {done} ({file}) has been changed. Next: part {number} of {count}, {next}. Read it "
             "before changing it.")
ALL_NOTE = ("[Harness plan] Every planned file has been changed ({files}). Now verify the whole change (run the tests "
            "or the program) before answering.")


def mode(settings: Any) -> str:
    value = str(getattr(getattr(settings, "agent", None), "sequential_decomposition", OFF) or OFF).strip().lower()
    return AUTO if value in (AUTO, "on", "true") else OFF


@dataclass
class SequentialParts:
    root: Path
    parts: list[str]                                 # project-relative paths, in the order of the plan
    done: set[str] = field(default_factory=set)
    current: int = 0                                 # index of the part being worked on
    finished_noted: bool = False

    def plan_note(self) -> str:
        listing = "\n".join(f"{number}. {path}" for number, path in enumerate(self.parts, 1))
        return PLAN_NOTE.format(count=len(self.parts), parts=listing, first=self.parts[0])

    def observe(self, changed: list[Path]) -> str:
        """The files a successful call changed -> the note to add ("" = none)."""
        relative = {_relative(self.root, path) for path in changed} - {""}
        hits = [part for part in self.parts if part in relative and part not in self.done]
        if not hits:
            return ""
        self.done.update(hits)
        if len(self.done) == len(self.parts):
            if self.finished_noted:
                return ""
            self.finished_noted = True
            return ALL_NOTE.format(files=", ".join(self.parts))
        current = self.parts[self.current]
        if current not in self.done:
            return ""                                # a later part changed early: counted, no note
        finished = self.current
        self.current = next(i for i, part in enumerate(self.parts) if part not in self.done)
        return NEXT_NOTE.format(done=finished + 1, file=current, number=self.current + 1, count=len(self.parts),
                                next=self.parts[self.current])


def _relative(root: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return ""


def plan_parts(root: Path, request_text: str, repo_files: list[str] | None = None) -> list[str]:
    """The ordered parts of the request (see the module docstring); [] when it names fewer than MIN_PARTS files."""
    from engine.agents.modes.requirements import files_in, protected_files
    from engine.coding.analysis.localization import is_test_path, map_to_repo

    root = Path(root).resolve()
    if repo_files is None:
        from engine.coding.repo_index.walker import list_source_files
        repo_files = list_source_files(root, MAX_SCAN_FILES)[0]
    protected = {map_to_repo(raw, root, repo_files) for raw in protected_files(request_text)} - {""}
    named: list[str] = []
    for raw in files_in(request_text):
        relative = map_to_repo(raw, root, repo_files)
        if relative and relative not in protected and relative not in named and (root / relative).is_file():
            named.append(relative)
    if len(named) < MIN_PARTS:
        return []
    named = named[:MAX_PARTS]
    ordered = _imports_first(root, [p for p in named if not is_test_path(p)])
    return ordered + [p for p in named if is_test_path(p)]


def _imports_first(root: Path, parts: list[str]) -> list[str]:
    """A part imported by another part goes before it (Python modules; stable; a cycle keeps the given order)."""
    def module_names(path: str) -> set[str]:
        pure = PurePosixPath(path)
        if pure.suffix != ".py":
            return set()
        dotted = ".".join(pure.with_suffix("").parts)
        return {dotted, pure.stem}

    needs: dict[str, set[str]] = {}
    for part in parts:
        try:
            text = (root / part).read_text(encoding="utf-8", errors="replace")[:IMPORT_BYTES]
        except OSError:
            text = ""
        imported = set(re.findall(r"^\s*(?:from\s+\.*([\w.]+)\s+import|import\s+([\w.]+))", text, re.MULTILINE))
        modules = {name for pair in imported for name in pair if name}
        needs[part] = {other for other in parts if other != part and module_names(other) & modules}
    ordered: list[str] = []
    pending = list(parts)
    while pending:
        ready = next((p for p in pending if not (needs[p] - set(ordered))), None)
        if ready is None:                            # a cycle: the rest in the request's order
            ordered += pending
            break
        ordered.append(ready)
        pending.remove(ready)
    return ordered


async def start(loop: Any, request_text: str) -> SequentialParts | None:
    """Glue for the chat runner (before loop.run()): plans the parts and adds the first note. Never raises."""
    try:
        services, context, config = loop._services, loop._ctx, loop._config
        if mode(services.settings) != AUTO or not (config.coding and config.stream_to_user) or config.lean:
            return None
        if not context.project_root or context.plan_mode or getattr(context, "effort", "normal") == "fast":
            return None
        if getattr(loop, "modified_files", None):
            return None                              # the safe mode already applied a patch: the loop checks it
        root = Path(context.project_root).resolve()
        parts = await asyncio.to_thread(plan_parts, root, request_text)
        if not parts:
            return None
        plan = SequentialParts(root, parts)
        loop.sequential_parts = plan
        loop.add_note(plan.plan_note())
        recorder = getattr(loop, "task_recorder", None)
        if recorder is not None:
            recorder.decision("sequential_parts", f"{len(parts)} files, one at a time", parts=parts)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("sequential_parts", f"plan of {len(parts)} parts", problem=False)
        return plan
    except Exception as exc:                         # a help: the turn goes on as without it
        logger.info("Sequential decomposition not planned: %s", exc)
        return None


def observe(loop: Any, call: dict, result: Any) -> None:
    """Agent-loop hook after a tool call: progress of the plan, at most one note."""
    plan: SequentialParts | None = getattr(loop, "sequential_parts", None)
    if plan is None:
        return
    from engine.agents.modes.edits import changed_paths
    from engine.coding.workspace.paths import resolve_code_path

    changed = []
    for path in changed_paths(call["name"], call.get("arguments") or {}, result):
        try:
            changed.append(path if Path(path).is_absolute() else resolve_code_path(str(path), loop._ctx))
        except Exception:
            continue
    note = plan.observe(changed)
    if note:
        loop.add_note(note)
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("sequential_parts", note.split(".", 1)[0][:120], problem=False)
