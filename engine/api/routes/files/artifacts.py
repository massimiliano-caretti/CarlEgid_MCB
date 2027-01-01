"""
Artifacts (docs/ARTIFACTS.md §2-3): the typed API of the gallery and the viewer, and the sandboxed pages.

  GET    /api/artifacts                          ?scope=mine|shared|all|with_me|everything&kind=&q=&pinned=&conversation_id=
                                                 &folder= the list (with_me: other accounts' shared with the caller:
                                                 given to his account (members.py) or opened by their link, seen.py)
  POST   /api/artifacts                          create {title, description, icon, kind, files, capabilities, label};
                                                 no files (or []): the kind's empty artifact (kinds.blank)
  POST   /api/artifacts/import                   multipart: file, kind?, title?, conversation_id?: an office file
                                                 (.xlsx .ods .csv / .docx .odt .rtf .md / .pptx .odp ...) made into a
                                                 new spreadsheet, document, slides or dashboard (importing.py)
  GET    /api/artifacts/examples                 the examples CarlEgid ships (the page's Inspiration tab), read-only
  GET    /api/artifacts/kinds                    the kinds this engine stores (the page's create tiles)
  POST   /api/artifacts/shared                   {link}: another account's shared artifact opened by its link,
                                                 recorded in the caller's "Shared with you" (signed in only)
  DELETE /api/artifacts/shared/{id}              out of the caller's "Shared with you" (the artifact is untouched)
  GET    /api/artifacts/canvas/{document_id}     {artifact_id}: the document artifact an old canvas document (a
                                                 tool result or a recording of before) was copied into, or null
  GET    /api/artifacts/{id}                     the record with its versions
  PUT    /api/artifacts/{id}                     a new version {files (null content removes), label, title?,
                                                 description?, base_version?, force?}; based on an older version it
                                                 is merged with the saves made since (merged_with), or 409 with the
                                                 current version and the overlapping lines (merge.py)
  POST   /api/artifacts/{id}/restore             {version}: a new version with that version's files
  POST   /api/artifacts/{id}/fix                 {error, where, attempt}: the user's "Fix" on the page's error bar: a
                                                 targeted change by the model, published as a new version
                                                 (autofix.py); {ok, version, changed} or {ok: false, message}
  GET    /api/artifacts/{id}/versions/{n}/diff   ?against=m: the text diff of the entry file
  POST   /api/artifacts/{id}/pin | /unpin
  POST   /api/artifacts/{id}/share               {visibility, rotate}: rotating the token revokes the old link
  DELETE /api/artifacts/{id}                     permanent, files removed (the interface confirms first)
  GET    /api/artifacts/{id}/app                 "Install as an app": the install page's address on the artifacts origin
                                                 with a key of 90 days (install_app.py; interface.applice_install)
  GET    /api/artifacts/{id}/files               ?version=: the files of a version
  GET    /api/artifacts/{id}/source              ?path=&version=: one file's text as stored (the panel's Code view)
  POST   /api/artifacts/{id}/assets              upload an image / video / audio / PDF / font to the asset store
  GET    /a/{id}/[@key/][v/{n}/]{path}           the page and its files (engine/assistant/artifacts/serving.py)
  GET    /a/_example/{name}/{path}               a shipped example's page: same sandbox and policy, no runtime bridge
  GET    /a/{id}/@key/_app/{name}                the AppliCE installed as an app: install page, manifest, worker
  GET    /a/_vendor/{file}                       a vendored library (public code, no key): one address for every page
                                                 of the artifacts origin (serving.shared_vendor)
  GET    /a/_run/{file}, /a/_pyodide/{v}/{file}  the Run panel's runner page and the local Pyodide (artifact_run.py)
  GET    /a/_mod/{account}/{name}/@key/          an interface mod's panel (RG-9, interface_mods/panel.py): opaque

Every /api/artifacts route acts on the caller's own artifacts, or on one shared with his account within his role
(members.py: viewer reads, editor also publishes and restores; only the owner shares and deletes): anybody else 404.
Sharing with accounts, the link's version, embedding, folders and copies: artifact_collab.py. A page opens for its
owner (a session sends him on to the address with his signed key, so the page's relative files carry it) or with the
key in its address (/a/<id>/@<key>/..., or ?view=<key>, sent on to that form); anything else is 404. The network gate lets GET /a/ through: the route decides.
"""

