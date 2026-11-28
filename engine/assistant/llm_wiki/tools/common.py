"""
Shared helpers of the wiki tools: whose wiki a turn uses (the owner's, an account's own, or none), the writer's
label recorded as provenance, and running the wiki's file work off the event loop.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from engine.assistant.llm_wiki import layout
from engine.assistant.llm_wiki.store import Wiki
from engine.core.service_views import ConversationStorage, SettingsView
from engine.tools.framework.base import ToolContext, ToolResult

GROUP = "llm_wiki"
OFF = "the wiki is off (llm_wiki.enabled in config/settings.yaml)"
NO_USER_WIKI = ("the wiki is the owner's: other accounts get one of their own only with llm_wiki.user_wikis on "
                "(config/settings.yaml)")


def options_of(context: ToolContext):
    services: SettingsView = context.services          # only the settings (engine/core/service_views.py)
    return getattr(services.settings, "llm_wiki", None)


def _is_owner(context: ToolContext) -> bool:
    from engine.security.auth.access_policy import user_is_owner

    services: ConversationStorage = context.services   # the users and the settings (engine/core/service_views.py)
    users = getattr(services, "users", None)
    user = users.get(context.user_id) if users is not None and context.user_id else None
    return not getattr(context, "restricted", False) and user_is_owner(user)


def wiki_of(context: ToolContext) -> tuple[Wiki | None, str]:
    """(the wiki of this turn, "") or (None, why there is none)."""
    options = options_of(context)
    if getattr(options, "enabled", False) is not True:
        return None, OFF
    if _is_owner(context):
        scope = layout.OWNER_SCOPE
    elif getattr(options, "user_wikis", False) is True and context.user_id:
        scope = str(context.user_id)
    else:
        return None, NO_USER_WIKI
    services: SettingsView = context.services
    return layout.wiki_at(layout.root_of(services.settings.paths.data_dir, scope), options), ""


def writer_of(context: ToolContext, arguments: dict) -> tuple[str, str]:
    """(model, by): the model named by the caller or the turn's, and who wrote (author, agent, account)."""
    model = str(arguments.get("model") or context.model_name or "unknown").strip()
    parts = [str(arguments.get("author") or "").strip(), str(context.agent_label or "").strip(),
             str(context.user_id or "").strip()]
    return model, "/".join(part for part in parts if part) or "carlegid"


async def off_loop(function: Callable[..., Any], *args, **kwargs) -> Any:
    """The wiki's file work in a worker thread: the event loop keeps streaming."""
    return await asyncio.to_thread(function, *args, **kwargs)


def refused(message: str) -> ToolResult:
    return ToolResult.failure(message)
