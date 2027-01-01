"""
Routes of the artifacts' runtime capabilities (docs/ARTIFACTS.md §4): what a page's `window.carlegid` calls,
answered by the interface's bridge (interface/js/components/artifact_bridge.js) through these routes.

Every route starts from the same check (runtime_artifact): the artifact exists and this viewer may open it (its owner,
or a shared one opened with its link: header X-CarlEgid-Share), else 404 without saying it exists; then the
capability the call needs must be declared by the artifact, else 403. Per user, reachable from the network (each
viewer reaches only what he may open; per-viewer storage is his own).

  GET    .../runtime/capabilities                  declared capabilities, the viewer, the owner's decision on ask
  GET    .../runtime/viewer                        viewer
  GET    .../runtime/storage | GET PUT DELETE .../runtime/storage/item          storage (the viewer's own)
  GET    .../runtime/db | GET .../db/{collection} | GET PUT PATCH DELETE .../db/{collection}/{doc_id}
  POST   .../runtime/db/{collection}/query | POST .../runtime/db/batch          db
  POST   .../runtime/ask | PUT .../runtime/permissions/ask                     ask (the owner decides)
  PUT    .../runtime/grants/{capability}           {always}: this viewer always allows it (runtime/grants.py)
  POST   .../runtime/publish                       a new version saved by the page (its owner or an editor)
  GET    .../runtime/connectors | POST .../runtime/connectors/call | PUT .../runtime/permissions/connectors/{name}
                                                   connectors: reads only, each one allowed by the owner
  POST   .../runtime/files | POST .../runtime/files/download                   files
  GET    .../runtime/chat-files | GET .../runtime/chat-files/read?name=          chat_files (read-only)
  GET POST .../runtime/comments | POST .../comments/{thread_id}/replies | .../resolve     comments (one addressed to
                                                   CarlEgid by an editor is answered: comment_answer.py)
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from typing import Any, Iterator

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.artifact_runtime import (
    AddedFile, AskAnswer, ChatFileContent, ChatFiles, CommentThread, ConnectorAnswer, ConnectorDecision, ConnectorGrants, DbBatchResult, DbDeleted, DbDocument, DbFound, DbOverview, DbPage,
    DbQueryPage, DownloadCheck, GrantState, PermissionState, PublishedVersion, RuntimeInfo, RuntimeViewer, StorageDeleted, StorageItem, StorageKeys)
from engine.api.dependencies import get_current_user, get_services, read_upload
from engine.assistant.artifacts.runtime import ASK, CHAT_FILES, COMMENTS, CONNECTORS, DB, FILES, STORAGE, VIEWER
from engine.assistant.artifacts.runtime import connectors as connecting
from engine.assistant.artifacts.runtime import ask as asking
from engine.assistant.artifacts.runtime import chat_files
from engine.assistant.artifacts.runtime import policy as global_policy
from engine.assistant.artifacts.runtime import comments as commenting
from engine.assistant.artifacts import comment_answer
from engine.assistant.artifacts.runtime import grants as granting
from engine.assistant.artifacts.runtime import files as filing
from engine.assistant.artifacts.runtime.publish import publish_from_page
from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, open_artifact, require, require_commenter, \
    require_owner
from engine.assistant.artifacts.runtime.db import ArtifactDatabase
from engine.assistant.artifacts.runtime.form_responses import private
from engine.assistant.artifacts.runtime.storage import ViewerStorage
from engine.assistant.artifacts.store import ArtifactError
from engine.core.i18n import msg
from engine.core.service_views import ChatModels, CommentAnswers, ConversationStorage, ToolTurn
from engine.security.auth.access_policy import Access, is_local_request

router = APIRouter(prefix="/api/artifacts/{artifact_id}/runtime", tags=["artifacts"])

SHARE_HEADER = "x-carlegid-share"


@contextmanager
def answering() -> Iterator[None]:
    """A RuntimeRefused (or the core's ArtifactError: a refused source, a size limit) becomes its HTTP answer."""
    try:
        yield
    except RuntimeRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message) from exc


