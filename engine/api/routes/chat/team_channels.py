"""
FEAT-18: shared team channels with threads and @CarlEgid mentions (engine/assistant/team_channels.py). Any signed-in
account reads and writes the channels it is a member of; the owner (this computer, or an admin account) creates
them, chooses their members and reads every one.

    GET    /api/team-channels                         the channels this account may read (the owner: every one,
                                                      and the accounts to choose members from)
    POST   /api/team-channels                         owner: {name, members}
    PUT    /api/team-channels/{id}                    owner: {name?, members?, archived?}
    DELETE /api/team-channels/{id}                    owner: the channel and its messages
    GET    /api/team-channels/{id}/messages           ?thread=<first message id>&after=<message id>: the channel's
                                                      first messages (with their reply counts) or one thread, only
                                                      the later ones with after (the page polls it)
    POST   /api/team-channels/{id}/messages           {text, thread?}: a message or a reply; @CarlEgid queues the
                                                      Entity's answer in the thread
    POST   /api/team-channels/{id}/messages/files     multipart: files (1 to 5, at most 25 MB each), text?, thread?:
                                                      a message with its files (membership checked before reading)
    GET    /api/team-channels/{id}/files/{file_id}    a file of the channel, for its members only (?inline=1 shows
                                                      an image in the page; active documents in a sandbox)
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.team_channels import TeamChannel, TeamChannelRemoved, TeamChannels, TeamMessage, TeamMessages
from engine.api.dependencies import get_access, get_services, read_upload, require_owner
from engine.assistant import team_channels
from engine.core.service_views import ConversationStorage
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/team-channels", tags=["team-channels"])


class ChannelBody(BaseModel):
    name: str
    members: list[str] = []


class ChannelChange(BaseModel):
    name: str | None = None
    members: list[str] | None = None
    archived: bool | None = None


class MessageBody(BaseModel):
    text: str
    thread: str | None = None


def _signed_in(access: Access) -> None:
    if not access.owner and not access.user:
        raise HTTPException(status_code=401, detail="sign in to use the team channels")


def _problem(exc: Exception) -> HTTPException:
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=404 if "no such" in str(exc) else 400, detail=str(exc))


@router.get("", **typed(TeamChannels))
async def channels(access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    _signed_in(access)
    found = await asyncio.to_thread(team_channels.visible, services, access.user_id, access.owner)
    accounts = []
    if access.owner:
        accounts = [{"id": user["id"], "name": user.get("display_name") or user["username"]}
                    for user in await asyncio.to_thread(services.users.list_users)]
    return {"channels": found, "accounts": accounts, "owner": access.owner}


@router.post("", dependencies=[Depends(require_owner)], **typed(TeamChannel))
async def create_channel(body: ChannelBody, access: Access = Depends(get_access),
                         services: ConversationStorage = Depends(get_services)):
    try:
        return await asyncio.to_thread(team_channels.create, services, body.name, body.members, access.user_id)
    except team_channels.ChannelProblem as exc:
        raise _problem(exc) from None


@router.put("/{channel_id}", dependencies=[Depends(require_owner)], **typed(TeamChannel))
async def change_channel(channel_id: str, body: ChannelChange, services: ConversationStorage = Depends(get_services)):
    try:
        return await asyncio.to_thread(team_channels.update, services, channel_id, body.name, body.members,
                                       body.archived)
    except team_channels.ChannelProblem as exc:
        raise _problem(exc) from None


@router.delete("/{channel_id}", dependencies=[Depends(require_owner)], **typed(TeamChannelRemoved))
async def remove_channel(channel_id: str, services: ConversationStorage = Depends(get_services)):
    removed = await asyncio.to_thread(team_channels.remove, services, channel_id)
    if not removed:
        raise HTTPException(status_code=404, detail="no such channel")
    return {"removed": True}


@router.get("/{channel_id}/messages", **typed(TeamMessages))
async def read_messages(channel_id: str, thread: str | None = None, after: str | None = None,
                        access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    _signed_in(access)
    try:
        found = await asyncio.to_thread(team_channels.messages, services, channel_id, access.user_id, access.owner,
                                        thread, after)
    except (team_channels.ChannelProblem, PermissionError) as exc:
        raise _problem(exc) from None
    return {"messages": found}


@router.post("/{channel_id}/messages", **typed(TeamMessage))
async def write_message(channel_id: str, body: MessageBody, access: Access = Depends(get_access),
                        services: team_channels.ChannelServices = Depends(get_services)):
    _signed_in(access)
    try:
        return team_channels.post(services, channel_id, access.user_id, access.owner, body.text, body.thread)
    except (team_channels.ChannelProblem, PermissionError) as exc:
        raise _problem(exc) from None


@router.post("/{channel_id}/messages/files", **typed(TeamMessage))
async def write_message_with_files(channel_id: str, files: list[UploadFile] = File(...), text: str = Form(""),
                                   thread: str | None = Form(None), access: Access = Depends(get_access),
                                   services: team_channels.ChannelServices = Depends(get_services)):
    _signed_in(access)
    try:                                                   # a member of an open channel, before any byte is read
        await asyncio.to_thread(team_channels.writable, services, channel_id, access.user_id, access.owner)
        if len(files) > team_channels.MAX_FILES:
            raise team_channels.ChannelProblem(f"at most {team_channels.MAX_FILES} files in a message")
    except (team_channels.ChannelProblem, PermissionError) as exc:
        raise _problem(exc) from None
    uploads = [(upload.filename or "file", await read_upload(upload, team_channels.MAX_FILE_BYTES)) for upload in files]
    try:
        saved = await asyncio.to_thread(team_channels.save_files, services, channel_id, access.user_id, access.owner,
                                        uploads)
    except (team_channels.ChannelProblem, PermissionError) as exc:
        raise _problem(exc) from None
    try:
        return team_channels.post(services, channel_id, access.user_id, access.owner, text, thread or None, saved)
    except (team_channels.ChannelProblem, PermissionError) as exc:
        await asyncio.to_thread(team_channels.discard_files, saved)
        raise _problem(exc) from None


@router.get("/{channel_id}/files/{file_id}")
async def read_file(channel_id: str, file_id: str, inline: bool = False, access: Access = Depends(get_access),
                    services: ConversationStorage = Depends(get_services)):
    from engine.api.routes.files.files import file_response, preview_network

    _signed_in(access)
    try:
        info = await asyncio.to_thread(team_channels.file_of, services, channel_id, file_id, access.user_id,
                                       access.owner)
    except (team_channels.ChannelProblem, PermissionError) as exc:
        raise _problem(exc) from None
    disposition = "inline" if inline and info.get("kind") in ("image", "audio", "video") else "attachment"
    return file_response(info, disposition, preview_network(services))
