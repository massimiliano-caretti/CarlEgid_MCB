"""
Response contracts of the per-chat tools of engine/api/routes/chat/conversations.py the web interface uses: the chat
archive, the share link, follow-up suggestions, branches and answer variants, what a deletion asks about and the
@file / @folder mentions.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class ArchiveQuery(Contract):
    text: str
    terms: list[str]
    date_phrase: Any
    # "from" / "to": the period read from the query (UTC), null without one (extra fields: "from" is a keyword)


class ChatArchive(Contract):
    """GET /api/conversations/archive (engine/memory/chat_archive.py search_archive): a page of chats and the query."""

    items: list[dict[str, Any]]
    total: int
    offset: int
    limit: int
    sort: str                    # relevance | activity | created
    query: ArchiveQuery
    semantic: Any                # off, or how the meaning search went
    full_text: bool


class PinnedOrder(Contract):
    """PUT /api/conversations/order (engine/storage/conversation_store/chat_order.py): the chats placed, in order."""

    placed: list[str]


class AttachedToChat(Contract):
    """What deleting a chat asks about (engine/api/chat_deletion.py attached)."""

    worktree: dict[str, Any] | None
    recordings: list[dict[str, Any]]


class ShareLink(Contract):
    """A chat's read-only link (engine/storage/share_store.py _link)."""

    token: str
    conversation_id: str
    created_at: str
    expires_at: str | None
    expired: bool
    exclude_attachments: bool
    exclude_sources: bool
    views: int
    last_viewed_at: str | None


class ShareState(Contract):
    """GET / POST / DELETE /{id}/share: the token (null without a link) and the link."""

    token: str | None
    link: ShareLink | None = None


class FollowUps(Contract):
    suggestions: list[str]


class BranchChanged(Contract):
    changed: bool


class MessageDeleted(Contract):
    """The rows the bin under a message removed (conversation_store delete_message): one user message, or a whole
    answer turn with its earlier versions."""

    deleted: list[str]


class AnswerVariants(Contract):
    """The versions of the answer to a user message (conversation_store variants_info), 1-based."""

    total: int
    current: int
    indexes: list[int]


class MentionItem(Contract):
    label: str
    detail: str
    insert: str                  # the mention as typed: @file:path


class MentionSuggestions(Contract):
    items: list[MentionItem]


class ResolvedMentions(Contract):
    """The context cards of a message's mentions (engine/integrations/file_mentions.py resolve)."""

    cards: list[dict[str, Any]]
    missing: list[str]