def runtime_artifact(artifact_id: str, request: Request, user: dict | None = Depends(get_current_user),
                     services: ConversationStorage = Depends(get_services)) -> Opened:
    """The artifact this viewer may open (404 otherwise), with what it declared."""
    access = Access(user=user, local=is_local_request(request))
    with answering():
        return open_artifact(services, artifact_id, user, access.local, access.owner,
                             request.headers.get(SHARE_HEADER))


def declared(capability: str):
    """A dependency: the opened artifact, refused (403) unless it declared `capability`."""
    def check(opened: Opened = Depends(runtime_artifact)) -> Opened:
        with answering():
            require(opened, capability)
        return opened
    return check


# ------------------------------------------------------------------ #
# Request bodies
# ------------------------------------------------------------------ #

class RuntimeStorageBody(BaseModel):
    key: str
    value: Any = None


class RuntimeDocumentBody(BaseModel):
    data: dict[str, Any]
    if_version: int | None = None


class RuntimeQueryBody(BaseModel):
    filters: list[dict[str, Any]] = []
    order_by: str | None = None
    descending: bool = False
    limit: int | None = None
    offset: int = 0


class RuntimeBatchBody(BaseModel):
    operations: list[dict[str, Any]]


class RuntimePublishBody(BaseModel):
    files: dict[str, str | None]
    label: str = ""
    base_version: int | None = None       # the version the page was loaded with (merge.py); None = as before
    force: bool = False                   # "Keep mine" after a conflict
    title: str | None = None              # a new name (a CodiCEBook named at its first Save); None = unchanged


class RuntimeAskBody(BaseModel):
    question: str


class RuntimePermissionBody(BaseModel):
    allowed: bool


class RuntimeGrantBody(BaseModel):
    always: bool


class RuntimeConnectorCallBody(BaseModel):
    connector: str
    operation: str
    args: dict[str, Any] | None = None


class RuntimeConnectorPermissionBody(BaseModel):
    allowed: bool
    shared: bool | None = None            # also for the viewers he shares the artifact with (None: unchanged)


class RuntimeDownloadBody(BaseModel):
    name: str = ""
    type: str = ""
    size: int


class RuntimeCommentBody(BaseModel):
    body: str
    anchor: dict[str, Any] | str | None = None
    to_assistant: bool = False


class RuntimeReplyBody(BaseModel):
    body: str
    to_assistant: bool = False


class RuntimeResolveBody(BaseModel):
    resolved: bool = True


# ------------------------------------------------------------------ #
# Capabilities and viewer
# ------------------------------------------------------------------ #

@router.get("/capabilities", **typed(RuntimeInfo))
async def capabilities(opened: Opened = Depends(runtime_artifact),
                       services: ConversationStorage = Depends(get_services)):
    always = granting.Grants(services.database).always(opened.artifact_id, opened.viewer.key)
    return {"artifact_id": opened.artifact_id, "declared": sorted(opened.declared), "viewer": opened.viewer.public(),
            "role": opened.role,
            "ask_permission": asking.Permissions(services.database).state(opened.artifact_id),
            "policy": global_policy.current(_data_dir(services)),
            "consent": granting.asking(opened, always), "always": sorted(always),
            "kind": str(opened.artifact.get("kind") or "")}


@router.put("/grants/{capability}", **typed(GrantState))
async def set_grant(capability: str, body: RuntimeGrantBody, opened: Opened = Depends(runtime_artifact),
                    services: ConversationStorage = Depends(get_services)):
    """"Always allow" (or revoke) one capability the page asks for, for this viewer (Settings > Artifacts lists it)."""
    with answering():
        require(opened, capability)
        always = granting.Grants(services.database).set(opened.artifact_id, opened.viewer.key, capability, body.always)
    return {"capability": capability, "always": capability in always}


def _data_dir(view: Any) -> Any:
    """The data folder of the owner's global artifact policy (None in a bare test service: the defaults)."""
    settings = getattr(view, "settings", None)
    return getattr(getattr(settings, "paths", None), "data_dir", None)


