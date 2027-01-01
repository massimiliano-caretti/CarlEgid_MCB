"""Response contracts of the Activity and Settings panels (engine/api/routes/chat/tasks.py): running jobs,
notifications, backups and the action log. Called by the web interface (the scheduled tasks are records.Task)."""

from __future__ import annotations

from engine.api.contracts import Contract


class RunningJobEntry(Contract):
    """A job in progress (engine/assistant/scheduler/scheduler_service.py running_jobs, plus the chats answering)."""

    id: str
    title: str
    kind: str                    # documents | system | chat | ...
    detail: str
    elapsed_s: int | None        # null for a chat


class RunsHold(Contract):
    """The signed-in user's runs hold ("Stop everything of mine", engine/agents/runs/stop_everything.py state)."""

    held: bool
    since: str | None            # ISO time of the stop; null when not held


class RunsResumed(RunsHold):
    """POST /api/runs/resume: the hold lifted, and the scheduled tasks due while held moved on to their next time."""

    skipped: int


class StoppedRuns(Contract):
    """What "Stop everything of mine" stopped, by kind."""

    scheduled: int               # scheduler jobs running agent turns (automations, recipes, loops, callbacks)
    background: int              # background tasks of his chats (sub-agents, workflows, terminal commands, watches)
    woken: int                   # turns a background wake started in his chats, ended like the chat's Stop
    detached: int                # turns he started to run on their own (a Reproduce run), ended like the chat's Stop
    projects: int                # project runs paused (a long run) or stopped


class LeftJob(Contract):
    """A job of his that goes on (document indexing, a recording's notes, the nightly batch)."""

    title: str
    kind: str


class StopEverything(Contract):
    """The outcome of POST /api/runs/stop-everything (engine/agents/runs/stop_everything.py)."""

    held: bool
    since: str | None
    already_held: bool           # pressed before (and not resumed): the hold keeps its first time
    stopped: StoppedRuns
    revoked_grants: int          # "this command" / "this turn" grants ended in the chats of what stopped
    still_stopping: int          # cancelled, not ended within the wait (they end at their next safe point)
    left: list[LeftJob]


class Notification(Contract):
    """A notification (engine/assistant/scheduler/task_store.py _notification)."""

    id: str
    title: str
    body: str | None
    conversation_id: str | None
    created_at: str
    read: bool


class BackupEntry(Contract):
    name: str
    size_bytes: int
    encrypted: bool
    created_at: str


class BackupCreated(Contract):
    """A new archive (engine/maintenance/backup_manager.py create_backup): what it holds and what was left out."""

    name: str
    size_bytes: int
    encrypted: bool
    stores: list[str]
    left_out: list[str]
    unclassified: list[str]


class SecretSealing(Contract):
    """Whether the credentials of data/secrets are sealed at rest (safety.seal_secrets) and where the key is."""

    enabled: bool
    key_path: str
    key_exists: bool
    changed: int = 0             # PUT: the files converted now
    kept: int = 0
    failed: int = 0


class BackupEncryption(Contract):
    """Whether the backups are encrypted and where the passphrase comes from (never the passphrase itself)."""

    enabled: bool
    passphrase_source: str       # env | file | ""
    passphrase_env_var: str
    passphrase_file: str
    problem: str


class BackupRestored(Contract):
    restored: str
    safety_backup: str           # the archive made just before the restore
    stores: list[str]
    skipped: list[str]


class AuditEntry(Contract):
    """A row of the action log (engine/storage/schema.py audit_log; outcome ok | error | denied)."""

    id: str
    created_at: str
    tool: str
    outcome: str
