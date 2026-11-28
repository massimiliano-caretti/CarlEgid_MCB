"""Response contracts of the chats: /api/conversations/... (engine/storage/conversation_store/ rows)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class Interlocutor(Contract):
    """Who a chat talks with (storage.chat_spaces): "carlegid" (CarlEgid.SYSTEM) or "person:<id>" ("<First>.<Last>")."""

    id: str
    label: str


class Conversation(Contract):
    """A chat (conversation_store._conversation_to_dict)."""

    id: str
    title: str
    model: str | None
    archived: bool
    pinned: bool
    user_id: str | None
    project_id: str | None
    temporary: bool
    created_at: str
    updated_at: str
    # with storage.chat_spaces only: the interlocutor and the user's own label, drawn before each message
    interlocutor: Interlocutor | None = None
    user_label: str | None = None


class ConversationListItem(Conversation):
    working: bool                      # a turn is running on the engine
    interrupted: bool                  # cut by a crash or a stop: can be resumed
    owner_name: str | None = None      # chats of another member of a shared project
    read_only: bool | None = None


class Message(Contract):
    """A stored message (conversation_store._message_to_dict)."""

    id: str
    seq: int
    conversation_id: str
    role: str
    content: str | None
    tool_calls: list[Any]
    attachments: list[Any]
    created_at: str


class ConversationDetail(Conversation):
    messages: list[Message]
    working_memory: Any
    read_only: bool | None = None


class ForkedConversation(Conversation):
    copied: int                        # messages copied from the source chat


class DeletedConversation(Contract):
    deleted: bool


class CompactResult(Contract):
    compacted: bool
    fallback: bool
    model: str | None
    folded: int
    message: str


class WarmState(Contract):
    enabled: bool                      # false: the memory clock is off (nothing else is sent)
    busy: bool | None = None


class Checkpoint(Contract):
    id: int
    label: str | None
    created_at: str | None
    files: list[str]


class RestoredFiles(Contract):
    restored: list[Any]


class ContextBreakdown(Contract):
    available: bool                    # false: no request recorded yet, only the stored history estimated
    messages: int
    total: Number | None = None
    num_ctx: int | None = None


class ChatFolders(Contract):
    main: str
    folders: list[Any]
    max: int


class ChatCommands(Contract):
    commands: list[Any]                   # {name, kind: skill | command, source, description, argument_hint, path}
    warnings: list[Any]


class WorktreeState(Contract):
    active: bool
    main: str | None = None
    path: str | None = None
    branch: str | None = None


class RemoteWorkspaceState(Contract):
    """The chat's remote SSH workspace (engine/coding/remote/binding.py); url "" = the chat works on this computer."""

    url: str
    host: str
    root: str
    bound_at: str
    host_key: dict | None = None       # an unknown host: {fingerprint, line} for the owner to confirm (not bound yet)


class RemoteHosts(Contract):
    hosts: list[Any]                   # {name, host, user, port, allowed, in_ssh_config}


class CodeExcerpt(Contract):
    """Lines of a project file around a code reference of an answer (engine/coding/workspace/code_excerpt.py)."""

    path: str                          # relative to `root`, with '/'
    root: str
    start: int                         # first line shown (1-based; 0 = empty file)
    end: int                           # last line shown
    line: int                          # first referenced line (0 = none: the start of the file)
    line_end: int
    language: str
    text: str
    total_lines: int
    truncated: bool                    # the excerpt was cut at its byte cap
