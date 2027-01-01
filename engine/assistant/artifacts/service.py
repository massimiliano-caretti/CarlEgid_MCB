"""
The artifact operations the HTTP routes (engine/api/routes/files/artifacts.py) and the model's tools
(engine/tools/artifacts) share, with the access rule in one place: an artifact is its owner's; anybody else gets
ArtifactNotFound (404), never a hint that it exists. A shared artifact's page opens with its share token (serving.py).

The API the runtime capabilities (ART-C) build on:

    service = artifact_service(services)               # services: any view with database + settings (+ artifacts)
    service.get(artifact_id, user)                     # the owner's record, else ArtifactNotFound
    service.get_as(artifact_id, user, "editor")        # the record for its owner or a member of that role at least
    service.role(artifact, user)                       # owner | editor | commenter | viewer | None (members.py)
    service.can_view(artifact, viewer)                 # may this viewer open the page? (owner, member, share token, key)
    service.capabilities(artifact)                     # the declared capabilities {name: true | config}
    service.add_asset(artifact_id, user, name, data, mime)   # a file in the asset store -> {id, name, type, size, url}
    service.create(user, title, [], kind)              # no files: the kind's blank (kinds.blank), an empty artifact
    service.import_file(user, filename, data, kind=None)   # an office file made into an artifact (importing.py)

`user` is a Viewer, or a plain user id from in-process code (a tool of the user's own turn, the engine itself).
"""

from __future__ import annotations

import contextlib
import difflib
from dataclasses import dataclass
from typing import Any

import base64
import json

from engine.assistant.artifacts import rendering, serving
from engine.assistant.artifacts.collab import ArtifactSettings, embed_origins, embedding
from engine.assistant.artifacts.members import (EDITOR, OWNER, VIEWER, ArtifactForbidden, ArtifactMembers, at_least,
                                                member_item)
from engine.assistant.artifacts.store import (ArtifactInvalid, ArtifactNotFound, ArtifactStore, clean_kind, entry_path,
                                              file_changes, is_text, not_found)
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

MAX_DIFF_LINES = 2000
WITH_ME, EVERYTHING = "with_me", "everything"
SCOPES = ("mine", "shared", "all", WITH_ME, EVERYTHING)
MAX_EXPORT_ASSET_BYTES = 64 * 1024 * 1024      # the pictures an export may carry
EXPORT_ASSET_FORMATS = {"slides": ("pptx", "odp", "pdf", "png", "html"), "whiteboard": ("svg", "png", "pdf", "html"),
                        "design": ("svg", "png", "pdf", "html", "zip"),
                        "timeline": ("png", "png-dark", "pdf", "html")}
MAX_READ_CHARS = 20_000          # a file's text given to the model (artifact_read)
MAX_SOURCE_CHARS = 1_000_000     # a file's text the interface shows (the panel's Code view)


def texts_of(files: Any) -> dict[str, str]:
    """{path: text} of the text files given to a create / publish (what Kind.needs reads)."""
    if not isinstance(files, list):
        return {}
    return {str(entry["path"]): entry["content"] for entry in files
            if isinstance(entry, dict) and entry.get("path") and isinstance(entry.get("content"), str)}


@dataclass(frozen=True)
class Viewer:
    """Who asks: the signed-in user (None = guest), the key of the page address, and whether the request comes from
    this computer (a guest counts as the owner of the guests' artifacts only there)."""
    user_id: str | None = None
    key: str | None = None
    local: bool = True


def as_viewer(user: Any) -> Viewer:
    return user if isinstance(user, Viewer) else Viewer(user_id=user)


def store_of(services: ConversationStorage) -> ArtifactStore:
    """The engine's store (built at start-up; built here once for an engine assembled without it)."""
    store = getattr(services, "artifacts", None)
    if store is None:
        store = ArtifactStore(services.database, services.settings.paths.data_dir / "artifacts")
        services.artifacts = store
    return store


def artifact_service(services: ConversationStorage) -> "ArtifactService":
    return ArtifactService(store_of(services))


def preview_network(settings: Any) -> bool:
    """interface.html_preview_network: pages may load the allowlisted CDNs (off by default)."""
    return bool(getattr(getattr(settings, "interface", None), "html_preview_network", False))


