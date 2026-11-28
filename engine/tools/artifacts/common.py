"""Shared helpers of the artifact tools: the service and the viewer of the turn, a record in a few lines, its card."""

from __future__ import annotations

from engine.assistant.artifacts.service import ArtifactService, Viewer, artifact_service
from engine.core.service_views import ConversationStorage
from engine.tools.framework.base import ToolContext

GROUP = "artifacts"


def service_of(context: ToolContext) -> ArtifactService:
    services: ConversationStorage = context.services
    return artifact_service(services)


def viewer_of(context: ToolContext) -> Viewer:
    """The turn's user; a network user's turn is never taken for the local guest."""
    return Viewer(user_id=context.user_id, local=not getattr(context, "restricted", False))


def target_id(service: ArtifactService, viewer: Viewer, given: str, context: ToolContext, updating: bool) -> str:
    """The artifact a call means while one is open beside the chat (the owner, 2026-11-16: a 9B model mistypes the
    id): the given id when the user can open it, else the open artifact's; no id on an update (edits, ops, a base
    version) is the open one too. Without an open artifact: the given id, untouched."""
    from engine.assistant.artifacts.store import ArtifactError
    from engine.core.ids import is_valid_id

    opened = str(getattr(context, "open_artifact_id", "") or "")
    if not opened or given == opened:
        return given
    if not given:
        return opened if updating else given
    if is_valid_id(given):
        try:
            service.get(given, viewer)
            return given
        except ArtifactError:
            pass
    return opened


def summary(record: dict) -> str:
    """One artifact in one line: title, kind, version, id, address."""
    flags = " · pinned" if record.get("pinned") else ""
    flags += " · shared" if record.get("visibility") == "shared" else ""
    return (f'"{record["title"]}" ({record["kind"]}, version {record["current_version"]}{flags}) id {record["id"]} '
            f'{record.get("url", "")}')


def card(record: dict) -> dict:
    """The chat card of a published artifact ("Open the artifact", ART-B renders it)."""
    return {"kind": "artifact", "id": record["id"], "title": record["title"], "artifact_kind": record["kind"],
            "version": record["current_version"], "url": record["url"], "view_url": record.get("view_url", "")}
