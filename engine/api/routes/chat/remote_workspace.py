"""
The remote SSH workspace of a chat (owner only: it reaches the owner's hosts; engine/coding/remote/binding.py).

  GET    /api/remote/hosts                            {hosts}: the allow-list (bindable) and the ~/.ssh/config aliases;
                                                      an allowed host carries its remote sandbox as last probed
                                                      (isolation: {kind, runtime, image, found, checked_at, error})
  POST   /api/remote/isolation                        {host}: probes an allowed host's sandbox programs again
                                                      (bubblewrap, firejail, Podman / Docker with the image)
                                                      -> {isolation}
  GET    /api/conversations/{id}/remote               {url, host, root, bound_at, isolation}: "" = the chat works on
                                                      this computer
  POST   /api/conversations/{id}/remote               {url, accept_host_key?}: binds the chat to ssh://user@host/path.
                                                      An unknown host answers host_key {fingerprint, line} and binds
                                                      nothing until the same call carries accept_host_key = that
                                                      fingerprint; a changed host key is refused (409)
  DELETE /api/conversations/{id}/remote               the chat works on this computer again (its remote background
                                                      processes stop)
  POST   /api/conversations/{id}/remote/move          {url, accept_host_key?}: the handoff to another host / folder
                                                      (history kept, a note added to the chat)
Never while a turn of the chat is running (409).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.conversations import RemoteHosts, RemoteIsolation, RemoteWorkspaceState
from engine.api.dependencies import current_user_id, get_chat_runner, get_services, owned_conversation, require_owner
from engine.coding.remote import binding, hosts
from engine.coding.remote.address import RemoteAddress
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, SettingsView

router = APIRouter(tags=["chat-remote-workspace"], dependencies=[Depends(require_owner)])

STATUS_OF = {"refused": 403, "host_key_mismatch": 409, "failed": 502}


class RemoteBody(BaseModel):
    url: str                              # ssh://user@host/path, [user@]host:/path or a remote_workspace.folders name
    accept_host_key: str = ""             # the fingerprint the owner compared and accepts (unknown hosts only)


class IsolationBody(BaseModel):
    host: str                             # an entry of remote_workspace.hosts


def _row_address(row: dict) -> RemoteAddress:
    return RemoteAddress(row["host"], "/", row.get("user") or "", int(row.get("port") or 0))


def _idle(runner: ChatRunner, conversation_id: str) -> None:
    if runner.is_busy(conversation_id):
        raise HTTPException(status_code=409, detail=msg("Wait for the answer in progress to finish"))


async def _bound(action, services: ConversationStorage, conversation: dict, body: RemoteBody) -> dict:
    try:
        return await action(services, conversation, body.url, body.accept_host_key.strip())
    except binding.BindingError as exc:
        if exc.kind == "host_key_unknown":
            key = {"fingerprint": exc.fingerprint, "line": exc.key_line, "message": str(exc)}
            return {**binding.state(conversation, services.settings.agent), "host_key": key}
        raise HTTPException(status_code=STATUS_OF.get(exc.kind, 400), detail=exc.args[0]) from exc


@router.get("/api/remote/hosts", **typed(RemoteHosts))
async def list_hosts(services: SettingsView = Depends(get_services)):
    rows = hosts.listed(services.settings)
    for row in rows:
        if row.get("allowed"):
            row["isolation"] = binding.isolation_state(_row_address(row), services.settings.agent)
    return {"hosts": rows}


@router.post("/api/remote/isolation", **typed(RemoteIsolation))
async def check_isolation(body: IsolationBody, services: SettingsView = Depends(get_services)):
    rows = hosts.listed(services.settings)
    row = next((row for row in rows if row.get("allowed") and row["name"] == body.host), None)
    if row is None:
        raise HTTPException(status_code=403, detail=msg(
            "The host {host} is not in remote_workspace.hosts: the owner adds it there first", host=body.host))
    return {"isolation": await binding.probe(services, _row_address(row))}


@router.get("/api/conversations/{conversation_id}/remote", **typed(RemoteWorkspaceState))
async def remote_state(conversation_id: str, user_id: str | None = Depends(current_user_id),
                       services: ConversationStorage = Depends(get_services)):
    return binding.state(owned_conversation(services, conversation_id, user_id), services.settings.agent)


@router.post("/api/conversations/{conversation_id}/remote", **typed(RemoteWorkspaceState))
async def bind_remote(conversation_id: str, body: RemoteBody, user_id: str | None = Depends(current_user_id),
                      services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    conversation = owned_conversation(services, conversation_id, user_id)
    _idle(runner, conversation_id)
    return await _bound(binding.bind, services, conversation, body)


@router.delete("/api/conversations/{conversation_id}/remote", **typed(RemoteWorkspaceState))
async def unbind_remote(conversation_id: str, user_id: str | None = Depends(current_user_id),
                        services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    conversation = owned_conversation(services, conversation_id, user_id)
    _idle(runner, conversation_id)
    return await binding.unbind(services, conversation)


@router.post("/api/conversations/{conversation_id}/remote/move", **typed(RemoteWorkspaceState))
async def move_remote(conversation_id: str, body: RemoteBody, user_id: str | None = Depends(current_user_id),
                      services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    conversation = owned_conversation(services, conversation_id, user_id)
    _idle(runner, conversation_id)
    return await _bound(binding.move, services, conversation, body)
