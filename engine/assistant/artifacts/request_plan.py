"""
The hybrid edit of an open artifact (the owner, 2026-11-16): the deterministic plan of the message (plans/) BESIDE the
local model, so no part of a request is lost.

Called once per turn with an open artifact, after chat_turn.for_turn and before the model (turn_phases/tools.py):

    context = prepare(services, request, context)

  sure part     published at once as a new version (author assistant, label "From your message"), then the context is
                read again: the note shows the state after it, what was done (plan_done) and the requests left
                (plan_rest); with nothing left (plan_complete) the model only confirms: no publish tool, no reminder
  guessed part  kept as plan_candidate (the files): edit_fallback.after_loop publishes it when the model's own change
                failed, changed nothing or never came (before that, the change the model wrote in its answer)
  nothing       the context unchanged: the model decides alone, as before

Never for a selection or a quick action (the model edits the selected text), a viewer's turn, a kind without ops,
a regenerated or resumed turn (the change was made by the first one).
"""

from __future__ import annotations

import logging
from typing import Any

from engine.assistant.artifacts.service import MAX_SOURCE_CHARS, Viewer, artifact_service
from engine.assistant.artifacts.store import ArtifactError
from engine.core.i18n import localized, msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 4
LABEL = "From your message"


def _viewer(request: Any) -> Viewer:
    local = not (getattr(request, "restricted", False) or getattr(request, "remote", False))
    return Viewer(user_id=getattr(request, "user_id", None), local=local)


def _files(services: ConversationStorage, viewer: Viewer, context: dict[str, Any]) -> dict[str, str]:
    from engine.assistant.artifacts import edits

    service = artifact_service(services)
    listing = service.files(context["id"], viewer)
    files = {}
    for path in edits.source_paths(context["kind"], [entry["path"] for entry in listing["files"]]):
        found = service.read(context["id"], viewer, path=path, limit=MAX_SOURCE_CHARS)
        if found.get("truncated") or not isinstance(found.get("content"), str):
            return {}                                 # a file cut for the note: never rewritten from a part of it
        files[path] = found["content"]
    return files


def _history(services: ConversationStorage, conversation_id: str | None) -> str:
    """The last user messages of the chat (a "-la" names the slide of the message before)."""
    if not conversation_id:
        return ""
    try:
        messages = services.conversations.list_messages(conversation_id)
    except (OSError, ValueError, KeyError, AttributeError):
        return ""
    said = [str(item.get("content") or "") for item in messages if item.get("role") == "user"]
    return "\n".join(said[-HISTORY_MESSAGES:])


def applies(context: dict[str, Any] | None) -> bool:
    from engine.assistant.artifacts import edits

    return bool(context) and context.get("kind") in edits.KINDS and not context.get("selection") and \
        not context.get("action") and context.get("can_edit", True) is not False


def prepare(services: ConversationStorage, request: Any, context: dict[str, Any] | None) -> dict[str, Any] | None:
    """The turn's context with the plan's sure part published and its notes (see the module doc)."""
    from engine.assistant.artifacts import chat_turn, plans

    if not applies(context) or getattr(request, "regenerate", False) or getattr(request, "resume", False):
        return context                              # a regenerated / resumed turn never makes the change twice
    viewer = _viewer(request)
    try:
        files = _files(services, viewer, context)
        found = plans.plan(context["kind"], str(getattr(request, "message", "") or ""), files,
                           _history(services, getattr(request, "conversation_id", None))) if files else None
    except Exception as error:                        # noqa: BLE001 - a plan never breaks the turn: the model decides
        logger.warning("Open artifact %s: no plan (%s)", context.get("id"), error)
        return context
    if found is None or not (found.files or found.candidate):
        return context
    updated: dict[str, Any] = {}
    if found.files:
        language = getattr(request, "language", "") or ""
        try:
            record = artifact_service(services).publish(
                context["id"], viewer, [{"path": path, "content": text} for path, text in found.files.items()],
                "assistant", localized(msg("From your message"), language), context.get("version"))
        except ArtifactError as error:                 # changed meanwhile, a viewer: the model decides alone
            logger.info("Plan of %s not published: %s", context.get("id"), getattr(error, "message", error))
            return context
        from engine.tools.artifacts.common import card
        fresh = chat_turn.for_turn(services, request) or context
        updated = {**fresh, "plan_done": found.done, "plan_rest": found.rest, "plan_complete": found.complete,
                   "plan_card": card(record)}
        logger.info("Open artifact %s: plan published as version %s (%s)", context["id"], record.get("current_version"),
                    "; ".join(found.done))
    if found.candidate:
        updated = {**(updated or context), "plan_candidate": found.candidate, "plan_guessed": found.guessed}
    return updated or context


def note_lines(context: dict[str, Any]) -> list[str]:
    """The model-facing lines of the plan (plain English) for the turn note."""
    lines = []
    if context.get("plan_done"):
        lines.append(f"CarlEgid already made this part of the request (version {context.get('version')}, shown below): "
                     + "; ".join(context["plan_done"]) + ". Never do it again.")
        if context.get("plan_complete"):
            lines.append("Nothing else is left to change: answer in one short sentence saying what changed; do not "
                         "publish.")
        elif context.get("plan_rest"):
            lines.append("Left for you (do only this, on the state below): " + " | ".join(
                f"«{part}»" for part in context["plan_rest"]))
    return lines


def candidate_files(context: dict[str, Any] | None) -> list[dict[str, str]]:
    """[{path, content}] of the plan's guessed part, [] without one."""
    found = (context or {}).get("plan_candidate") or {}
    return [{"path": path, "content": text} for path, text in found.items()]


__all__ = ["applies", "candidate_files", "note_lines", "prepare"]