@router.get("/viewer", **typed(RuntimeViewer))
async def viewer(opened: Opened = Depends(declared(VIEWER))):
    return opened.viewer.public()


# ------------------------------------------------------------------ #
# Storage (the viewer's own values)
# ------------------------------------------------------------------ #

@router.get("/storage", **typed(StorageKeys))
async def storage_keys(opened: Opened = Depends(declared(STORAGE)), services: ConversationStorage = Depends(get_services)):
    return {"keys": ViewerStorage(services.database).keys(opened.artifact_id, opened.viewer.key)}


@router.get("/storage/item", **typed(StorageItem))
async def storage_get(key: str, opened: Opened = Depends(declared(STORAGE)),
                      services: ConversationStorage = Depends(get_services)):
    with answering():
        return ViewerStorage(services.database).get(opened.artifact_id, opened.viewer.key, key)


@router.put("/storage/item", **typed(StorageItem))
async def storage_set(body: RuntimeStorageBody, opened: Opened = Depends(declared(STORAGE)),
                      services: ConversationStorage = Depends(get_services)):
    with answering():
        return ViewerStorage(services.database).set(opened.artifact_id, opened.viewer.key, body.key, body.value)


@router.delete("/storage/item", **typed(StorageDeleted))
async def storage_delete(key: str, opened: Opened = Depends(declared(STORAGE)),
                         services: ConversationStorage = Depends(get_services)):
    with answering():
        return {"key": key, "deleted": ViewerStorage(services.database).delete(opened.artifact_id, opened.viewer.key, key)}


# ------------------------------------------------------------------ #
# The shared database
# ------------------------------------------------------------------ #

def _editors(opened: Opened) -> bool:
    return opened.viewer.is_owner or opened.role == "editor"


def guarded(opened: Opened, *collections: object) -> None:
    """A form's responses (runtime/form_responses.py) are its owner's and editors' only, through any route."""
    if not _editors(opened) and any(private(name) for name in collections):
        raise RuntimeRefused(403, msg("Only the owner of the AppliCE and its editors see its responses"))


@router.get("/db", **typed(DbOverview))
async def db_overview(opened: Opened = Depends(declared(DB)), services: ConversationStorage = Depends(get_services)):
    store = ArtifactDatabase(services.database)
    listed = [row for row in store.collections(opened.artifact_id) if _editors(opened) or not private(row["name"])]
    return {"collections": listed, **store.usage(opened.artifact_id)}


@router.post("/db/batch", **typed(DbBatchResult))
async def db_batch(body: RuntimeBatchBody, opened: Opened = Depends(declared(DB)),
                   services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, *(op.get("collection") for op in body.operations if isinstance(op, dict)))
        return {"results": ArtifactDatabase(services.database).batch(opened.artifact_id, body.operations,
                                                                    opened.viewer.author)}


@router.get("/db/{collection}", **typed(DbPage))
async def db_list(collection: str, after: str | None = None, limit: int | None = None,
                  opened: Opened = Depends(declared(DB)), services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, collection)
        return ArtifactDatabase(services.database).list(opened.artifact_id, collection, after, limit)


@router.post("/db/{collection}/query", **typed(DbQueryPage))
async def db_query(collection: str, body: RuntimeQueryBody, opened: Opened = Depends(declared(DB)),
                   services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, collection)
        return ArtifactDatabase(services.database).query(opened.artifact_id, collection, body.filters, body.order_by,
                                                         body.descending, body.limit, body.offset)


@router.get("/db/{collection}/{doc_id}", **typed(DbFound))
async def db_get(collection: str, doc_id: str, opened: Opened = Depends(declared(DB)),
                 services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, collection)
        document = ArtifactDatabase(services.database).get(opened.artifact_id, collection, doc_id)
    return {"found": document is not None, "document": document}


@router.put("/db/{collection}/{doc_id}", **typed(DbDocument))
async def db_set(collection: str, doc_id: str, body: RuntimeDocumentBody, opened: Opened = Depends(declared(DB)),
                 services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, collection)
        return ArtifactDatabase(services.database).set(opened.artifact_id, collection, doc_id, body.data,
                                                       opened.viewer.author, body.if_version)