from __future__ import annotations

import asyncio
import mimetypes
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.artifacts import Artifact, ArtifactApp, ArtifactAsset, ArtifactDeleted, ArtifactDiff, \
    ArtifactExampleList, ArtifactExport, ArtifactFiles, ArtifactFix, ArtifactKinds, ArtifactList, ArtifactSource, \
    CanvasCopy, SharedArtifact, SharedForgotten
from engine.api.dependencies import get_access, get_services, read_upload
from engine.api import artifacts_origin
from engine.api.routes.files import artifact_run
from engine.assistant.artifacts.export_mark import marked_export
from engine.assistant.artifacts import canvas_migration, examples, isolation, serving
from engine.assistant.artifacts.collab import frame_ancestors
from engine.assistant.artifacts.seen import SharedWithMe
from engine.assistant.artifacts.runtime import bridge, compat
from engine.assistant.artifacts.service import MAX_SOURCE_CHARS, ArtifactService, Viewer, artifact_service, \
    preview_network
from engine.assistant.artifacts.limits import offered_kinds, switched_off
from engine.assistant.artifacts.store import MAX_BINARY_FILE_BYTES, ArtifactConflict, ArtifactError
from engine.core.i18n import msg
from engine.core.service_views import ChatModels, ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(tags=["artifacts"])


class FileBody(BaseModel):
    path: str
    content: str | None = None               # text
    base64: str | None = None                # binary; neither one (on PUT) removes the file
    type: str | None = None                  # media type, else from the extension


class CreateBody(BaseModel):
    title: str = Field("", max_length=400)
    description: str = ""
    icon: str = ""
    kind: str = "page"
    files: list[FileBody] = []                # none: the kind's blank (an empty document, sheet, board...)
    capabilities: dict[str, Any] | list[str] | None = None
    label: str = ""
    conversation_id: str | None = None
    folder: str = Field("", max_length=200)
    language: str = Field("", max_length=16)  # the interface language: the sample words of a blank (no files)


class PublishBody(BaseModel):
    files: list[FileBody] = []
    label: str = ""
    title: str | None = None
    description: str | None = None
    capabilities: dict[str, Any] | list[str] | None = None
    base_version: int | None = None
    force: bool = False
    folder: str | None = Field(None, max_length=200)      # the owner only


class RestoreBody(BaseModel):
    version: int


class FixBody(BaseModel):
    error: str = Field(..., max_length=4000)  # the page's error, as the bridge's "error" notice carried it
    where: str = Field("", max_length=300)
    attempt: int = 1


class ShareBody(BaseModel):
    visibility: str
    rotate: bool = False


class SharedLinkBody(BaseModel):
    link: str = Field(..., max_length=2000)


def _viewer(access: Access, key: str | None = None) -> Viewer:
    return Viewer(user_id=access.user["id"] if access.user else None, key=key, local=access.local)


def _service(services: ConversationStorage) -> ArtifactService:
    return artifact_service(services)


async def _run(function, *args, **kwargs):
    """The operation in a worker thread (files are written), its ArtifactError as the HTTP answer."""
    try:
        return await asyncio.to_thread(function, *args, **kwargs)
    except ArtifactConflict as error:
        raise HTTPException(status_code=409, detail={"message": str(error.message), **error.extra}) from None
    except ArtifactError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from None


def _files(files: list[FileBody]) -> list[dict]:
    return [file.model_dump() for file in files]


# --------------------------------------------------------------------------- #
# The API
# --------------------------------------------------------------------------- #

