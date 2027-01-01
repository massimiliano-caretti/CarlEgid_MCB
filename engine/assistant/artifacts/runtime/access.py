"""
The one door of the runtime to the artifacts core: which artifact, may this viewer see it, what it declared.

The core (engine/assistant/artifacts/service.py: the records, versions and sandboxed serving) is reached ONLY here,
through five names it exposes:

  get(artifact_id, user)         the artifact record (a dict with at least id, user_id, title) or None
  can_view(artifact, viewer)     whether the viewer may open it: its owner, or a shared one with its link
  capabilities(artifact)         what the artifact declared at publish ({name: config} or a list of names)
  add_asset(artifact, ...)       a file added to the artifact's asset store (files.py)
  publish(artifact, files=, label=, author=, user_id=[, base_version=, force=])   a new version, saved by the page
                                  (publish.py); based on an older version: merged or refused (merge.py)
  read_asset(artifact, asset_id)  (bytes, type, name) of an asset, or None (optional: the speech downloads)
  role(artifact, viewer)          owner | editor | commenter | viewer (an account it is shared with) | None (optional:
                                  a stand-in without it has the owner and the link only)
  read_source(artifact, path)     the bytes of a file of its current version, or None (optional: a form's responses)
  remove_asset(artifact, asset_id)  a file of the asset store removed (optional: a deleted response's upload)

`core(services)` is CoreAdapter over the engine's ArtifactService (the container's `artifacts` is the store); a test
may put any object with the five names there instead. The
`viewer` handed to can_view is a dict {user, user_id, local, admin, share_token}: `share_token` is the token of a
shared link the interface opened the artifact with (header X-CarlEgid-Share), None otherwise.

open_artifact() answers RuntimeRefused(404) for an artifact the viewer may not see (never revealing that it exists)
and require() RuntimeRefused(403) for a capability the artifact did not declare: every route and tool of the runtime
starts with these two.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.assistant.artifacts.runtime import CAPABILITIES
from engine.assistant.artifacts.runtime.viewer import Viewer, viewer_for
from engine.core.i18n import msg
from engine.core.ids import is_valid_id
from engine.core.service_views import ConversationStorage



class RuntimeRefused(Exception):
    """A runtime call refused: the HTTP status and the message shown to the user (a msg())."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Opened:
    """An artifact this viewer may see, with what it declared."""
    artifact: dict[str, Any]
    viewer: Viewer
    declared: frozenset[str]
    role: str = "link"                     # owner | editor | commenter | viewer (members.py) | link (its share link)

    @property
    def artifact_id(self) -> str:
        return str(self.artifact["id"])

    @property
    def owner_id(self) -> str | None:
        return self.artifact.get("user_id")


class CoreAdapter:
    """The five names above over the artifacts core (engine/assistant/artifacts/service.py)."""

    def __init__(self, service: Any):
        self.service = service

    def get(self, artifact_id: str, user: dict[str, Any] | None) -> dict[str, Any] | None:
        return self.service.store.get(str(artifact_id)[:64])          # the access check is can_view's

    def can_view(self, artifact: dict[str, Any], viewer: dict[str, Any]) -> bool:
        from engine.assistant.artifacts.service import Viewer as CoreViewer
        return self.service.can_view(artifact, CoreViewer(viewer["user_id"], viewer["share_token"], viewer["local"]))

    def capabilities(self, artifact: dict[str, Any]) -> dict[str, Any]:
        return self.service.capabilities(artifact)

    def role(self, artifact: dict[str, Any], viewer: dict[str, Any]) -> str | None:
        from engine.assistant.artifacts.service import Viewer as CoreViewer
        return self.service.role(artifact, CoreViewer(viewer["user_id"], None, viewer["local"]))

    def add_asset(self, artifact: dict[str, Any], name: str, data: bytes, content_type: str,
                  added_by: str | None = None) -> dict[str, Any]:
        from engine.assistant.artifacts import serving
        asset = self.service.store.add_asset(artifact["id"], added_by, name, data, content_type)
        return {"id": asset["id"], "url": serving.page_prefix(artifact["id"]) + f"_assets/{asset['id']}"}

    def read_asset(self, artifact: dict[str, Any], asset_id: str) -> tuple[bytes, str, str] | None:
        """(bytes, media type, name) of a file of the artifact's asset store, None when it has no such asset."""
        found = self.service.store.asset(artifact["id"], str(asset_id or "")[:64])
        if found is None:
            return None
        return self.service.store.read_blob(artifact["id"], found["sha256"], found["size"]), found["type"], found["name"]

    def read_source(self, artifact: dict[str, Any], path: str) -> bytes | None:
        """The bytes of a file of the artifact's current version, None when it has no such file."""
        store = self.service.store
        entry = store.manifest(artifact["id"], int(artifact["current_version"])).get(path)
        return store.read_blob(artifact["id"], entry["sha256"], entry["size"]) if entry else None

    def remove_asset(self, artifact: dict[str, Any], asset_id: str) -> bool:
        """A file of the asset store removed; its bytes too unless another asset or a version still names them."""
        store, artifact_id = self.service.store, artifact["id"]
        found = store.asset(artifact_id, str(asset_id or "")[:64])
        if found is None:
            return False
        with store.database.transaction() as connection:
            connection.execute("DELETE FROM artifact_assets WHERE artifact_id = ? AND id = ?", (artifact_id, found["id"]))
            kept = connection.execute(
                "SELECT 1 FROM artifact_assets WHERE artifact_id = ? AND sha256 = ? UNION ALL SELECT 1 FROM "
                "artifact_versions WHERE artifact_id = ? AND instr(manifest, ?) > 0 LIMIT 1",
                (artifact_id, found["sha256"], artifact_id, found["sha256"])).fetchone()
        if not kept:
            (store._blob_folder(artifact_id) / found["sha256"]).unlink(missing_ok=True)   # content-addressed
        return True

    def publish(self, artifact: dict[str, Any], files: dict[str, str | None], label: str = "", author: str = "page",
                user_id: str | None = None, base_version: int | None = None, force: bool = False,
                title: str | None = None) -> dict[str, Any]:
        """A new version (title: a new name, else the current one); based on an older one it is merged with the
        saves made since, or refused (merge.py)."""
        from engine.assistant.artifacts.merge import publish_merged
        from engine.assistant.artifacts.store import file_changes
        changes = file_changes([{"path": path} if text is None else {"path": path, "content": text}
                                for path, text in files.items()])
        store = self.service.store
        record, merged = publish_merged(
            store, artifact["id"], changes, base_version, force,
            lambda rebased, base: store.publish(artifact["id"], rebased, author, label, base, force, title,
                                                author_id=user_id),
            who=author)
        return {"version": int(record["current_version"]), "merged_with": merged}


