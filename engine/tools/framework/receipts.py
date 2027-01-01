"""
Receipts: the effect a tool call says it produced, declared as data and checked after the call (SG-2, owner's rule,
2026-12-18: the effect of every action is verified).

A tool reported success and the answer said "done", but the effect was not there: a file empty or missing, a service
that did not restart, an event not in the calendar, a push that did not land. A receipt is the claim in a form a
cheap deterministic probe can check (engine/tools/framework/receipt_probes.py): kind + target + the expected
properties. Two ways to declare one, both data:

  ToolResult.receipts    the tool attaches the effects of THIS call (the event id it created, the sha it pushed)
  Tool.file_receipts     a class attribute: every file of the result is checked as that kind of file (MEDIA: exists,
                         not empty, its bytes are the format its name says, a sound or a video lasts more than 0 s)

The agent loop runs the probes after the call returns and before the model sees the result
(engine/agents/loop/receipt_check.py): all pass, nothing changes (zero tokens); one fails, the result becomes a
failure with the evidence ("found Y (claimed: X)"); a probe that cannot answer in time says "not verified", never pass
nor fail. A call without receipts costs nothing. The files of every result keep their own read-back
(engine/agents/loop/result_checks.py: exists, not empty, not in a misspelt copy of the chat's folder).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FILE_WRITTEN = "file_written"
FILE_DELETED = "file_deleted"
DIR_CREATED = "dir_created"
SERVICE_RESTARTED = "service_restarted"
HTTP_OK = "http_ok"
PROCESS_RUNNING = "process_running"
CALENDAR_EVENT = "calendar_event"
SCHEDULED_TASK = "scheduled_task"
MESSAGE_SENT = "message_sent"
SETTING_SAVED = "setting_saved"
GIT_PUSHED = "git_pushed"
GIT_COMMITTED = "git_committed"
ARTIFACT_PUBLISHED = "artifact_published"

MEDIA = "media"                    # Tool.file_receipts: the result's files are pictures, sounds or videos

PASS, FAIL, UNKNOWN = "pass", "fail", "unknown"


@dataclass(frozen=True)
class Receipt:
    """One effect a call claims: `kind` (the constants above), its `target` and the expected properties."""
    kind: str
    target: str
    expect: dict[str, Any] = field(default_factory=dict)
    claim: str = ""                # the claim in words, for the evidence ("" = made from kind and target)

    def said(self) -> str:
        return self.claim or f"{self.kind.replace('_', ' ')} {self.target}"


@dataclass(frozen=True)
class Outcome:
    receipt: Receipt
    status: str                    # PASS / FAIL / UNKNOWN
    found: str = ""                # the evidence of a failure, or why it could not be verified


def file_written(path: Path | str, min_bytes: int = 1, *, mime: bool = False, media: bool = False,
                 contains: str = "") -> Receipt:
    """A file at `path` of at least `min_bytes` bytes; mime: its bytes are the format of its suffix; media: a sound
    or a video lasts more than 0 s; contains: this one line of text is in it (an edit landed)."""
    expect: dict[str, Any] = {"min_bytes": int(min_bytes)}
    if mime:
        expect["mime"] = True
    if media:
        expect["media"] = True
    if contains:
        expect["contains"] = contains
    return Receipt(FILE_WRITTEN, str(path), expect, f"wrote {Path(path).name}")


def edit_landed(path: Path | str, before: str, after: str) -> Receipt:
    """An edit of a text file: the file is there, not empty unless the edit emptied it, and holds its longest new line."""
    old = set((before or "").splitlines())
    fresh = [line.strip() for line in (after or "").splitlines() if line not in old and line.strip()]
    return file_written(path, 1 if (after or "").strip() else 0, contains=max(fresh, key=len)[:200] if fresh else "")


def file_deleted(path: Path | str) -> Receipt:
    return Receipt(FILE_DELETED, str(path), {}, f"deleted {Path(path).name}")


def dir_created(path: Path | str) -> Receipt:
    return Receipt(DIR_CREATED, str(path), {}, f"created the folder {Path(path).name}")


def service_restarted(name: str, after: float, *, user: bool = False) -> Receipt:
    """`name` is active and (re)started after `after` (time.monotonic() before the command ran)."""
    return Receipt(SERVICE_RESTARTED, name, {"after": float(after), "user": bool(user)}, f"restarted the service {name}")


def http_ok(url: str) -> Receipt:
    """A page on THIS computer answers (a local HEAD request; any other address is never probed)."""
    return Receipt(HTTP_OK, url, {}, f"made {url} answer")


def process_running(pid: int, *, settle_s: float = 0.3, log: Path | str = "") -> Receipt:
    """The process started in the background is still alive `settle_s` later (its log quoted when it is not)."""
    return Receipt(PROCESS_RUNNING, str(int(pid)), {"settle_s": float(settle_s), "log": str(log or "")},
                   f"started the process {pid} in the background")


def calendar_event(event_id: str, *, present: bool = True) -> Receipt:
    return Receipt(CALENDAR_EVENT, str(event_id), {"present": present},
                   f"{'added' if present else 'deleted'} the appointment {event_id}")


def scheduled_task(task_id: str, *, present: bool = True) -> Receipt:
    return Receipt(SCHEDULED_TASK, str(task_id), {"present": present},
                   f"{'scheduled' if present else 'cancelled'} the task {task_id}")


def message_sent(channel: str, recipients: list[str], *, refused: dict | None = None,
                 message_id: str | None = None) -> Receipt:
    """
    The channel accepted the message (its own answer, no new contact): no recipient refused and, when the channel
    gives one (message_id not None), a message id came back.
    """
    expect: dict[str, Any] = {"recipients": list(recipients),
                              "refused": {str(key): str(value)[:160] for key, value in (refused or {}).items()}}
    if message_id is not None:
        expect["message_id"] = str(message_id)
    return Receipt(MESSAGE_SENT, channel, expect, f"sent the {channel} message to {', '.join(recipients) or '?'}")


def setting_saved(file: Path | str, key: str, value: Any) -> Receipt:
    """The YAML / JSON file holds `value` at the dotted `key`."""
    return Receipt(SETTING_SAVED, str(file), {"key": key, "value": value}, f"saved {key} = {value!r}")


def git_pushed(repo: Path | str, remote: str, branch: str, sha: str) -> Receipt:
    """The remote's branch points at `sha` (git ls-remote)."""
    return Receipt(GIT_PUSHED, str(repo), {"remote": remote, "branch": branch, "sha": sha},
                   f"pushed {branch} to {remote}")


