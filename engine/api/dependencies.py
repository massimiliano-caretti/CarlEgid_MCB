"""
Dependencies shared by the API routes: engine services, turn manager,
current user (optional) and ownership check of the chats.
"""

from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException, Request, UploadFile

from engine.agents.chat.runner import ChatRunner
from engine.security.auth.access_policy import Access, is_local_request
from engine.core.i18n import msg
from engine.core.ids import is_valid_id
from engine.app.container import EngineServices
from engine.core.service_views import ConversationStorage

if TYPE_CHECKING:
    from engine.integrations.forge.watcher import ForgeWatcher


def get_services(request: Request) -> EngineServices:
    return request.app.state.services


def get_chat_runner(request: Request) -> ChatRunner:
    return request.app.state.chat_runner


def get_forge_watcher(request: Request) -> "ForgeWatcher":
    """The forge watcher kept on the services (made on first use, as forge_watcher() does): its routes take it, not
    the whole container it reviews with."""
    from engine.integrations.forge.watcher import forge_watcher

    return forge_watcher(request.app.state.services)


TOKEN_IN_URL_METHODS = {"GET", "HEAD"}       # links the browser opens itself (files, images, streams)


def session_token(request: Request) -> str | None:
    """
    Session token from "Authorization: Bearer ..." or, for links to files/images, from ?token=. A token in the
    address is accepted only for a request that reads (GET / HEAD) or opens a WebSocket: a leaked link can never
    change anything (security review gap #7).
    """
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    method = request.scope.get("method") or ("GET" if request.scope.get("type") == "websocket" else "")
    if method.upper() not in TOKEN_IN_URL_METHODS:
        return None
    return request.query_params.get("token") or None


def get_current_user(request: Request, services: ConversationStorage = Depends(get_services)) -> dict | None:
    """The signed-in user, or None (guest). Signing in is always optional."""
    return services.users.user_for_token(session_token(request))


def current_user_id(user: dict | None = Depends(get_current_user)) -> str | None:
    return user["id"] if user else None


def require_user(user: dict | None = Depends(get_current_user)) -> dict:
    if not user:
        raise HTTPException(status_code=401, detail=msg("Sign-in required"))
    return user


def get_access(request: Request, user: dict | None = Depends(get_current_user)) -> Access:
    """Who is asking: user (or guest) and whether the request comes from this computer."""
    return Access(user=user, local=is_local_request(request))


def require_owner(access: Access = Depends(get_access)) -> Access:
    """Features reserved for the owner: settings, backups, models, users, folders of the computer."""
    if not access.owner:
        raise HTTPException(status_code=403, detail=msg("This feature is reserved for the owner of CarlEgid"))
    return access


STEP_UP_HEADER = "X-CarlEgid-Step-Up"         # the interface asks for the password again and repeats the request


def recent_sign_in(request: Request, access: Access = Depends(get_access)) -> None:
    """
    SR26-06, settings.auth.step_up: sensitive administration (accounts and roles, an administrator's password reset,
    API keys, connector and secret credentials, the full backup) asks an account signed in from the network for a
    sign-in, or its password again (POST /api/auth/verify), within the last 10 minutes. Refused BEFORE the change: a
    stale session gets 403 with STEP_UP_HEADER, an ended or revoked one 401. The owner at this computer (local proof
    where it is required) is never asked: he has no password to give, or could sign out and be the owner anyway.
    Only routes of the settings use it, never the chat.
    """
    services = request.app.state.services
    if access.local or not getattr(getattr(services.settings, "auth", None), "step_up", False):
        return
    if access.user is None:
        raise HTTPException(status_code=401, detail=msg("Sign-in required"))
    if not services.users.recently_verified(session_token(request)):
        raise HTTPException(status_code=403, headers={STEP_UP_HEADER: "required"},
                            detail=msg("This change needs a recent sign-in: enter your password again"))


def readable_conversation(services: ConversationStorage, conversation_id: str, user_id: str | None) -> dict:
    """The conversation if the user may READ it: their own, or one of a project shared with them."""
    conversation = services.conversations.get_conversation(conversation_id) if is_valid_id(conversation_id) else None
    if conversation and not services.conversations.belongs_to(conversation, user_id):
        project = services.projects.get(conversation.get("project_id")) if conversation.get("project_id") else None
        if not services.projects.can_use(project, user_id):
            conversation = None
    if not conversation:
        raise HTTPException(status_code=404, detail=msg("Conversation not found"))
    return conversation


UPLOAD_CHUNK_BYTES = 1024 * 1024


async def read_upload(upload: UploadFile, limit: int) -> bytes:
    """The bytes of an uploaded file, refused (413) as soon as they exceed `limit`: never read whole first."""
    if upload.size is not None and upload.size > limit:
        raise HTTPException(status_code=413, detail=msg("File too large"))
    chunks, total = [], 0
    while chunk := await upload.read(UPLOAD_CHUNK_BYTES):
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=msg("File too large"))
        chunks.append(chunk)
    return b"".join(chunks)


def owned_conversation(services: ConversationStorage, conversation_id: str, user_id: str | None) -> dict:
    """The conversation if it belongs to the user, otherwise 404 (we do not reveal that it exists)."""
    conversation = services.conversations.get_conversation(conversation_id) if is_valid_id(conversation_id) else None
    if not services.conversations.belongs_to(conversation, user_id):
        raise HTTPException(status_code=404, detail=msg("Conversation not found"))
    return conversation
