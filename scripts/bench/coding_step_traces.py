"""
The recorded steps of the coding dev nights, read back from their turn traces (engine/agents/runs/turn_trace.py): the
input of the step replay (coding_step_replay.py). Read only: nothing under the runs is ever written.

A trace stores of each request only the messages after the prefix it shares with the previous one; load_turn() replays
the records in order, and a call whose rebuilt messages do not have the recorded hash is left out (`Turn.unreadable`),
never guessed. What a trace does not hold, and so cannot be replayed: the text of a thinking (only its length) and the
text of an answer no later request repeats.

  find_traces(folders)     the trace files of the runs ("*" allowed), oldest first; a held-out run is refused
  load_turn(path)          Turn: its calls in order, each with the whole request it sent
  project_at(turn, i)      the project's files just before call i: the task's repository plus the turn's own recorded
                           writes, applied in memory by the engine's own edit function (edit_text)

The project is a reconstruction: a formatter or a shell command may have changed a file unseen. A file is used only
when the recorded edit of that step has on it the outcome the trace recorded (coding_step_select.py).
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine.agents.runs.turn_trace import _messages_hash  # noqa: E402
from engine.coding.workspace.edit_guard import check_edit  # noqa: E402
from engine.tools.files.edit import EditError, Replacement, apply_replacement  # noqa: E402
from engine.tools.files.symbol_edit import build_after  # noqa: E402

SUITE = ROOT / "bench" / "suite_v2"
HELD_OUT = re.compile(r"held.?out|unseen", re.IGNORECASE)     # runs on tasks no tuning may read
AGAIN = re.compile(r"__y\d+$")                                 # "<task>__y1": the same task, run again when disturbed
WRITES = ("edit_file", "multi_edit", "write_file", "replace_symbol")


@dataclass
class Call:
    """One recorded model call and the whole request it sent."""
    index: int                      # position among the turn's calls (0 = first)
    record: dict
    messages: list[dict]
    tools: list[dict]
    events: list[dict] = field(default_factory=list)      # the records after it, until the next call

    @property
    def calls(self) -> list[dict]:
        return self.record.get("tool_calls") or []

    @property
    def options(self) -> dict:
        return self.record.get("options") or {}

    @property
    def gen_s(self) -> float:
        """Seconds spent writing (0.0 for a call the thinking budget stopped: only its wall time is known)."""
        return ((self.record.get("durations_ns") or {}).get("eval_duration") or 0) / 1e9

    def tool_ok(self) -> list[bool | None]:
        """The recorded outcome of each tool call of the step, in order (None = it has no record: it did not run)."""
        ran = [item for item in self.events if item.get("type") == "tool"]
        found: list[bool | None] = []
        for call in self.calls:
            match = next((item for item in ran if item.get("name") == call.get("name")), None)
            if match is not None:
                ran.remove(match)
            found.append(None if match is None else bool(match.get("ok")) and not match.get("denied"))
        return found


@dataclass
class Turn:
    night: str
    task: str
    path: Path
    calls: list[Call]
    before: list[dict] = field(default_factory=list)       # the records before the first call
    unreadable: int = 0                                    # calls whose request could not be proved the recorded one

    @property
    def key(self) -> str:
        return f"{self.night}/{self.path.parent.parent.name}/{self.path.stem}"


def find_traces(folders: list[str]) -> list[Path]:
    """The trace files of the run folders (patterns allowed). A held-out run raises: its tasks are for one last look."""
    found: list[Path] = []
    for pattern in folders:
        for folder in sorted(glob.glob(os.path.expanduser(pattern))):
            if HELD_OUT.search(folder):
                raise ValueError(f"{folder} looks like a held-out run: a tuning replay never reads it")
            found += [path for path in Path(folder).glob("bench/runs/*/v2/*/traces/*.jsonl")
                      if not HELD_OUT.search(str(path.relative_to(folder)))]
    return sorted(set(found))


def read_records(path: Path) -> list[dict]:
    records = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except ValueError:                                 # the last line of a run still being written
            continue
    return records


def load_turn(path: Path) -> Turn:
    parts = Path(path).parts
    night = parts[-8]                                      # <night>/bench/runs/<stamp>/v2/<task>/traces/<file>
    turn = Turn(night, AGAIN.sub("", parts[-3]), Path(path), [])
    messages: list[dict] = []
    tools: list[dict] = []
    current: Call | None = None
    for record in read_records(path):
        if record.get("type") != "call":
            (current.events if current else turn.before).append(record)
            continue
        messages = messages[:int(record.get("shared_prefix") or 0)] + list(record.get("messages") or [])
        tools = record["tools"] if "tools" in record else tools
        if _messages_hash(messages) != record.get("messages_hash"):
            turn.unreadable += 1
            current = None if not turn.calls else current
            continue
        current = Call(len(turn.calls), record, list(messages), tools)
        turn.calls.append(current)
    return turn


def load_turns(folders: list[str]) -> list[Turn]:
    return [load_turn(path) for path in find_traces(folders)]


# --------------------------------------------------------------------------- #
# The project's files, in memory
# --------------------------------------------------------------------------- #

def relative(path: str, task: str) -> str:
    """A tool call's path, relative to the project (the runs gave absolute paths of their own copies too)."""
    text = str(path or "").replace("\\", "/")
    marker = re.search(rf"/{re.escape(task)}(?:__y\d+)?/(.+)$", text)
    return os.path.normpath(marker.group(1) if marker else text).lstrip("/")


