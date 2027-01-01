"""The artifact as the turn's user sees it, and the JSON the artifact tools answer with."""

from __future__ import annotations

import json
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, open_artifact
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import user_is_owner
from engine.tools.framework.base import ToolContext

MAX_OUTPUT_CHARS = 12000
ASSISTANT_AUTHOR = "assistant"


def open_for_turn(context: ToolContext, artifact_id: Any) -> Opened:
    """The artifact as the turn's user sees it (RuntimeRefused when he may not open it). A turn of a network user is
    never the signed-out owner at this computer."""
    services: ConversationStorage = context.services
    user = services.users.get(context.user_id) if context.user_id else None
    local = not context.restricted
    return open_artifact(services, str(artifact_id or ""), user, local, local and user_is_owner(user))


def as_text(value: Any) -> str:
    """JSON for the model, cut to MAX_OUTPUT_CHARS (with the number of characters left out)."""
    text = json.dumps(value, ensure_ascii=False, indent=1)
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    return text[:MAX_OUTPUT_CHARS] + f"\n... [{len(text) - MAX_OUTPUT_CHARS} more characters: ask for a smaller page]"
