"""
Progress of the sub-agents that are running, kept on disk so an engine restart does not lose their work.

A delegated run can last half an hour; when the engine stops in the middle (a restart, a crash), the turn journal
(engine/agents/runs/turn_journal.py) gives the delegate_task call a synthetic result ("interrupted ... may or may not have
completed") and everything the sub-agent did was lost: the main agent had to start again from nothing.

Now every sub-agent run writes a small JSON file at each step boundary (its safe point) in the chat's workspace,
<workspace>/<chat>/.subagents/<run>.json: agent, task, steps, the last tool calls with their outcome, its latest text,
the files it produced. A run that ends normally deletes its file. At the next start the journal's repair finds the
files left behind for that chat and adds a summary to the synthetic result of the interrupted delegation, so the main
agent resumes from what was already done (and verifies it, as the resume note asks). The files are then renamed
*.reported and deleted after REPORTED_KEEP_DAYS. Writing is cheap (a few hundred bytes, atomic replace) and never
raises: progress is a help, never a reason to fail a run.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine.core.ids import new_id

logger = logging.getLogger(__name__)

FOLDER = ".subagents"
REPORTED_SUFFIX = ".reported"
REPORTED_KEEP_DAYS = 7
MAX_TOOLS = 12                     # last tool calls kept
TEXT_CHARS = 1500                  # latest text of the sub-agent kept
TASK_CHARS = 400
MAX_FILES = 20
DELEGATION_TOOLS = frozenset({"delegate_task", "delegate_parallel"})
SUMMARY_TITLE = "Work the sub-agents had done before the interruption (saved progress; verify before relying on it):"


def folder_of(workspace_dir: Path | str, conversation_id: str) -> Path | None:
    """<the chat's working folder>/.subagents (None for an invalid chat id; its home: media_home)."""
    from engine.storage.temporary_chat import chat_folder

    try:
        return chat_folder(Path(workspace_dir), conversation_id, "workspace") / FOLDER
    except ValueError:
        return None


@dataclass
class ProgressFile:
    """The progress file of one sub-agent run."""
    path: Path | None
    agent: str
    task: str
    started: float = field(default_factory=time.time)

    @classmethod
    def for_run(cls, workspace_dir: Path | str | None, conversation_id: str, agent: str, task: str) -> "ProgressFile":
        folder = folder_of(workspace_dir, conversation_id) if workspace_dir else None
        path = folder / f"{time.strftime('%Y%m%d_%H%M%S')}_{new_id()[:8]}.json" if folder is not None else None
        return cls(path, agent, task)

    def update(self, loop: Any) -> None:
        """Writes the current state of the run (atomic replace; never raises)."""
        if self.path is None:
            return
        try:
            log = list(getattr(loop, "tool_log", []) or [])[-MAX_TOOLS:]
            files = [str(f.get("path")) for f in list(getattr(loop, "produced_files", []) or [])[-MAX_FILES:]
                     if isinstance(f, dict) and f.get("path")]
            config = getattr(loop, "_config", None)
            data = {"agent": self.agent, "task": self.task[:TASK_CHARS], "started": self.started, "updated": time.time(),
                    "steps": int(getattr(loop, "steps", 0) or 0),
                    "max_steps": int(getattr(config, "max_steps", 0) or 0),
                    "tools": [[name, bool(ok)] for name, ok in log],
                    "text": str(getattr(loop, "_last_answer_text", "") or "")[-TEXT_CHARS:], "files": files}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temporary.replace(self.path)
        except Exception as exc:
            logger.debug("Sub-agent progress not written: %s", exc)

    def finish(self) -> None:
        """The run ended normally: nothing to report after a restart."""
        if self.path is None:
            return
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            logger.debug("Sub-agent progress not removed: %s", exc)


def left_behind(workspace_dir: Path | str, conversation_id: str) -> list[tuple[Path, dict]]:
    """The progress files of the chat that no finished run removed (oldest first)."""
    folder = folder_of(workspace_dir, conversation_id)
    if folder is None or not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.glob("*.json")):
        try:
            found.append((path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError) as exc:
            logger.debug("Unreadable sub-agent progress %s: %s", path, exc)
    return found


def summary(records: list[dict]) -> str:
    """Text added to the synthetic result of an interrupted delegation ("" when nothing was saved)."""
    if not records:
        return ""
    blocks = [SUMMARY_TITLE]
    for record in records:
        tools = ", ".join(f"{name} {'ok' if ok else 'failed'}" for name, ok in record.get("tools") or []) or "none"
        lines = [f"- agent {record.get('agent')}: {record.get('steps', 0)}/{record.get('max_steps', 0)} steps; "
                 f"task: {record.get('task', '')}",
                 f"  last tool calls: {tools}"]
        if record.get("files"):
            lines.append("  files produced: " + ", ".join(record["files"]))
        if str(record.get("text") or "").strip():
            lines.append("  its latest text: " + " ".join(str(record["text"]).split()))
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def take_report(workspace_dir: Path | str | None, conversation_id: str, since: float | None = None) -> str:
    """The summary of the progress left behind in a chat; the files are marked reported (old ones removed). `since`
    (epoch seconds): only the files written from then on, the interrupted turn's own (review 2026-10-29: a timed-out run
    of days before was reported as this turn's work)."""
    if not workspace_dir:
        return ""
    found = left_behind(workspace_dir, conversation_id)
    if since is not None:
        found = [(path, record) for path, record in found if _mtime(path) >= since]
    text = summary([record for _, record in found])
    for path, _ in found:
        try:
            path.rename(path.with_name(path.name + REPORTED_SUFFIX))
        except OSError as exc:
            logger.debug("Sub-agent progress not marked reported: %s", exc)
    _prune(folder_of(workspace_dir, conversation_id))
    return text


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _prune(folder: Path | None) -> None:
    if folder is None or not folder.is_dir():
        return
    limit = time.time() - REPORTED_KEEP_DAYS * 86400
    for path in folder.glob(f"*{REPORTED_SUFFIX}"):
        try:
            if path.stat().st_mtime < limit:
                path.unlink()
        except OSError:
            pass