class ArtifactService:
    def __init__(self, store: ArtifactStore):
        self.store = store

    # ----- access --------------------------------------------------------- #

    @staticmethod
    def is_owner(artifact: dict, user: Any) -> bool:
        viewer = as_viewer(user)
        return artifact.get("user_id") == viewer.user_id and (viewer.user_id is not None or viewer.local)

    def get(self, artifact_id: str, user: Any) -> dict[str, Any]:
        """The record when `user` owns it; ArtifactNotFound otherwise."""
        record = self.store.get(str(artifact_id or "")[:64])
        if record is None or not self.is_owner(record, user):
            raise not_found()
        return record

    def role(self, artifact: dict, user: Any) -> str | None:
        """owner, the member's role (an account it is shared with: members.py), or None."""
        viewer = as_viewer(user)
        if self.is_owner(artifact, viewer):
            return OWNER
        return ArtifactMembers(self.store).role(artifact["id"], viewer.user_id) if viewer.user_id else None

    def get_as(self, artifact_id: str, user: Any, needed: str = VIEWER) -> dict[str, Any]:
        """The record for its owner or a member whose role is at least `needed`: anybody else ArtifactNotFound, a
        member of a lower role ArtifactForbidden."""
        record = self.store.get(str(artifact_id or "")[:64])
        role = self.role(record, user) if record is not None else None
        if role is None:
            raise not_found()
        if not at_least(role, needed):
            raise ArtifactForbidden(msg("Your role on this AppliCE does not allow this"))
        return record

    def can_view(self, artifact: dict, viewer: Any) -> bool:
        """The owner, a member, or a viewer whose key opens it (the share token while shared, a signed key)."""
        viewer = as_viewer(viewer)
        return self.role(artifact, viewer) is not None or self.store.key_matches(artifact, viewer.key)

    @staticmethod
    def capabilities(artifact: dict) -> dict[str, Any]:
        """What the artifact declared, with its kind's own (a deck's files: also for a deck made before)."""
        from engine.assistant.artifacts import kinds
        declared = dict(artifact.get("capabilities") or {})
        found = kinds.KINDS.get(str(artifact.get("kind") or ""))
        return {**dict(found.capabilities), **declared} if found is not None and found.capabilities else declared

    def viewable(self, artifact_id: str, viewer: Viewer) -> dict[str, Any]:
        record = self.store.get(str(artifact_id or "")[:64])
        if record is None or not self.can_view(record, viewer):
            raise not_found()
        return record

    # ----- what callers see ----------------------------------------------- #

    def public(self, record: dict, user: Any, versions: bool = False) -> dict[str, Any]:
        """The owner's view of a record: its addresses (url canonical; view_url = frame_url with the owner's signed key;
        the share link only while shared), pinned, never the token."""
        role = self.role(record, user)
        if role not in (None, OWNER):
            return self._member_view(record, user, role, versions)
        shown = {key: value for key, value in record.items() if key not in ("share_token", "user_id")}
        shown.update(embed=embedding(record), embed_origins=embed_origins(record), role=OWNER, is_owner=True,
                     folder=record.get("folder") or "")
        shown["url"] = serving.page_prefix(record["id"])
        shown["view_url"] = serving.page_prefix(record["id"], self.store.view_key(record))
        shown["frame_url"] = shown["view_url"]          # what the interface frames (never the session token)
        shown["share_url"] = (serving.page_prefix(record["id"], record["share_token"])
                              if record["visibility"] == "shared" and record["share_token"] else "")
        shown["pinned"] = self.store.is_pinned(record["id"], as_viewer(user).user_id)
        if versions:
            shown["versions"] = self.store.versions(record["id"])
        return shown

    def _member_view(self, record: dict, user: Any, role: str, versions: bool) -> dict[str, Any]:
        """A member's view: his own key in the addresses, his role, whose it is; no share link, no owner settings."""
        owner = ArtifactMembers(self.store).owner_name(record.get("user_id"))
        user_id = as_viewer(user).user_id or ""
        shown = member_item(self.store, record, user_id, role, owner)
        shown.update(pinned=self.store.is_pinned(record["id"], user_id), shared_version=None, embed=False)
        if versions:
            shown["versions"] = self.store.versions(record["id"])
        return shown

    def list(self, user: Any, scope: str = "mine", kind: str | None = None, query: str | None = None,
             pinned: bool | None = None, limit: int = 200, conversation_id: str | None = None,
             folder: str | None = None) -> list[dict[str, Any]]:
        """scope: mine | all (the user's own), shared (his own that are shared), with_me (other accounts' shared
        with him: given to his account (members.py) or opened by their link (seen.py)), everything (all + with_me,
        the newest update first after his pinned ones). folder: only the user's own in that folder."""
        if scope not in SCOPES:
            raise ArtifactInvalid(msg("Unknown scope: {scope}", scope=str(scope)[:20]))
        viewer = as_viewer(user)
        if viewer.user_id is None and not viewer.local:
            return []
        own: list[dict[str, Any]] = []
        if scope != WITH_ME:
            records = self.store.list(viewer.user_id, "all" if scope == EVERYTHING else scope, kind or None, query,
                                      pinned, limit, conversation_id, folder)
            own = [{**self._list_item(record), "is_owner": True, "role": OWNER} for record in records]
        if scope not in (WITH_ME, EVERYTHING) or conversation_id or pinned or folder is not None:
            return own
        from engine.assistant.artifacts.seen import SharedWithMe
        given = ArtifactMembers(self.store).shared_with(viewer.user_id, kind or None, query, limit)
        ids = {item["id"] for item in given}
        others = given + [item for item in SharedWithMe(self.store).list(viewer.user_id, kind or None, query, limit)
                          if item["id"] not in ids]
        merged = sorted(own + others, key=lambda item: str(item["updated_at"]), reverse=True)
        return sorted(merged, key=lambda item: not item.get("pinned"))[:limit]       # stable: pinned first

    def _list_item(self, record: dict) -> dict[str, Any]:
        """A row of the list: its page addresses (frame_url with the owner's key: the gallery card's live preview)."""
        view = serving.page_prefix(record["id"], self.store.view_key(record))
        return {**{k: v for k, v in record.items() if k not in ("share_token", "user_id", "embed_origins")},
                "url": serving.page_prefix(record["id"]), "view_url": view, "frame_url": view,
                "folder": record.get("folder") or "", "embed": embedding(record)}

    # ----- changes -------------------------------------------------------- #

    def create(self, user: Any, title: str, files: Any, kind: str = "page", description: str = "", icon: str = "",
               capabilities: Any = None, conversation_id: str | None = None, author: str = "assistant",
               label: str = "", folder: str = "", language: str = "") -> dict[str, Any]:
        """No files (None or []): the kind's blank, an empty document / sheet / board... ready to edit, its sample
        words in the interface `language`."""
        viewer = as_viewer(user)
        from engine.assistant.artifacts import kinds              # lazy: the kinds load only when an artifact is made
        if not files:
            files = [{"path": path, "content": text}
                     for path, text in kinds.blank(clean_kind(kind), title, language).items()]
        capabilities = kinds.declared(clean_kind(kind), capabilities, texts_of(files))   # voice: speech; dashboard:
                                                                                          # its connectors
        record = self.store.create(viewer.user_id, title, file_changes(files, allow_remove=False), kind, description,
                                   icon, capabilities, conversation_id, author, label)
        if folder:
            record = ArtifactSettings(self.store).set_folder(record["id"], folder)
        return self.public(record, viewer, versions=True)

    def import_file(self, user: Any, filename: str, data: bytes, kind: str | None = None, title: str = "",
                    conversation_id: str | None = None, author: str = "user") -> dict[str, Any]:
        """A new artifact made from an office file (importing.py): a spreadsheet, document, slides or dashboard."""
        from engine.assistant.artifacts.importing import ImportRefused, import_file

        try:
            made = import_file(filename, data, clean_kind(kind) if kind else None)
        except ImportRefused as error:
            raise ArtifactInvalid(msg("The file could not be imported: {reason}", reason=str(error)[:300])) from None
        files = [{"path": path, "content": value} if isinstance(value, str)
                 else {"path": path, "base64": base64.b64encode(value).decode("ascii")}
                 for path, value in made.files.items()]
        label = f"Imported from {str(filename or '')[-40:]}"
        return self.create(user, title or made.title, files, made.kind, conversation_id=conversation_id, author=author,
                           label=label)

    def publish(self, artifact_id: str, user: Any, files: Any, author: str = "assistant", label: str = "",
                base_version: int | None = None, force: bool = False, title: str | None = None,
                description: str | None = None, capabilities: Any = None, folder: str | None = None) -> dict[str, Any]:
        """A new version by the owner or an editor (only the owner changes what it declares or its folder). Based on
        an older version than the current one, it is merged with the saves made since (merge.py), or refused with
        ArtifactConflict when both changed the same lines; force publishes it as given ("Keep mine")."""
        record = self.get_as(artifact_id, user, EDITOR)
        owner = self.is_owner(record, user)
        if not owner and (capabilities is not None or folder is not None):
            raise ArtifactForbidden(msg("Only the owner of the AppliCE can decide this"))
        from engine.assistant.artifacts import kinds
        texts = texts_of(files)
        if capabilities is not None:
            capabilities = kinds.declared(record["kind"], capabilities, texts)   # the kind's own are never dropped
        elif texts and (needed := kinds.declared(record["kind"], record.get("capabilities") or {}, texts)) != (
                record.get("capabilities") or {}):
            capabilities = needed                     # a dashboard given a connector source: declared with it
        from engine.assistant.artifacts.merge import publish_merged    # a save based on an older version: merged
        updated, merged = publish_merged(
            self.store, record["id"], file_changes(files), base_version, force,
            lambda changes, base: self.store.publish(record["id"], changes, author, label, base, force, title,
                                                     description, capabilities, author_id=as_viewer(user).user_id),
            who=author)
        if folder is not None:
            updated = ArtifactSettings(self.store).set_folder(record["id"], folder)
        return {**self.public(updated, user, versions=True), "merged_with": merged}

    def restore(self, artifact_id: str, user: Any, version: int, author: str = "user") -> dict[str, Any]:
        record = self.get_as(artifact_id, user, EDITOR)
        restored = self.store.restore(record["id"], int(version), author, author_id=as_viewer(user).user_id)
        return self.public(restored, user, versions=True)

    def pin(self, artifact_id: str, user: Any, pinned: bool = True) -> dict[str, Any]:
        record = self.get_as(artifact_id, user, VIEWER)
        self.store.pin(record["id"], as_viewer(user).user_id, pinned)
        return self.public(record, user)

    def share(self, artifact_id: str, user: Any, visibility: str, rotate: bool = False) -> dict[str, Any]:
        record = self.get(artifact_id, user)
        return self.public(self.store.share(record["id"], visibility, rotate), user)

    def delete(self, artifact_id: str, user: Any) -> bool:
        return self.store.delete(self.get(artifact_id, user)["id"])

    def add_asset(self, artifact_id: str, user: Any, name: str, data: bytes, mime: str) -> dict[str, Any]:
        """A file in the artifact's asset store: its record with the address the page loads it from."""
        record = self.get_as(artifact_id, user, EDITOR)
        asset = self.store.add_asset(record["id"], as_viewer(user).user_id, name, data, mime)
        return {**{k: v for k, v in asset.items() if k != "user_id"},
                "url": serving.page_prefix(record["id"]) + f"_assets/{asset['id']}"}

    def _export_assets(self, record: dict, fmt: str, number: int,
                       wanted: tuple[str, ...] = ()) -> dict[str, bytes]:
        """The pictures of the asset store (images added from the page: a deck, a whiteboard, a design) for the
        exports that draw them; a board's live state (its db document) for an export of its current version; the
        audio a voice studio's export names, an animated explanation's narration and a CodiCEBook's large figures
        (`wanted`: asset ids, rendering.export_assets)."""
        if wanted:
            listed = {asset["id"]: asset for asset in self.store.assets(record["id"])}
            given, room = {}, MAX_EXPORT_ASSET_BYTES
            for asset in (listed[asset_id] for asset_id in wanted if asset_id in listed):
                if int(asset["size"]) <= room:
                    with contextlib.suppress(ArtifactNotFound):       # its bytes are gone: the export says what is missing
                        given[f"_assets/{asset['id']}"] = self.store.read_blob(record["id"], asset["sha256"], asset["size"])
                        room -= int(asset["size"])
            return given
        if record["kind"] == "board" and number == int(record["current_version"]):
            from engine.assistant.artifacts.kinds import kanban
            from engine.assistant.artifacts.runtime.db import ArtifactDatabase

            found = ArtifactDatabase(self.store.database).get(record["id"], kanban.COLLECTION, kanban.DOCUMENT)
            return {kanban.LIVE: json.dumps(found["data"], ensure_ascii=False).encode("utf-8")} if found else {}
        if record["kind"] == "form" and fmt == "csv":
            from engine.assistant.artifacts.kinds import form
            from engine.assistant.artifacts.runtime.form_responses import live_json
            return {form.LIVE: live_json(self.store.database, record["id"])}     # export() checked the role
        if fmt not in EXPORT_ASSET_FORMATS.get(record["kind"], ()):
            return {}
        found: dict[str, bytes] = {}
        total = 0
        for asset in self.store.assets(record["id"]):
            size = int(asset["size"])
            if not str(asset.get("type", "")).startswith("image/") or total + size > MAX_EXPORT_ASSET_BYTES:
                continue
            found[f"_assets/{asset['id']}"] = self.store.read_blob(record["id"], asset["sha256"], asset["size"])
            total += int(asset["size"])
        return found

    # ----- sharing with accounts, the link, folders, copies (members.py, collab.py) ----- #

    def members(self, artifact_id: str, user: Any, find: str = "") -> dict[str, Any]:
        """The accounts it is shared with, the known ones it could be shared with, and those named exactly by
        `find` (the owner only)."""
        record = self.get(artifact_id, user)
        members = ArtifactMembers(self.store)
        listed = members.listing(record["id"])
        given = {member["user_id"] for member in listed}
        found = members.find(record.get("user_id"), find) if find else []
        return {"members": listed, "candidates": [person for person in members.candidates(record.get("user_id"))
                                                  if person["user_id"] not in given],
                "found": [person for person in found if person["user_id"] not in given]}

    def set_member(self, artifact_id: str, user: Any, member_id: str, role: str) -> dict[str, Any]:
        record = self.get(artifact_id, user)
        ArtifactMembers(self.store).set(record["id"], member_id, role, as_viewer(user).user_id)
        return self.members(record["id"], user)

    def remove_member(self, artifact_id: str, user: Any, member_id: str) -> dict[str, Any]:
        """Revoked at once: his key stops opening the page (store.key_member checks the row at every request)."""
        record = self.get(artifact_id, user)
        ArtifactMembers(self.store).remove(record["id"], member_id)
        return self.members(record["id"], user)

    def leave(self, artifact_id: str, user: Any) -> bool:
        """A member takes it out of his own list (his access with it); the artifact is untouched."""
        return ArtifactMembers(self.store).remove(str(artifact_id or "")[:64], as_viewer(user).user_id or "")

    def set_link(self, artifact_id: str, user: Any, **settings: Any) -> dict[str, Any]:
        """shared_version (None = always the latest), embed, embed_origins: only the owner."""
        record = self.get(artifact_id, user)
        given = {name: value for name, value in settings.items() if value is not ...}
        changed = ArtifactSettings(self.store).set_link(record["id"], given.get("shared_version", ...),
                                                        given.get("embed", ...), given.get("embed_origins", ...))
        return self.public(changed, user)

    def set_folder(self, artifact_id: str, user: Any, folder: Any) -> dict[str, Any]:
        record = self.get(artifact_id, user)
        return self.public(ArtifactSettings(self.store).set_folder(record["id"], folder), user)

    def folders(self, user: Any) -> list[dict[str, Any]]:
        return ArtifactSettings(self.store).folders(as_viewer(user).user_id)

    def copy(self, artifact_id: str, user: Any, title: str = "") -> dict[str, Any]:
        """"Save a copy": the version the viewer sees (by his role, or by the key of the link he has: then the link's
        version when the owner fixed one) as a new artifact of his own."""
        viewer = as_viewer(user)
        if viewer.user_id is None and not viewer.local:
            raise not_found()
        record = self.store.get(str(artifact_id or "")[:64])
        if record is None or not self.can_view(record, viewer):
            raise not_found()
        version = int(record["current_version"])
        if self.role(record, viewer) is None and self.store.is_share_key(record, viewer.key) and record.get("shared_version"):
            version = int(record["shared_version"])
        made = ArtifactSettings(self.store).copy(record, version, viewer.user_id, title)
        return self.public(made, viewer, versions=True)

    # ----- reading -------------------------------------------------------- #

    def files(self, artifact_id: str, user: Any, version: int | None = None) -> dict[str, Any]:
        record = self.get_as(artifact_id, user, VIEWER)
        number = int(version or record["current_version"])
        manifest = self.store.manifest(record["id"], number)
        return {"version": number, "entry": entry_path(record["kind"], manifest) or "",
                "source": rendering.source_entry(record["kind"], manifest) or "",
                "files": [{"path": path, **entry} for path, entry in sorted(manifest.items())]}

    def diff(self, artifact_id: str, user: Any, version: int, against: int | None = None) -> dict[str, Any]:
        """The text diff of the entry file between two versions (against: the one before by default)."""
        record = self.get_as(artifact_id, user, VIEWER)
        older = int(against) if against is not None else int(version) - 1
        new_text, path = self._entry_text(record, int(version))
        old_text, _ = self._entry_text(record, older) if older >= 1 else ("", path)
        lines = list(difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), f"v{older}/{path}",
                                          f"v{version}/{path}", lineterm=""))
        added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
        removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
        return {"version": int(version), "against": older, "path": path, "diff": "\n".join(lines[:MAX_DIFF_LINES]),
                "added": added, "removed": removed, "truncated": len(lines) > MAX_DIFF_LINES}

    def _entry_text(self, record: dict, version: int) -> tuple[str, str]:
        manifest = self.store.manifest(record["id"], version)
        path = rendering.source_entry(record["kind"], manifest) or ""
        if not path:
            return "", path
        data, _ = self.store.read_file(record["id"], version, path)
        return data.decode("utf-8", "replace"), path

    def read(self, artifact_id: str, user: Any, path: str | None = None, version: int | None = None,
             limit: int = MAX_READ_CHARS) -> dict[str, Any]:
        """The record, its versions and files, and the text of one file (the entry file by default), at most `limit`
        characters of it."""
        record = self.get_as(artifact_id, user, VIEWER)
        listing = self.files(record["id"], user, version)
        wanted = path or listing["source"] or listing["entry"]
        found = next((entry for entry in listing["files"] if entry["path"] == wanted), None)
        if found is None:
            raise ArtifactInvalid(msg("AppliCE file not found"))
        result = {"artifact": self.public(record, user, versions=True), **listing, "path": wanted}
        if is_text(found["type"]):
            data, _ = self.store.read_file(record["id"], listing["version"], wanted)
            text = data.decode("utf-8", "replace")
            result.update(content=text[:limit], truncated=len(text) > limit)
        return result

    def export(self, artifact_id: str, user: Any, fmt: str, version: int | None = None) -> dict[str, Any]:
        """A version exported by its kind (pdf, pptx, md, html, ...): {ok, filename, media_type, base64, message,
        formats}; ok False says why (a missing tool is named, never installed)."""
        record = self.get_as(artifact_id, user, VIEWER)
        number = int(version or record["current_version"])
        manifest = self.store.manifest(record["id"], number)
        read = lambda path, entry: self.store.read_blob(record["id"], entry["sha256"], entry["size"])  # noqa: E731
        formats = self._formats(record, user, manifest, read)
        if record["kind"] == "form" and str(fmt or "").lower() == "csv" and not at_least(self.role(record, user), EDITOR):
            raise ArtifactForbidden(msg("Only the owner of the AppliCE and its editors see its responses"))
        wanted = rendering.export_assets(record["kind"], str(fmt or "").lower()[:10], manifest, read)
        result = rendering.export(record["kind"], str(fmt or "").lower()[:10], manifest, read, title=record["title"],
                                  assets=self._export_assets(record, str(fmt or "").lower(), number, wanted))
        return {"ok": result.ok, "filename": result.filename, "media_type": result.media_type,
                "base64": base64.b64encode(result.content).decode("ascii") if result.ok else "",
                "message": result.message, "formats": formats}

    def _formats(self, record: dict, user: Any, manifest: dict, read: Any) -> list[str]:
        """The kind's export formats; a form's responses (csv) only for its owner and editors, and only when it
        collects them (runtime/form_responses.py)."""
        formats = rendering.formats(record["kind"])
        if record["kind"] != "form":
            return formats
        from engine.assistant.artifacts.kinds import form
        from engine.assistant.artifacts.kinds.form_text import collecting
        entry = manifest.get(form.ENTRY)
        source = read(form.ENTRY, entry).decode("utf-8", "replace") if entry else ""
        if at_least(self.role(record, user) or "", EDITOR) and collecting(form.load({form.ENTRY: source})):
            return formats
        return [name for name in formats if name != "csv"]