@router.get("/api/artifacts", **typed(ArtifactList))
async def list_artifacts(scope: str = "mine", kind: str | None = None, q: str | None = None,
                         pinned: bool | None = None, conversation_id: str | None = None, folder: str | None = None,
                         access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """conversation_id: only the artifacts that chat created (the chat's own list beside the conversation); folder:
    only the caller's own in that folder ("" = in none)."""
    found = await _run(_service(services).list, _viewer(access), scope, kind, q, pinned,
                       conversation_id=conversation_id, folder=folder)
    return {"artifacts": found}


@router.post("/api/artifacts", **typed(Artifact))
async def create_artifact(body: CreateBody, access: Access = Depends(get_access),
                          services: ConversationStorage = Depends(get_services)):
    refused = switched_off(services.settings, body.kind or "")
    if refused:
        raise HTTPException(status_code=403, detail=refused)
    return await _run(_service(services).create, _viewer(access), body.title, _files(body.files), body.kind,
                      body.description, body.icon, body.capabilities, body.conversation_id, "user", body.label,
                      body.folder, body.language)


@router.post("/api/artifacts/import", **typed(Artifact))
async def import_artifact(file: UploadFile = File(...), kind: str | None = Form(None), title: str = Form(""),
                          conversation_id: str | None = Form(None), access: Access = Depends(get_access),
                          services: ConversationStorage = Depends(get_services)):
    """An office file made into a new artifact of the caller's: the kind from the extension unless given."""
    from engine.assistant.artifacts.importing import MAX_IMPORT_BYTES

    data = await read_upload(file, MAX_IMPORT_BYTES)
    return await _run(_service(services).import_file, _viewer(access), file.filename or "file", data, kind or None,
                      title[:400], conversation_id)


@router.get("/api/artifacts/examples", **typed(ArtifactExampleList))
async def artifact_examples():
    """The examples CarlEgid ships (no user data: the same for everybody), with their sources to copy from."""
    return {"examples": await asyncio.to_thread(examples.listing)}


@router.get("/api/artifacts/kinds", **typed(ArtifactKinds))
async def artifact_kinds(services: ConversationStorage = Depends(get_services)):
    """The kinds a user may create here: those this engine stores, less a kind its setting turns off."""
    return {"kinds": offered_kinds(services.settings)}


@router.post("/api/artifacts/shared", **typed(SharedArtifact))
async def open_shared_artifact(body: SharedLinkBody, access: Access = Depends(get_access),
                               services: ConversationStorage = Depends(get_services)):
    """Another account's shared artifact, by the link its owner gave: checked (still shared, that token) and kept
    in the caller's "Shared with you" when he is signed in."""
    shared = SharedWithMe(_service(services).store)
    return await _run(shared.open, access.user["id"] if access.user else None, body.link)


@router.delete("/api/artifacts/shared/{artifact_id}", **typed(SharedForgotten))
async def forget_shared_artifact(artifact_id: str, access: Access = Depends(get_access),
                                 services: ConversationStorage = Depends(get_services)):
    service = _service(services)
    seen = await _run(SharedWithMe(service.store).forget, access.user["id"] if access.user else None, artifact_id)
    left = await _run(service.leave, artifact_id, _viewer(access)) if access.user else False
    return {"forgotten": bool(seen or left)}


@router.get("/api/artifacts/canvas/{document_id}", **typed(CanvasCopy))
async def canvas_copy(document_id: str, access: Access = Depends(get_access),
                      services: ConversationStorage = Depends(get_services)):
    """The artifact an old canvas document lives in now (the canvas editor was removed, docs/ARTIFACTS.md §9): its
    id when the caller may open it, else null (never a hint that another account's document exists)."""
    def copied() -> str | None:
        artifact_id = canvas_migration.artifact_for(services.database, str(document_id)[:64])
        if artifact_id is None:
            return None
        try:
            _service(services).get_as(artifact_id, _viewer(access))
        except ArtifactError:
            return None
        return artifact_id
    return {"artifact_id": await asyncio.to_thread(copied)}


@router.get("/api/artifacts/{artifact_id}", **typed(Artifact))
async def get_artifact(artifact_id: str, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    service, viewer = _service(services), _viewer(access)
    record = await _run(service.get_as, artifact_id, viewer)            # the owner or an account it is shared with
    return await _run(service.public, record, viewer, True)


@router.put("/api/artifacts/{artifact_id}", **typed(Artifact))
async def publish_artifact(artifact_id: str, body: PublishBody, access: Access = Depends(get_access),
                           services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).publish, artifact_id, _viewer(access), _files(body.files), "user",
                      body.label, body.base_version, body.force, body.title, body.description, body.capabilities,
                      body.folder)


@router.post("/api/artifacts/{artifact_id}/restore", **typed(Artifact))
async def restore_artifact(artifact_id: str, body: RestoreBody, access: Access = Depends(get_access),
                           services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).restore, artifact_id, _viewer(access), body.version)


