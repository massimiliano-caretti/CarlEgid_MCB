"""Response contracts of the shared team channels (engine/api/routes/chat/team_channels.py, FEAT-18)."""

from __future__ import annotations

from engine.api.contracts import Contract


class TeamChannel(Contract):
    id: str
    name: str
    created_by: str | None
    created_at: str
    archived: bool
    members: list[str]                     # account ids (the owner reads every channel)
    messages: int
    last_at: str | None


class TeamChannelAccount(Contract):
    id: str
    name: str


class TeamChannels(Contract):
    channels: list[TeamChannel]
    accounts: list[TeamChannelAccount]     # the owner's choice of members (empty for everyone else)
    owner: bool


class TeamFile(Contract):
    id: str
    name: str
    mime: str | None
    kind: str | None                       # image | video | audio | text | file
    size: int
    url: str                               # GET it with the session (members only)


class TeamMessage(Contract):
    id: str
    channel_id: str
    parent_id: str | None                  # the thread's first message (None: a message of the channel)
    user_id: str | None
    assistant: bool                        # CarlEgid's answer to a mention
    author: str
    text: str
    model: str | None
    created_at: str
    replies: int = 0
    answering: bool = False                # a mention of @CarlEgid: its answer is coming in the thread
    files: list[TeamFile] = []             # the files attached to it


class TeamMessages(Contract):
    messages: list[TeamMessage]


class TeamChannelRemoved(Contract):
    removed: bool
