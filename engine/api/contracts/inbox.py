"""Response contracts of the results inbox (engine/api/routes/integrations/inbox.py)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class InboxItem(Contract):
    """One unattended run or draft (engine/assistant/scheduler/inbox.py row)."""

    id: str
    title: str
    source: str                  # scheduled | triggered | manual | background | forge_review | forge_bot
    status: str                  # completed | failed | draft | posting | posted | dismissed
    read: bool
    created_at: str
    conversation_id: Any = None
    detail: str = ""
    link: str = ""


class InboxList(Contract):
    items: list[InboxItem]
    unread: int
