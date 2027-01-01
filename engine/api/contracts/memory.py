"""Response contracts of what CarlEgid keeps for the user (engine/api/routes/knowledge/memory.py, user_actions.py):
permanent instructions, working memory, learned skills, behaviour profiles and the "To do for you" items. Called by
the web interface (the long-term memories themselves are records.Memory)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class Instructions(Contract):
    text: str


class WorkingMemoryText(Contract):
    content: str                 # the saved text (cut when too long)


class LearnedSkill(Contract):
    """A learned skill (engine/memory/skill_library.py _row_to_dict)."""

    id: str
    user_id: str | None
    name: str
    description: str
    language: str
    use_count: int
    created_at: str
    updated_at: str
    trigger: str = ""            # its "when to use" written in the skills editor (UNS-15)


class BehaviourProfile(Contract):
    """A behaviour profile or custom assistant (engine/assistant/style/behavior_profiles.py BehaviorProfile)."""

    id: str
    label: str
    description: str
    directives: str
    options: dict[str, Any]
    builtin: bool
    model: str
    tools: list[str]
    starters: list[str]
    emoji: str
    collection: str
    verification: str


class UserAction(Contract):
    """A "To do for you" item (engine/memory/user_actions/store.py public): its check's outcome for the owner."""

    id: str
    title: str
    status: str                  # open | proposed | done | dismissed
    priority: str                # low | normal | high
    snoozed: bool
    checkable: bool              # CarlEgid can tell by itself whether it was done
    detected_done: bool | None = None
    detection: str | None = None


class UserActionSummary(Contract):
    """The sidebar badge (engine/memory/user_actions/store.py open_count)."""

    enabled: bool
    open: int
    active: int                  # open and not snoozed
    high: int
    proposed: int


class MemoryReferenceFinding(Contract):
    """A reference a memory names, checked (engine/memory/reference_checks/probes.py Finding.to_dict)."""

    kind: str                    # file | symbol | setting | program | url
    ref: str
    status: str                  # stale | unchecked
    code: str                    # why (the panel translates it): file_missing, setting_changed, public_url...
    params: dict[str, str] = {}


class MemoryReferenceCheck(Contract):
    hash: str                    # of the memory's text: Ignore holds for this text only
    ignored: bool
    stale: list[MemoryReferenceFinding]
    unchecked: list[MemoryReferenceFinding]


class MemoryReferenceChecks(Contract):
    """GET /api/memory/checks (SG-8): the memories with a stale or unchecked reference (checked: False = nothing
    probed, a user without computer access)."""

    checked: bool
    memories: dict[str, MemoryReferenceCheck]


class MemoryCheckIgnored(Contract):
    hash: str