@router.patch("/db/{collection}/{doc_id}", **typed(DbDocument))
async def db_update(collection: str, doc_id: str, body: RuntimeDocumentBody, opened: Opened = Depends(declared(DB)),
                    services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, collection)
        return ArtifactDatabase(services.database).update(opened.artifact_id, collection, doc_id, body.data,
                                                          opened.viewer.author, body.if_version)


@router.delete("/db/{collection}/{doc_id}", **typed(DbDeleted))
async def db_delete(collection: str, doc_id: str, if_version: int | None = None,
                    opened: Opened = Depends(declared(DB)), services: ConversationStorage = Depends(get_services)):
    with answering():
        guarded(opened, collection)
        deleted = ArtifactDatabase(services.database).delete(opened.artifact_id, collection, doc_id,
                                                             opened.viewer.author, if_version)
    return {"collection": collection, "id": doc_id, "deleted": deleted}


# ------------------------------------------------------------------ #
# A new version of the artifact, saved by its page (its owner only)
# ------------------------------------------------------------------ #

@router.post("/publish", **typed(PublishedVersion))
async def publish(body: RuntimePublishBody, opened: Opened = Depends(runtime_artifact),
                  services: ConversationStorage = Depends(get_services)):
    with answering():
        return publish_from_page(services, opened, body.files, body.label, body.base_version, body.force,
                                 body.title)


# ------------------------------------------------------------------ #
# Ask (off until the owner allows it)
# ------------------------------------------------------------------ #

@router.post("/ask", **typed(AskAnswer))
async def ask(body: RuntimeAskBody, opened: Opened = Depends(runtime_artifact), services: ChatModels = Depends(get_services)):
    with answering():
        global_policy.refuse_if_never(_data_dir(services), ASK)
        return await asking.ask(services, opened, body.question)


@router.put("/permissions/ask", **typed(PermissionState))
async def decide_ask(body: RuntimePermissionBody, opened: Opened = Depends(declared(ASK)),
                     services: ConversationStorage = Depends(get_services)):
    """The owner's decision for this artifact (only the artifact's owner)."""
    with answering():
        require_owner(opened)
    state = asking.Permissions(services.database).decide(opened.artifact_id, body.allowed, opened.viewer.author)
    return {"capability": ASK, "state": state}


# ------------------------------------------------------------------ #
# Connectors (reads only; each one off until the owner allows it)
# ------------------------------------------------------------------ #

@router.get("/connectors", **typed(ConnectorGrants))
async def connector_grants(opened: Opened = Depends(declared(CONNECTORS)), services: ToolTurn = Depends(get_services)):
    return {"artifact_id": opened.artifact_id,
            "connectors": connecting.grants(services.database, services.tools, opened)}


@router.post("/connectors/call", **typed(ConnectorAnswer))
async def connector_call(body: RuntimeConnectorCallBody, opened: Opened = Depends(runtime_artifact),
                         services: ToolTurn = Depends(get_services)):
    with answering():
        global_policy.refuse_if_never(_data_dir(services), CONNECTORS)
        return await connecting.call(services.database, services.tools, opened, body.connector, body.operation,
                                     body.args)


@router.put("/permissions/connectors/{name}", **typed(ConnectorDecision))
async def decide_connector(name: str, body: RuntimeConnectorPermissionBody, opened: Opened = Depends(runtime_artifact),
                           services: ConversationStorage = Depends(get_services)):
    """The owner's decision on one declared connector for this artifact (only the artifact's owner)."""
    with answering():
        return connecting.decide(services.database, opened, name, body.allowed, body.shared)


# ------------------------------------------------------------------ #
# Files
# ------------------------------------------------------------------ #

@router.post("/files", **typed(AddedFile))
async def add_file(file: UploadFile = File(...), opened: Opened = Depends(declared(FILES)),
                   services: ConversationStorage = Depends(get_services)):
    with answering():
        data = await read_upload(file, max(filing.MAX_TEXT_BYTES, filing.MAX_BINARY_BYTES))
        return filing.add_file(services, opened, file.filename, file.content_type, data)