@router.post("/api/artifacts/{artifact_id}/fix", **typed(ArtifactFix))
async def fix_artifact(artifact_id: str, body: FixBody, access: Access = Depends(get_access),
                       services: ChatModels = Depends(get_services)):
    """The user's click on "Fix" (never called otherwise): one attempt of the targeted fix (autofix.py)."""
    from engine.assistant.artifacts.autofix import fix
    try:
        return await fix(services, _viewer(access), artifact_id, body.error, body.where, body.attempt)
    except ArtifactError as error:
        raise HTTPException(status_code=error.status, detail=error.message) from None


@router.get("/api/artifacts/{artifact_id}/versions/{number}/diff", **typed(ArtifactDiff))
async def diff_artifact(artifact_id: str, number: int, against: int | None = None,
                        access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).diff, artifact_id, _viewer(access), number, against)


@router.post("/api/artifacts/{artifact_id}/pin", **typed(Artifact))
async def pin_artifact(artifact_id: str, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).pin, artifact_id, _viewer(access), True)


@router.post("/api/artifacts/{artifact_id}/unpin", **typed(Artifact))
async def unpin_artifact(artifact_id: str, access: Access = Depends(get_access),
                         services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).pin, artifact_id, _viewer(access), False)


@router.post("/api/artifacts/{artifact_id}/share", **typed(Artifact))
async def share_artifact(artifact_id: str, body: ShareBody, access: Access = Depends(get_access),
                         services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).share, artifact_id, _viewer(access), body.visibility, body.rotate)


@router.delete("/api/artifacts/{artifact_id}", **typed(ArtifactDeleted))
async def delete_artifact(artifact_id: str, access: Access = Depends(get_access),
                          services: ConversationStorage = Depends(get_services)):
    return {"deleted": await _run(_service(services).delete, artifact_id, _viewer(access))}


@router.get("/api/artifacts/{artifact_id}/app", **typed(ArtifactApp))
async def artifact_app(artifact_id: str, request: Request, access: Access = Depends(get_access),
                       services: ConversationStorage = Depends(get_services)):
    """"Install as an app" (install_app.py): for the owner or an account it is shared with, the install page's address
    on the artifacts origin with a key of install_app.APP_KEY_DAYS days."""
    from engine.assistant.artifacts import install_app            # only when asked: not at the engine's start
    settings = services.settings
    if not install_app.enabled(settings.interface):
        raise HTTPException(status_code=404, detail=msg("Installing an AppliCE as an app is off "
                                                        "(interface.applice_install)"))
    base = artifacts_origin.artifacts_base(request.url.hostname, settings.server)
    if not base:
        raise HTTPException(status_code=409, detail=msg("Installing an AppliCE as an app needs the separate "
                                                        "AppliCE address (server.artifacts_port)"))
    service, viewer = _service(services), _viewer(access)
    record = await _run(service.get_as, artifact_id, viewer)            # the owner or an account it is shared with
    member = None if service.role(record, viewer) == "owner" else viewer.user_id
    key = await asyncio.to_thread(install_app.app_key, service.store, record, member)
    expires = datetime.fromtimestamp(install_app.key_expiry(key) or 0, tz=timezone.utc)
    return {"url": base + serving.page_prefix(record["id"], key) + serving.APP_SEGMENT + "/",
            "expires_at": expires.isoformat(), "offline": "page" if member else "full"}


@router.get("/api/artifacts/{artifact_id}/files", **typed(ArtifactFiles))
async def artifact_files(artifact_id: str, version: int | None = None, access: Access = Depends(get_access),
                         services: ConversationStorage = Depends(get_services)):
    return await _run(_service(services).files, artifact_id, _viewer(access), version)


