"""Response contracts of the user's records: projects, scheduled tasks, files, transcriptions, proposals, memories."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class Project(Contract):
    """A project (engine/storage/project_store.py row)."""

    id: str
    user_id: str | None
    name: str
    instructions: str
    created_at: str
    updated_at: str
    never_leaves: int = 0               # 1 = "never leaves this computer" (engine/security/privacy/never_leaves.py)


class ProjectListItem(Project):
    chat_count: int
    member_count: int
    shared: bool
    owner_name: str | None


class Deleted(Contract):
    deleted: bool


class Memory(Contract):
    """A long-term memory (engine/memory/long_term_memory; the VS Code "Learned" notice restores one on Undo)."""

    id: str
    type: str
    description: str
    content: str
    origin: str = "unknown"             # user | model | document | imported | unknown (SR26-31, helpers.ORIGINS)
    as_of: str | None = None            # EV-4: the day the fact was last stated or confirmed (None = unknown)
    valid_until: str | None = None      # EV-4: the day the user said it holds until (None = not said)


class Task(Contract):
    """A scheduled task (engine/assistant/scheduler/task_store.py _task_to_dict)."""

    id: str
    title: str
    kind: str
    schedule_type: str
    schedule: dict[str, Any]
    enabled: bool
    next_run_at: str | None


class StoredFile(Contract):
    """A file of a chat (engine/storage/file_store.py _row_to_info)."""

    id: str
    conversation_id: str | None
    name: str
    mime: str | None
    kind: str | None
    url: str
    created_at: str


class Transcript(Contract):
    text: str


class SpeechReady(Contract):
    ready: bool               # the fast speech model is loaded (P2-6: asked when the microphone is pressed)


class Proposal(Contract):
    """A proposal card ("Make this a rule?", project knowledge, skills; engine/memory/proposals.py public())."""

    id: str
    kind: str
    status: str


class WorkflowRecordingState(Contract):
    """A chat's workflow recording (engine/memory/workflow_recording.py)."""

    recording: bool
    started_at: str | None = None


class WorkflowRecordingResult(Contract):
    recording: bool
    proposal: Proposal | None              # the proposed SKILL.md (None: nothing was recorded)


class StatusLine(Contract):
    """The first line of the owner's status line script (engine/coding/workspace/status_line.py)."""

    configured: bool
    text: str
    error: str = ""
    interval_s: float = 0                   # refresh while the chat is open (0 = only at the end of the turns)


class InitDraft(Contract):
    project_root: str
    exists: bool
    proposal: Proposal | None