@router.post("/files/download", **typed(DownloadCheck))
async def check_download(body: RuntimeDownloadBody, opened: Opened = Depends(declared(FILES))):
    with answering():
        return filing.check_download(opened, body.name, body.type, body.size)


@router.get("/chat-files", **typed(ChatFiles))
async def chat_files_list(opened: Opened = Depends(declared(CHAT_FILES)),
                          services: ConversationStorage = Depends(get_services)):
    with answering():
        return {"files": chat_files.files(services.database, opened, _declaration(opened, CHAT_FILES))}


@router.get("/chat-files/read", **typed(ChatFileContent))
async def chat_files_read(name: str, opened: Opened = Depends(declared(CHAT_FILES)),
                          services: ConversationStorage = Depends(get_services)):
    with answering():
        return await asyncio.to_thread(chat_files.read, services.database, opened,
                                       _declaration(opened, CHAT_FILES), name)


def _declaration(opened: Opened, capability: str) -> Any:
    """The settings the artifact declared for a capability (True when only its name)."""
    raw = opened.artifact.get("capabilities")
    return raw.get(capability) if isinstance(raw, dict) else None


# ------------------------------------------------------------------ #
# Comments
# ------------------------------------------------------------------ #

@router.get("/comments", **typed(list[CommentThread]))
async def comment_threads(include_resolved: bool = True, opened: Opened = Depends(declared(COMMENTS)),
                          services: ConversationStorage = Depends(get_services)):
    threads = commenting.ArtifactComments(services.database).threads(opened.artifact_id, include_resolved)
    return comment_answer.decorated(services.database, opened.artifact_id, threads)


def _addressed(services: CommentAnswers, opened: Opened, thread: dict) -> dict:
    """A comment for CarlEgid: the owner's notification, and CarlEgid's answer when its author may edit
    (comment_answer.py); the thread as shown, "answering" while the answer is on its way."""
    last = thread["comments"][-1]
    if comment_answer.addressed(last["body"], last["to_assistant"]):
        commenting.notify_assistant(services, opened, last["body"])
        comment_answer.start(services, opened, thread)
    return comment_answer.decorated(services.database, opened.artifact_id, [thread])[0]


@router.post("/comments", **typed(CommentThread))
async def create_comment(body: RuntimeCommentBody, opened: Opened = Depends(declared(COMMENTS)),
                         services: CommentAnswers = Depends(get_services)):
    with answering():
        require_commenter(opened)
        thread = commenting.ArtifactComments(services.database).create(
            opened.artifact_id, commenting.Author.of(opened.viewer), body.body, body.anchor, body.to_assistant)
    return _addressed(services, opened, thread)


@router.post("/comments/{thread_id}/replies", **typed(CommentThread))
async def reply_comment(thread_id: str, body: RuntimeReplyBody, opened: Opened = Depends(declared(COMMENTS)),
                        services: CommentAnswers = Depends(get_services)):
    with answering():
        require_commenter(opened)
        thread = commenting.ArtifactComments(services.database).reply(
            opened.artifact_id, thread_id, commenting.Author.of(opened.viewer), body.body, body.to_assistant)
    return _addressed(services, opened, thread)


@router.post("/comments/{thread_id}/resolve", **typed(CommentThread))
async def resolve_comment(thread_id: str, body: RuntimeResolveBody, opened: Opened = Depends(declared(COMMENTS)),
                          services: ConversationStorage = Depends(get_services)):
    store = commenting.ArtifactComments(services.database)
    with answering():
        require_commenter(opened)
        if not commenting.may_resolve(store.thread(opened.artifact_id, thread_id), opened.viewer):
            raise RuntimeRefused(403, msg("Only the author of the comment or the owner of the AppliCE can resolve it"))
        resolved = store.resolve(opened.artifact_id, thread_id, body.resolved, opened.viewer.author)
    return comment_answer.decorated(services.database, opened.artifact_id, [resolved])[0]