def fixture(task: str, suite: Path = SUITE) -> dict[str, str]:
    """The task's repository as the run started from it: {relative path: text}."""
    root, files = Path(suite) / task / "repo", {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            try:
                files[str(path.relative_to(root))] = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
    return files


def edit_text(files: dict[str, str], task: str, name: str, arguments: dict) -> tuple[str, str] | None:
    """(path, text after) of a write in memory, by the engine's own functions (exact replacement, definition finder,
    and for Python its syntax guard); None when the engine would refuse it. Nothing is run and nothing is written."""
    arguments = arguments if isinstance(arguments, dict) else {}
    path = relative(arguments.get("path", ""), task)
    if name == "write_file":
        content = arguments.get("content")
        return (path, content) if path not in ("", ".") and isinstance(content, str) else None
    text = files.get(path)
    if text is None or name not in WRITES:
        return None
    before = text
    try:
        if name == "replace_symbol":
            text = build_after(Path(path), text, str(arguments.get("symbol") or ""), str(arguments.get("new_code") or ""),
                               str(arguments.get("action") or "replace"))[0]
            return None if refused(path, before, text) else (path, text)
        items = arguments.get("edits") if name == "multi_edit" else [arguments]
        if not isinstance(items, list) or not items:
            return None
        for item in items:
            text = apply_replacement(text, Replacement(str(item.get("old_text") or ""), str(item.get("new_text") or ""),
                                                       bool(item.get("replace_all"))))
    except (EditError, AttributeError):
        return None
    return None if refused(path, before, text) else (path, text)


def refused(path: str, before: str, after: str) -> bool:
    """The engine's syntax guard refuses this edit (Python only: its parser runs in this process)."""
    return path.endswith(".py") and check_edit(path, before, after) is not None


def project_at(turn: Turn, index: int, suite: Path = SUITE) -> dict[str, str]:
    """The files just before call `index`: the repository plus the recorded writes that succeeded."""
    files = fixture(turn.task, suite)
    for call in turn.calls[:index]:
        for item, ok in zip(call.calls, call.tool_ok()):
            if ok and item.get("name") in WRITES:
                done = edit_text(files, turn.task, item["name"], item.get("arguments") or {})
                if done:
                    files[done[0]] = done[1]
    return files


__all__ = ["Call", "Turn", "WRITES", "edit_text", "find_traces", "fixture", "load_turn", "load_turns", "project_at",
           "read_records", "refused", "relative"]