def git_committed(repo: Path | str, sha: str) -> Receipt:
    """HEAD of `repo` is the commit `sha` (a prefix is enough)."""
    return Receipt(GIT_COMMITTED, str(repo), {"sha": sha}, f"committed {sha[:10]}")


def artifact_published(artifact_id: str, version: int) -> Receipt:
    """The artifact store holds `artifact_id` at `version` or later."""
    return Receipt(ARTIFACT_PUBLISHED, str(artifact_id), {"version": int(version)},
                   f"published version {version} of the artifact {artifact_id}")


def file_receipts(kind: str, files: list[Path]) -> list[Receipt]:
    """The receipts a Tool.file_receipts declaration makes of the result's files (none for an unknown kind)."""
    if kind != MEDIA:
        return []
    return [file_written(path, 1, mime=True, media=True) for path in files]


__all__ = ["ARTIFACT_PUBLISHED", "CALENDAR_EVENT", "DIR_CREATED", "FAIL", "FILE_DELETED", "FILE_WRITTEN",
           "GIT_COMMITTED", "GIT_PUSHED", "HTTP_OK", "MEDIA", "MESSAGE_SENT", "Outcome", "PASS", "PROCESS_RUNNING",
           "Receipt", "SCHEDULED_TASK", "SERVICE_RESTARTED", "SETTING_SAVED", "UNKNOWN", "artifact_published",
           "calendar_event", "dir_created", "edit_landed", "file_deleted", "file_receipts", "file_written", "git_committed",
           "git_pushed", "http_ok", "message_sent", "process_running", "scheduled_task", "service_restarted",
           "setting_saved"]
