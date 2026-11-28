"""
The context ring of a chat at rest (GET /api/chat/{id}/warm-state, engine/api/routes/chat/conversations.py): the fill the
model measured at the chat's last turn, on the most CarlEgid lets the history grow to before compacting it.
"""

from __future__ import annotations


async def on_ceiling(planner, models, model_name: str, context: dict | None) -> dict | None:
    """The ring's maximum is the model's recommended one, the most CarlEgid allows before compacting (context_growth)."""
    ceiling_of = getattr(planner, "history_ceiling", None)
    if not context or not callable(ceiling_of) or models is None:
        return context
    try:
        info = await models.get(model_name)
        top = int(ceiling_of(info) or 0) if info is not None else 0
    except Exception:                                # the ring keeps the window it has
        return context
    return {**context, "window": max(top, int(context.get("window") or 0))} if top else context


def idle_context(messages: list[dict], estimated: int, configured_window: int) -> dict | None:
    """
    The context ring before any request of this engine run (the record lives in memory): what the model counted at
    the chat's last turn (its stats, "context"), else the conversation's estimate on the configured window instead of
    disappearing (the owner, 2026-11-16). Live 2026-11-21: the estimate of the whole stored chat on the configured
    num_ctx showed a fill the model's real context never had.
    """
    for message in reversed(messages):
        stats = message.get("stats") if message.get("role") == "assistant" else None
        context = ((stats or {}).get("turn") or {}).get("context") if isinstance(stats, dict) else None
        if isinstance(context, dict) and context.get("used") and context.get("window"):
            return {"used": int(context["used"]), "window": int(context["window"]), "measured": True}
    return {"used": estimated, "window": configured_window} if estimated and configured_window else None


__all__ = ["idle_context", "on_ceiling"]