def core(services: ConversationStorage) -> Any:
    """The artifacts core seen through CoreAdapter (or a stand-in with the same five names put in `artifacts`)."""
    from engine.assistant.artifacts.service import artifact_service
    from engine.assistant.artifacts.store import ArtifactStore
    found = getattr(services, "artifacts", None)
    if found is not None and not isinstance(found, ArtifactStore):
        return found
    try:
        return CoreAdapter(artifact_service(services))
    except (AttributeError, OSError) as exc:
        raise RuntimeRefused(503, msg("AppliCE are not available")) from exc


def declared_capabilities(backend: Any, artifact: dict[str, Any]) -> frozenset[str]:
    """The known capabilities the artifact declared (a dict's keys or a list's names; anything else ignored)."""
    raw = backend.capabilities(artifact)
    names = raw.keys() if isinstance(raw, dict) else raw if isinstance(raw, (list, tuple, set, frozenset)) else ()
    return frozenset(str(name) for name in names if str(name) in CAPABILITIES)


def open_artifact(services: ConversationStorage, artifact_id: str, user: dict[str, Any] | None, local: bool,
                  admin: bool, share_token: str | None = None) -> Opened:
    """The artifact if the viewer may see it, else RuntimeRefused(404). A network request with nobody signed in is
    never a viewer (the gate already refuses it; checked again here)."""
    if user is None and not local:
        raise RuntimeRefused(404, msg("AppliCE not found"))
    backend = core(services)
    artifact = backend.get(artifact_id, user) if is_valid_id(artifact_id) else None
    viewer_access = {"user": user, "user_id": user["id"] if user else None, "local": local, "admin": admin,
                     "share_token": share_token or None}
    if not artifact or not backend.can_view(artifact, viewer_access):
        raise RuntimeRefused(404, msg("AppliCE not found"))
    viewer = viewer_for(user, artifact, admin)
    role = "owner" if viewer.is_owner else (getattr(backend, "role", lambda *_: None)(artifact, viewer_access) or "link")
    return Opened(artifact, viewer, declared_capabilities(backend, artifact), role)


def require(opened: Opened, capability: str) -> None:
    """RuntimeRefused(403) unless the artifact declared `capability`."""
    if capability not in opened.declared:
        raise RuntimeRefused(403, msg("This AppliCE did not declare the capability {capability}",
                                      capability=capability))


def require_editor(opened: Opened) -> None:
    """RuntimeRefused(403) unless the viewer owns the artifact or it is shared with him as an editor."""
    if not opened.viewer.is_owner and opened.role != "editor":
        raise RuntimeRefused(403, msg("Only the owner of the AppliCE or an editor can change it"))


def require_commenter(opened: Opened) -> None:
    """RuntimeRefused(403) for an account it is shared with as a viewer only (the link's viewers comment as before)."""
    if opened.role == "viewer":
        raise RuntimeRefused(403, msg("Your role on this AppliCE does not allow comments"))


def require_owner(opened: Opened) -> None:
    """RuntimeRefused(403) unless the viewer owns the artifact (a permission only its owner gives)."""
    if not opened.viewer.is_owner:
        raise RuntimeRefused(403, msg("Only the owner of the AppliCE can decide this"))
