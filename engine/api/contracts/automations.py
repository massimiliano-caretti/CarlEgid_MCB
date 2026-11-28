"""
Response contracts of the automations (engine/api/routes/integrations/automations.py) and of the remote channels'
per-chat view (engine/api/routes/integrations/channels.py; a channel's own state is system.Channel).
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract
from engine.api.contracts.records import Task
from engine.api.contracts.system import Channel


class AutomationProposal(Contract):
    """What the fast model proposes for "turn this chat into an automation" (automations.normalize_proposal)."""

    name: str
    goal: str
    steps: list[str]
    tools: list[str]
    parameters: list[dict[str, Any]]
    skill_text: str
    schedule_type: str
    schedule: dict[str, Any]
    allowed_tools: list[str]     # pre-approved tools: the owner's choice only (empty for a network user)
    delivery: str                # notification | push | email
    owner: bool
    source_conversation_id: str


class AutomationStarted(Contract):
    started: bool
    conversation_id: str         # the chat that shows the run


class Automation(Contract):
    """GET /api/automations/{id}: the scheduled task and its skill (null when gone or not the user's)."""

    task: Task
    skill: dict[str, Any] | None
    owner: bool


class AutomationDeleted(Contract):
    deleted: bool
    skill_deleted: bool


class PairingCode(Channel):
    """The channel's state and the one-time code to send from the owner's account (XXXX-XXXX)."""

    code: str


class ChatChannels(Contract):
    """The channels that continue a chat and the paired ones (the chat header); empty for anyone but the owner."""

    bound: list[dict[str, Any]]
    paired: list[dict[str, Any]]