@router.get("/api/artifacts/{artifact_id}/source", **typed(ArtifactSource))
async def artifact_source(artifact_id: str, path: str | None = None, version: int | None = None,
                          access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """One file's text as stored (the kind's source file by default): what the panel's Code view shows and copies."""
    found = await _run(_service(services).read, artifact_id, _viewer(access), path, version, MAX_SOURCE_CHARS)
    found.pop("artifact", None)
    return found


@router.get("/api/artifacts/{artifact_id}/export", **typed(ArtifactExport))
async def export_artifact(artifact_id: str, format: str = "html", version: int | None = None,
                          access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """The version exported by its kind (document: md / html / pdf; slides: pdf / pptx / md / json; ...); a picture
    or a video carries the "AI-generated" mark (export_mark.py)."""
    found = await _run(_service(services).export, artifact_id, _viewer(access), format, version)
    return await asyncio.to_thread(marked_export, found, services.settings, access.owner)


@router.post("/api/artifacts/{artifact_id}/assets", **typed(ArtifactAsset))
async def add_artifact_asset(artifact_id: str, file: UploadFile = File(...), access: Access = Depends(get_access),
                             services: ConversationStorage = Depends(get_services)):
    service, viewer = _service(services), _viewer(access)
    await _run(service.get_as, artifact_id, viewer, "editor")    # 404 / 403 before reading another user's upload
    data = await read_upload(file, MAX_BINARY_FILE_BYTES)
    name = file.filename or "file"
    mime = (file.content_type or "").split(";")[0].strip()
    if not mime or mime == "application/octet-stream":
        mime = mimetypes.guess_type(name)[0] or ""
    return await _run(service.add_asset, artifact_id, viewer, name, data, mime)


# --------------------------------------------------------------------------- #
# The pages
# --------------------------------------------------------------------------- #

def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=msg("AppliCE not found"))


def _page_file(service: ArtifactService, record: dict, address: serving.PageAddress) -> tuple[bytes, str] | str:
    """(bytes, type) of the addressed file, or the address to redirect to (a folder without its '/')."""
    store = service.store
    if address.asset:
        asset = store.asset(record["id"], address.asset)
        if asset is None:
            raise _not_found()
        return store.read_blob(record["id"], asset["sha256"], asset["size"]), asset["type"]
    version = address.version or int(record["current_version"])
    manifest = store.manifest(record["id"], version)
    found, needs_slash = serving.resolve(record["kind"], manifest, address.path)
    if needs_slash:
        return serving.page_prefix(record["id"], address.key, address.version) + address.path + "/"
    if found is None:
        raise _not_found()
    data, mime = store.read_file(record["id"], version, found)
    if record["kind"] == "document" and found.endswith(".md"):
        return serving.markdown_page(data.decode("utf-8", "replace"), record["title"]).encode("utf-8"), "text/html"
    return data, mime


@router.get("/a/{artifact_id}", include_in_schema=False)
async def page_root(artifact_id: str):
    return RedirectResponse(f"/a/{artifact_id[:64]}/", status_code=307)


@router.get("/a/{artifact_id}/{rest:path}", include_in_schema=False)
async def page(artifact_id: str, rest: str, request: Request, access: Access = Depends(get_access),
               services: ConversationStorage = Depends(get_services)):
    origin = _Origin(request, services)
    if artifact_id == examples.PREFIX:
        return await _example_page(rest, request, services, origin)
    if artifact_id == serving.SHARED_VENDOR_ID:                         # /a/_vendor/<library file>: public code
        library = serving.shared_vendor_file(rest)
        if library is None:
            raise _not_found()
        return _cached_response(request, library[0], library[1], origin.policy(artifact_id, True),
                                serving.VENDOR_PREFIX + rest, False)
    if artifact_id in artifact_run.PREFIXES:                           # the Run panel's runner and Pyodide: public code
        return await artifact_run.serve(artifact_id, rest, request, services, origin.ancestor)
    if artifact_id == "_mod":                                          # an interface mod's panel (RG-9): key or 404
        return await _mod_panel(rest, request, services, origin)
    address = serving.parse_address(rest)
    if address is None:
        raise _not_found()
    service = _service(services)
    if address.key is None and request.query_params.get("view"):      # ?view=<key>: the same as /a/<id>/@<key>/
        address = serving.PageAddress(request.query_params["view"][:200], address.version, address.path, address.asset)
    # On the artifacts origin the key in the address is the only access: no session, no "this computer" (a page there
    # must not reach another artifact by its bare address, e.g. in a same-origin popup)
    viewer = Viewer(key=address.key, local=False) if origin.here else _viewer(access, address.key)
    try:
        record = await asyncio.to_thread(service.viewable, artifact_id, viewer)
        tail = f"_assets/{address.asset}" if address.asset else \
            f"{serving.APP_SEGMENT}/{address.app}" if address.app is not None else address.path
        if not service.store.key_matches(record, address.key):
            # the owner by his session: on to the address with his key (the page's relative files carry it)
            key = service.store.view_key(record)
            return RedirectResponse(origin.base + serving.page_prefix(record["id"], key, address.version) + tail
                                    + (origin.query() if origin.base else ""), status_code=307)
        if request.query_params.get("view") or origin.base:
            # on to the path form, so the relative files carry the key; from the engine's / interface's address on to
            # the artifacts origin (old links keep working)
            return RedirectResponse(origin.base + serving.page_prefix(record["id"], address.key, address.version)
                                    + tail + origin.query(), status_code=307)
        if address.app is not None:                              # the AppliCE installed as an app (RG-11)
            return await _app_file(service, record, address, origin)
        by_link = service.store.is_share_key(record, address.key)
        if by_link and record.get("shared_version"):            # the owner fixed the version the link shows
            if address.version not in (None, int(record["shared_version"])):
                raise _not_found()
            address = serving.PageAddress(address.key, int(record["shared_version"]), address.path, address.asset)
        found = await asyncio.to_thread(_page_file, service, record, address)
    except ArtifactError:
        raise _not_found() from None
    if isinstance(found, str):
        return RedirectResponse(found, status_code=307)
    data, mime = found
    # only the owner's own key leaves the opaque sandbox there: a share link and a member's key (another account) keep it
    sandboxed = not (origin.here and service.store.is_owner_key(record, address.key))
    if by_link and origin.here:                                  # embedding, when the owner turned it on (collab.py)
        origin.ancestor = frame_ancestors(record, origin.ancestor) or origin.ancestor
    if serving.media_type(mime).startswith("text/html"):     # ART-C: window.carlegid first; every call checked server side
        page_html = compat.inject(data.decode("utf-8", "replace"), service.capabilities(record))
        page_html = bridge.inject(page_html, record["kind"])
        data = (page_html if sandboxed else serving.shared_vendor(isolation.inject(page_html))).encode("utf-8")
    return _attachment(request, _cached_response(request, data, mime, origin.policy(record["id"], sandboxed),
                                                 address.path, bool(address.asset)), address.path, mime)


def _attachment(request: Request, response: Response, path: str, mime: str) -> Response:
    """?download=1 on a file that is not a page: saved by the browser (Content-Disposition: attachment) instead of
    shown, so a sandboxed page's download link (an audio summary's) never replaces the page: its opaque origin makes
    the link's own download attribute count as another origin's, which the browser ignores."""
    if request.query_params.get("download") and not serving.media_type(mime).startswith("text/html"):
        name = re.sub(r"[^\w.-]+", "_", path.rsplit("/", 1)[-1], flags=re.ASCII).strip("._") or "download"
        response.headers["Content-Disposition"] = f'attachment; filename="{name[:120]}"'
    return response


async def _app_file(service: ArtifactService, record: dict, address: serving.PageAddress, origin: "_Origin") -> Response:
    """A file of the install page (install_app.py): only on the artifacts origin with interface.applice_install on."""
    from engine.assistant.artifacts import install_app            # only when asked: not at the engine's start
    if not (origin.here and install_app.enabled(origin.services.settings.interface)):
        raise _not_found()
    request = origin.request
    shared = record.get("shared_version") if service.store.is_share_key(record, address.key) else None
    found = await asyncio.to_thread(install_app.app_file, service.store, record, address.key, address.app,
                                    f"{request.url.scheme}://{request.url.netloc}",
                                    request.headers.get("accept-language"), int(shared) if shared else None)
    if found is None:
        raise _not_found()
    return Response(content=found.body, media_type=found.mime, headers=found.headers)


class _Origin:
    """Where a page request arrived (engine/api/artifacts_origin.py): `here` on the artifacts origin; `base` that
    origin to send a browser's navigation at the engine's / interface's address on to (an old link, a bookmark), ""
    when it is off, already here or not a navigation: the interface's own fetch of a file (with the owner's session)
    and clients without Sec-Fetch-Mode are served here as before, in the opaque sandbox."""

    def __init__(self, request: Request, services: ConversationStorage):
        self.request, self.services = request, services
        server = services.settings.server
        self.here = artifacts_origin.on_artifacts_origin(request.scope)
        navigation = request.headers.get("sec-fetch-mode") == "navigate"
        self.base = "" if self.here or not navigation else \
            (artifacts_origin.artifacts_base(request.url.hostname, server) or "")
        self.ancestor = artifacts_origin.interface_ancestor(request.url.hostname, server) if self.here else None

    def query(self) -> str:
        kept = [(name, value) for name, value in self.request.query_params.multi_items()
                if name not in ("view", "token", "access_token")]
        return ("?" + urlencode(kept)) if kept else ""

    def policy(self, artifact_id: str, sandboxed: bool) -> str:
        request = self.request
        return serving.content_security_policy(f"{request.url.scheme}://{request.url.netloc}", artifact_id,
                                               request.url.hostname or "localhost",
                                               preview_network(self.services.settings), sandboxed=sandboxed,
                                               ancestor=self.ancestor)


def _cached_response(request: Request, data: bytes, mime: str, policy: str, path: str, asset: bool) -> Response:
    """The file with its cache headers (serving.cache_control) and ETag, or 304 when the browser already holds it;
    gzipped, under its own ETag, for a browser that accepts it (a text file of 1 KiB or more); one byte range of the
    plain bytes (206, or 416 outside the file) for a player that seeks (serving.byte_range)."""
    tag = serving.etag(data)
    packing = serving.accepts_gzip(data, mime, request.headers.get("accept-encoding"))
    headers = serving.response_headers(policy, path, asset, serving.gzip_tag(tag) if packing else tag)
    headers["Accept-Ranges"] = "bytes"
    if serving.is_text(mime):
        headers["Vary"] = "Accept-Encoding"
    if serving.not_modified(request.headers.get("if-none-match"), headers["ETag"]):
        return Response(status_code=304, headers=headers)
    wanted = request.headers.get("range")
    if wanted and serving.range_allowed(request.headers.get("if-range"), tag):
        span = serving.byte_range(wanted, len(data))
        if span is not None:
            headers["ETag"] = tag                                 # a range is always of the plain bytes
            if span == serving.UNSATISFIABLE:
                headers["Content-Range"] = f"bytes */{len(data)}"
                return Response(status_code=416, headers=headers)
            headers["Content-Range"] = f"bytes {span[0]}-{span[1]}/{len(data)}"
            return Response(content=data[span[0]:span[1] + 1], status_code=206, media_type=serving.media_type(mime),
                            headers=headers)
    if packing:
        headers["Content-Encoding"] = "gzip"
        return Response(content=serving.gzipped(data, tag), media_type=serving.media_type(mime), headers=headers)
    return Response(content=data, media_type=serving.media_type(mime), headers=headers)


async def _mod_panel(rest: str, request: Request, services: ConversationStorage, origin: _Origin) -> Response:
    """/a/_mod/<account>/<name>/@<key>/: an interface mod's panel with the policy of an artifact's page, always
    sandboxed (opaque) and window.carlegid first (interface_mods/panel.py); anything else 404."""
    from engine.assistant.interface_mods import panel           # only when asked: not at the engine's start
    if origin.base:
        return RedirectResponse(origin.base + f"/a/{panel.PREFIX}/{rest}" + origin.query(), status_code=307)
    found = await asyncio.to_thread(panel.page, services.settings, rest)
    if found is None:
        raise _not_found()
    return _cached_response(request, found[0].encode("utf-8"), "text/html", origin.policy(found[1], True), "", False)


async def _example_page(rest: str, request: Request, services: ConversationStorage, origin: _Origin) -> Response:
    """/a/_example/<name>/<path>: a file a shipped example's render produced (anything else 404), with the policy of
    a stored artifact's page and without the runtime bridge: an example declares no capability. Always sandboxed
    (opaque): examples are shown many at once, as miniatures."""
    name, _, path = str(rest or "").partition("/")
    if origin.base:
        return RedirectResponse(origin.base + f"/a/{examples.PREFIX}/{rest}" + origin.query(), status_code=307)
    if not path and not str(rest).endswith("/"):
        if name in examples.BY_NAME:
            return RedirectResponse(examples.frame_url(name), status_code=307)
        raise _not_found()
    found = await asyncio.to_thread(examples.page_file, name, path)
    if found is None:
        raise _not_found()
    data, mime = found
    return _attachment(request, _cached_response(request, data, mime, origin.policy(f"{examples.PREFIX}/{name}", True),
                                                 path, False), path, mime)
