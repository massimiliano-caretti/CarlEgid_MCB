"""ConversationStore: chats, messages, folders and their queries."""

from __future__ import annotations

import json
from typing import Any

from engine.core.ids import new_id, utc_now_iso
from engine.storage import space_routing, temporary_chat
from engine.storage.database import Database

from engine.storage.conversation_store.views import MessageViewsMixin, freeze_message
from engine.storage.conversation_store.rows import (
    CLEARED_BY_EMPTY,
    DEFAULT_TITLE,
    UPDATABLE,
    _cache_for,
    _conversation_to_dict,
    _copy_message,
    _message_to_dict,
    like_literal,
    logger,
)
from engine.storage.conversation_store import rows as _rows_module, variants   # rows' patched names: read at call time


class ConversationStore(MessageViewsMixin):
    """CRUD operations on conversations and messages (read-only message views: views.py)."""

    def __init__(self, database: Database):
        self._db = database
        self._cache = _cache_for(database)

    def invalidate_messages(self, conversation_id: str | None = None) -> None:
        """Drops the cached messages of a conversation (None = all): needed only after writes made outside the store."""
        self._cache.invalidate(conversation_id)

    # ------------------------------------------------------------------ #
    # Conversations
    # ------------------------------------------------------------------ #

    def create_conversation(
        self,
        model: str | None = None,
        title: str = DEFAULT_TITLE,
        user_id: str | None = None,
        conversation_id: str | None = None,
        project_id: str | None = None,
        temporary: bool = False,
    ) -> dict[str, Any]:
        """Creates a chat; user_id None = chat of the guest (no account)."""
        conversation_id, now = conversation_id or new_id(), utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute(
                """INSERT INTO conversations (id, title, model, user_id, project_id, temporary, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (conversation_id, title, model, user_id, project_id, int(temporary), now, now),
            )
            space_routing.register_here(self._db, conn, conversation_id)    # outside the default chat space
        temporary_chat.mark(conversation_id, temporary)    # its files and folders go to TEMPORARY_CHAT/<id>
        return self.get_conversation(conversation_id)

    @staticmethod
    def belongs_to(conversation: dict[str, Any] | None, user_id: str | None) -> bool:
        """True if the chat belongs to the user (or to the guest when user_id is None)."""
        return bool(conversation) and conversation.get("user_id") == user_id

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM conversations WHERE id = ?", (conversation_id,))
        conversation = _conversation_to_dict(rows[0]) if rows else None
        temporary_chat.mark(conversation_id, bool(conversation and conversation["temporary"]))   # known after a restart
        return conversation

    def list_conversations(
        self, user_id: str | None = None, archived: bool | None = None, search: str | None = None,
        project_id: str | None = None, all_project_users: bool = False, with_spaces: bool = False,
    ) -> list[Any]:
        """
        Chats of the user (or of the guest) with at least one message, most recent first, pinned ones on top.
        Without project_id: only the chats outside projects; with project_id: only those of the project.
        Temporary chats never appear. Every chat space (storage.chat_spaces) is read; with_spaces: (space, chat) pairs
        ("" without the router).
        """
        from engine.storage.conversation_store import chat_order      # at the first listing: nothing at start
        # all_project_users: in a shared project every member sees the chats of the others (read-only)
        clauses = ["c.temporary = 0", "c.project_id IS ?",
                   "EXISTS (SELECT 1 FROM messages m0 WHERE m0.conversation_id = c.id)"]
        params: list[Any] = [project_id]
        if self._has_artifact_chats():                   # an artifact's own chat is reached from its artifact
            clauses.append("NOT EXISTS (SELECT 1 FROM artifact_chats ac WHERE ac.conversation_id = c.id)")
        if not (all_project_users and project_id):
            clauses.append("c.user_id IS ?")
            params.append(user_id)
        if archived is not None:
            clauses.append("c.archived = ?")
            params.append(int(archived))
        if search:
            # The search text is literal: "%" and "_" typed by the user are not wildcards
            clauses.append("(c.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id "
                           "AND m.hidden = 0 AND m.content LIKE ? ESCAPE '\\'))")   # never a discarded version
            pattern = f"%{like_literal(search)}%"
            params += [pattern, pattern]
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT c.* FROM conversations c {where} ORDER BY {chat_order.ORDER_SQL}"
        found = space_routing.each(self._db, lambda _space: self._db.query(sql, tuple(params)))
        if len(found) == 1:                              # one space (the router off): the rows as SQLite sorted them
            return [(found[0][0], _conversation_to_dict(r)) for r in found[0][1]] if with_spaces else \
                [_conversation_to_dict(r) for r in found[0][1]]
        merged = [(space, _conversation_to_dict(r)) for space, rows in found for r in rows]
        merged.sort(key=lambda item: item[1]["updated_at"] or "", reverse=True)
        merged.sort(key=lambda item: chat_order.rank(item[1]))     # stable: pinned on top (placed ones in order), newest first
        return merged if with_spaces else [conversation for _, conversation in merged]

    def _has_artifact_chats(self) -> bool:
        """True once the main store has the artifacts' chats (migration step 18); kept after the first look."""
        if getattr(self, "_artifact_chats", None) is None:
            self._artifact_chats = bool(self._db.query(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'artifact_chats'"))
        return self._artifact_chats

    def update_conversation(self, conversation_id: str, **fields: Any) -> dict[str, Any] | None:
        """Updates the UPDATABLE fields (None leaves one as it is; "" clears CLEARED_BY_EMPTY ones: closes the folder)."""
        allowed = {k: v for k, v in fields.items() if k in UPDATABLE and v is not None}
        if fields.get("temporary") is not None:          # set at creation only: its folders are where they are
            temporary_chat.refuse_switch(self.get_conversation(conversation_id), fields["temporary"])
        if allowed:
            allowed = {k: int(v) if isinstance(v, bool) else (None if k in CLEARED_BY_EMPTY and v == "" else v)
                       for k, v in allowed.items()}
            if "extra_folders" in allowed:                # a list of paths, stored as JSON ([] = none)
                allowed["extra_folders"] = json.dumps([str(p) for p in allowed["extra_folders"]]) if allowed["extra_folders"] else None
            if "participants" in allowed:                 # person ids of a group chat, JSON ([] = ordinary chat)
                allowed["participants"] = json.dumps([str(p) for p in allowed["participants"]]) if allowed["participants"] else None
            if "speech_override" in allowed:              # a dict, stored as JSON ({} = no override)
                allowed["speech_override"] = json.dumps(allowed["speech_override"]) if allowed["speech_override"] else None
            if "remote_workspace" in allowed:             # {url, bound_at}, stored as JSON ("" / {} = none)
                allowed["remote_workspace"] = json.dumps(allowed["remote_workspace"]) if allowed["remote_workspace"] else None
            assignments = ", ".join(f"{k} = ?" for k in allowed)
            with self._db.transaction() as conn:
                conn.execute(
                    f"UPDATE conversations SET {assignments}, updated_at = ? WHERE id = ?",
                    (*allowed.values(), utc_now_iso(), conversation_id),
                )
        return self.get_conversation(conversation_id)

    def touch_conversation(self, conversation_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (utc_now_iso(), conversation_id))

    def delete_conversation(self, conversation_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
            space_routing.unregister(self._db, conn, conversation_id)
        self._cache.invalidate(conversation_id)

    # ------------------------------------------------------------------ #
    # Messages
    # ------------------------------------------------------------------ #

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str = "",
        *,
        thinking: str | None = None,
        tool_calls: list[dict] | None = None,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        tool_ok: bool | None = None,
        attachments: list[dict] | None = None,
        model: str | None = None,
        message_id: str | None = None,
    ) -> dict[str, Any]:
        message_id = message_id or new_id()
        now = utc_now_iso()
        # The check runs inside the write transaction (the database lock is held): two racing saves of the same id
        # cannot both see "missing" and both insert
        with self._db.transaction() as conn:
            existing = conn.execute("SELECT conversation_id, role FROM messages WHERE id = ?", (message_id,)).fetchall()
            if existing:
                # The same message saved twice (e.g. the partial answer saved on Stop and the step save racing):
                # keep one row with the latest content instead of failing the turn
                if existing[0]["conversation_id"] != conversation_id or existing[0]["role"] != role:
                    raise ValueError(f"message id {message_id} already belongs to another chat or role")
                logger.warning("Message %s saved twice: keeping the latest content", message_id)
                conn.execute(
                    """UPDATE messages SET content = ?, thinking = ?, tool_calls = ?, model = COALESCE(?, model),
                           attachments = COALESCE(?, attachments) WHERE id = ?""",
                    (content or "", thinking or None,
                     json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None, model,
                     json.dumps(attachments, ensure_ascii=False) if attachments else None, message_id))
            else:
                conn.execute(
                    """INSERT INTO messages (id, conversation_id, role, content, thinking, tool_calls,
                                             tool_call_id, tool_name, tool_ok, attachments, model, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        message_id, conversation_id, role, content or "", thinking or None,
                        json.dumps(tool_calls, ensure_ascii=False) if tool_calls else None,
                        tool_call_id, tool_name, None if tool_ok is None else int(tool_ok),
                        json.dumps(attachments, ensure_ascii=False) if attachments else None,
                        model, now,
                    ),
                )
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
            # read in the same transaction: a failing read after the commit would skip the cache update below and
            # leave the cached chat without the saved message (the T14 fault-injection fuzz)
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchall()
        message = _message_to_dict(row[0]) if row else None
        if existing:
            self._cache.invalidate(conversation_id)
            return message
        self._cache_appended(conversation_id, message)
        return message

    def _cache_appended(self, conversation_id: str, message: dict[str, Any] | None) -> None:
        """A new message goes at the end of the cached list (it has the highest seq); anything unexpected drops the entry."""
        cache = self._cache
        with cache.lock:
            cache.writes += 1
            entry = cache.entries.get(conversation_id)
            if entry is None:
                return
            if message and message["conversation_id"] == conversation_id and (not entry or entry[-1]["seq"] < message["seq"]):
                entry.append(freeze_message(message))
            else:
                cache.entries.pop(conversation_id, None)

    def _chat_of(self, conn, message_id: str) -> str | None:
        """The chat of a message, read inside the write's transaction: the cache is then dropped after the commit
        without another read that could fail in between (a stale cached chat, the T14 fault-injection fuzz)."""
        rows = conn.execute("SELECT conversation_id FROM messages WHERE id = ?", (message_id,)).fetchall()
        return rows[0]["conversation_id"] if rows else None

    def set_feedback(self, message_id: str, rating: str | None, comment: str | None) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE messages SET feedback = ?, feedback_comment = ? WHERE id = ?", (rating, comment, message_id))
            chat = self._chat_of(conn, message_id)
        self._cache.invalidate(chat)

    def set_message_stats(self, message_id: str, stats: dict | None) -> None:
        """Statistics shown with the message (thinking time and tokens, answer footer): see agents/activity.py."""
        with self._db.transaction() as conn:
            cursor = conn.execute("UPDATE messages SET stats = ? WHERE id = ?",
                                  (json.dumps(stats, ensure_ascii=False) if stats else None, message_id))
            chat = self._chat_of(conn, message_id) if cursor.rowcount else None
        if cursor.rowcount:
            self._cache.invalidate(chat)

    def append_attachment(self, message_id: str, attachment: dict) -> None:
        """Adds an attachment to an existing message (e.g. a preview opened automatically)."""
        message = self.get_message(message_id)
        if not message:
            return
        attachments = message["attachments"] + [attachment]
        with self._db.transaction() as conn:
            conn.execute("UPDATE messages SET attachments = ? WHERE id = ?", (json.dumps(attachments, ensure_ascii=False), message_id))
        self._cache.invalidate(message["conversation_id"])

    def append_text(self, message_id: str, text: str) -> None:
        """Adds text at the end of a saved message (a line the system writes after the answer, e.g. the artifact it
        made from it: engine/assistant/artifacts/answer_fallback.py)."""
        with self._db.transaction() as conn:
            cursor = conn.execute("UPDATE messages SET content = COALESCE(content, '') || ? WHERE id = ?",
                                  (text, message_id))
            chat = self._chat_of(conn, message_id) if cursor.rowcount else None
        if chat:
            self._cache.invalidate(chat)

    def set_attachments(self, message_id: str, attachments: list[dict]) -> None:
        """Replaces the attachments of an existing message (e.g. the plan card of plan mode)."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE messages SET attachments = ? WHERE id = ?",
                         (json.dumps(attachments, ensure_ascii=False) if attachments else None, message_id))
            chat = self._chat_of(conn, message_id)
        self._cache.invalidate(chat)

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM messages WHERE id = ?", (message_id,))
        return _message_to_dict(rows[0]) if rows else None

    def list_messages(self, conversation_id: str) -> list[dict[str, Any]]:
        """Visible messages of the chat, in order (served from the cache when nothing changed; always fresh copies)."""
        cache, generation = self._cache, getattr(self._db, "generation", 0)
        with cache.lock:
            cache.check_generation(generation)
            entry = cache.entries.get(conversation_id)
            if entry is not None:
                cache.entries.move_to_end(conversation_id)
                return [_copy_message(m) for m in entry]
            writes_before = cache.writes
        # Earlier versions of the answers (hidden) are not part of the visible conversation
        rows = self._db.query("SELECT * FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY seq", (conversation_id,))
        messages = [_message_to_dict(r) for r in rows]
        with cache.lock:
            cache.check_generation(generation)
            # Cached only if no write happened meanwhile (the rows read could already be stale)
            if cache.writes == writes_before and getattr(self._db, "generation", 0) == generation:
                cache.entries[conversation_id] = [freeze_message(m) for m in messages]   # shared by the views
                while len(cache.entries) > _rows_module.MESSAGE_CACHE_CONVERSATIONS:
                    cache.entries.popitem(last=False)
        return messages

    def last_user_text(self, conversation_id: str) -> str:
        """The text of the chat's last visible user message ("" without one): one row read, never the whole chat
        (list_messages copies every message: 4-22 ms on a 550-message chat, measured 2026-10-28)."""
        rows = self._db.query("SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' AND hidden = 0 "
                              "ORDER BY seq DESC LIMIT 1", (conversation_id,))
        return str(rows[0]["content"] or "") if rows else ""

    def last_messages(self, conversation_id: str, count: int = 2) -> list[dict[str, Any]]:
        """{id, role} of the chat's last `count` visible messages, oldest first: a few rows, never the whole chat."""
        rows = self._db.query("SELECT id, role FROM messages WHERE conversation_id = ? AND hidden = 0 ORDER BY seq DESC "
                              "LIMIT ?", (conversation_id, count))
        return [{"id": row["id"], "role": row["role"]} for row in reversed(rows)]

    def last_assistant_text(self, conversation_id: str) -> str:
        """The text of the chat's last visible answer ("" without one): one row read."""
        rows = self._db.query("SELECT content FROM messages WHERE conversation_id = ? AND role = 'assistant' AND "
                              "hidden = 0 AND content != '' ORDER BY seq DESC LIMIT 1", (conversation_id,))
        return str(rows[0]["content"] or "") if rows else ""

    def folder_requests(self, code_folder: str, user_id: str | None, since: str,
                        count: int = 200) -> list[dict[str, str]]:
        """{text, created_at, conversation_id, title} of the person's visible messages since `since` (ISO) in every
        non-temporary chat on this code folder, oldest first (engine/coding/turn/project_requests.py)."""
        rows = self._db.query(
            "SELECT m.content, m.created_at, m.conversation_id, c.title FROM messages m JOIN conversations c "
            "ON c.id = m.conversation_id WHERE c.code_folder = ? AND c.temporary = 0 AND (? IS NULL OR c.user_id = ?) "
            "AND m.role = 'user' AND m.hidden = 0 AND m.created_at >= ? ORDER BY m.created_at DESC LIMIT ?",
            (code_folder, user_id, user_id, since, count))
        return [{"text": str(row["content"] or ""), "created_at": str(row["created_at"] or ""),
                 "conversation_id": str(row["conversation_id"]), "title": str(row["title"] or "")}
                for row in reversed(rows)]

    def last_answers(self, conversation_id: str, count: int = 12) -> list[tuple[str, str]]:
        """(text, created_at) of the chat's last `count` visible answers, oldest first: a few rows, never the whole chat."""
        rows = self._db.query("SELECT content, created_at FROM messages WHERE conversation_id = ? AND role = 'assistant' AND "
                              "hidden = 0 AND content != '' ORDER BY seq DESC LIMIT ?", (conversation_id, count))
        return [(str(row["content"] or ""), str(row["created_at"] or "")) for row in reversed(rows)]

    def last_turns(self, conversation_id: str, count: int = 12) -> list[tuple[str, str]]:
        """(role, text) of the chat's last `count` visible messages of the person and answers, oldest first; a step
        that called a tool is no answer (personality.latest_turn): a few rows, never the whole chat."""
        rows = self._db.query("SELECT role, content FROM messages WHERE conversation_id = ? AND hidden = 0 AND (role = 'user' "
                              "OR (role = 'assistant' AND content != '' AND (tool_calls IS NULL OR tool_calls IN ('', '[]')))) "
                              "ORDER BY seq DESC LIMIT ?", (conversation_id, count))
        return [(str(row["role"]), str(row["content"] or "")) for row in reversed(rows)]

    def count_messages(self, conversation_id: str, role: str | None = None) -> int:
        sql = "SELECT COUNT(*) FROM messages WHERE conversation_id = ?"
        params: tuple = (conversation_id,)
        if role:
            sql += " AND role = ?"
            params += (role,)
        return self._db.query(sql, params)[0][0]

    # ------------------------------------------------------------------ #
    # Answer versions (regenerate without losing the earlier ones)
    # ------------------------------------------------------------------ #

    def archive_answer_variant(self, conversation_id: str, user_message: dict) -> int | None:
        """
        Hides the current answer to the given user message, keeping it as a version.
        Returns the seq of the first hidden message (to invalidate the summary), None if there was no answer.
        """
        following = self._db.query(
            "SELECT id, seq FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq > ? ORDER BY seq",
            (conversation_id, user_message["seq"]))
        if not following:
            return None
        index = self._next_variant_index(user_message["id"])
        with self._db.transaction() as conn:
            conn.executemany("UPDATE messages SET hidden = 1, variant_group = ?, variant_index = ? WHERE id = ?",
                             [(user_message["id"], index, row["id"]) for row in following])
            _forget_exchanges(conn, conversation_id, user_message["seq"])
        self._cache.invalidate(conversation_id)
        return following[0]["seq"]

    def hide_earlier_replies(self, conversation_id: str, user_message: dict, message_ids: list[str]) -> None:
        """One message, one reply (engine/agents/loop/single_reply.py): a turn's earlier replies kept as a version."""
        index = self._next_variant_index(user_message["id"])
        with self._db.transaction() as conn:
            conn.executemany("UPDATE messages SET hidden = 1, variant_group = ?, variant_index = ? WHERE id = ? AND "
                             "conversation_id = ?", [(user_message["id"], index, item, conversation_id)
                                                     for item in message_ids])
        self._cache.invalidate(conversation_id)

    def _next_variant_index(self, group: str) -> int:
        row = self._db.query("SELECT MAX(variant_index) FROM messages WHERE variant_group = ?", (group,))[0][0]
        return (row or 0) + 1

    def hidden_messages(self, chat: str) -> list[dict[str, Any]]:
        """The kept earlier versions (an export asks for them), each with its variant_group and variant_index."""
        return [{**_message_to_dict(r), "variant_index": r["variant_index"]} for r in variants.hidden_rows(self._db, chat)]

    def variants_info(self, conversation_id: str, user_message_id: str) -> dict[str, Any]:
        """How many versions of the answer to a message exist and which one is shown (1-based)."""
        return variants.info(self._db, conversation_id, user_message_id)

    def select_variant(self, conversation_id: str, user_message: dict, position: int) -> bool:
        """Shows the version at `position` (1-based) and keeps the current one as a version."""
        info = self.variants_info(conversation_id, user_message["id"])
        if not 1 <= position <= info["total"] or position == info["current"]:
            return False
        indexes = info["indexes"]
        current_rows = self._db.query(
            "SELECT id, variant_index, variant_group FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq > ?",
            (conversation_id, user_message["seq"]))
        # The current index counts only if it belongs to THIS group (a row may carry the index of another group)
        current_index = (next((r["variant_index"] for r in current_rows
                               if r["variant_index"] and r["variant_group"] == user_message["id"]), None)
                         or self._next_variant_index(user_message["id"]))
        all_indexes = sorted(set(indexes) | {current_index})
        target_index = all_indexes[position - 1]
        with self._db.transaction() as conn:
            conn.executemany("UPDATE messages SET hidden = 1, variant_group = ?, variant_index = ? WHERE id = ?",
                             [(user_message["id"], current_index, r["id"]) for r in current_rows])
            conn.execute("UPDATE messages SET hidden = 0 WHERE conversation_id = ? AND variant_group = ? AND variant_index = ?",
                         (conversation_id, user_message["id"], target_index))
            _forget_exchanges(conn, conversation_id, user_message["seq"])
        self._cache.invalidate(conversation_id)
        return True

    # ------------------------------------------------------------------ #
    # Branches (editing a message without losing what followed it)
    # ------------------------------------------------------------------ #

    def branch_anchor(self, conversation_id: str, message: dict) -> tuple[str, int]:
        """
        Point where the conversation branches for the given user message:
        (name of the branch group, seq of the last shared message). The group depends on the PREVIOUS
        message (the one shared by all the branches), not on the edited message, which changes in every branch.
        """
        previous = self._db.query(
            "SELECT id, seq FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq < ? ORDER BY seq DESC LIMIT 1",
            (conversation_id, message["seq"]))
        if previous:
            return f"edit:{previous[0]['id']}", previous[0]["seq"]
        return f"edit:start:{conversation_id}", -1

    def archive_branch(self, conversation_id: str, message_id: str) -> int | None:
        """
        Editing a message: the message and everything after it become a kept (hidden) branch.
        Returns the seq of the first hidden message (None if the message does not exist).
        """
        message = self.get_message(message_id)
        if not message or message["conversation_id"] != conversation_id:
            return None
        group, _ = self.branch_anchor(conversation_id, message)
        tail = self._db.query("SELECT id FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq >= ? ORDER BY seq",
                              (conversation_id, message["seq"]))
        index = self._next_variant_index(group)
        with self._db.transaction() as conn:
            conn.executemany("UPDATE messages SET hidden = 1, variant_group = ?, variant_index = ? WHERE id = ?",
                             [(group, index, row["id"]) for row in tail])
            _forget_exchanges(conn, conversation_id, message["seq"])     # its answers' exchanges: re-indexed
        self._cache.invalidate(conversation_id)
        return message["seq"]

    def branch_info(self, conversation_id: str, messages: list[dict]) -> dict[str, dict[str, Any]]:
        """For every visible user message that has alternative branches: {id: {total, current}}."""
        groups = {r[0] for r in self._db.query(
            "SELECT DISTINCT variant_group FROM messages WHERE conversation_id = ? AND variant_group LIKE 'edit:%'", (conversation_id,))}
        if not groups:
            return {}
        info: dict[str, dict[str, Any]] = {}
        previous_id = None
        for message in messages:
            if message["role"] == "user":
                group = f"edit:{previous_id}" if previous_id else f"edit:start:{conversation_id}"
                if group in groups:
                    details = self.variants_info(conversation_id, group)
                    info[message["id"]] = {"total": details["total"], "current": details["current"]}
            previous_id = message["id"]
        return info

    def select_branch(self, conversation_id: str, message: dict, position: int) -> bool:
        """Shows the branch at `position` (1-based) in place of the current one, which is kept."""
        group, after_seq = self.branch_anchor(conversation_id, message)
        return self.select_variant(conversation_id, {"id": group, "seq": after_seq}, position)

    def delete_messages_from(self, conversation_id: str, message_id: str) -> int | None:
        """
        Deletes the given message and all the following ones (used by 'regenerate' and 'edit').
        Returns the seq of the first deleted message (None if not found).
        """
        rows = self._db.query("SELECT seq FROM messages WHERE id = ? AND conversation_id = ?", (message_id, conversation_id))
        if not rows:
            return None
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM messages WHERE conversation_id = ? AND seq >= ?", (conversation_id, rows[0]["seq"]))
        self._cache.invalidate(conversation_id)
        return rows[0]["seq"]

    def delete_message(self, conversation_id: str, message_id: str) -> dict[str, Any] | None:
        """
        Deletes one message of the chat (the bin under a message), never what follows it:
          - a user message: only that row;
          - an answer (assistant or tool row): its whole visible turn, between the previous and the next user
            message, so a tool call never stays without its result, plus the hidden earlier versions of that answer
            (variant_group = the user message it answers), which the version switcher could otherwise bring back.
        Returns {"deleted": [ids], "from_seq": seq of the first deleted row}, None when the message is not visible here.
        """
        rows = self._db.query("SELECT id, seq, role FROM messages WHERE id = ? AND conversation_id = ? AND hidden = 0",
                              (message_id, conversation_id))
        if not rows:
            return None
        target = rows[0]
        doomed = [target] if target["role"] == "user" else self._answer_turn_rows(conversation_id, target["seq"])
        ids, first_seq = [row["id"] for row in doomed], min(row["seq"] for row in doomed)
        with self._db.transaction() as conn:
            conn.executemany("DELETE FROM messages WHERE id = ?", [(row_id,) for row_id in ids])
            _forget_exchanges(conn, conversation_id, first_seq)
        self._cache.invalidate(conversation_id)
        return {"deleted": ids, "from_seq": first_seq}

    def _answer_turn_rows(self, conversation_id: str, seq: int) -> list[Any]:
        """(id, seq) rows of the visible answer turn around `seq` (non-user rows between two user messages), then the hidden
        earlier versions of the answer to the user message that opens the turn."""
        before = self._db.query("SELECT id, seq FROM messages WHERE conversation_id = ? AND hidden = 0 AND role = 'user' "
                                "AND seq < ? ORDER BY seq DESC LIMIT 1", (conversation_id, seq))
        after = self._db.query("SELECT seq FROM messages WHERE conversation_id = ? AND hidden = 0 AND role = 'user' "
                               "AND seq > ? ORDER BY seq LIMIT 1", (conversation_id, seq))
        low = before[0]["seq"] if before else -1
        high = after[0]["seq"] if after else None
        turn = self._db.query("SELECT id, seq FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq > ? "
                              "AND (? IS NULL OR seq < ?) ORDER BY seq", (conversation_id, low, high, high))
        versions = self._db.query("SELECT id, seq FROM messages WHERE conversation_id = ? AND hidden = 1 AND variant_group = ? "
                                  "ORDER BY seq", (conversation_id, before[0]["id"])) if before else []
        return [*turn, *versions]

    # ------------------------------------------------------------------ #
    # Fork: a new chat that continues from a message of another one
    # ------------------------------------------------------------------ #

    # Settings of the chat a fork keeps (folder, model, profile, switches, document collection)
    FORK_FIELDS = ("model", "profile", "project_id", "code_folder", "persona", "plan_mode", "hints_mode",
                   "documents_only", "knowledge_collection", "temporary", "permission_mode")

    @staticmethod
    def fork_point(messages: list[dict[str, Any]], message_id: str) -> int | None:
        """
        Index (in the visible messages) of the last message a fork from `message_id` copies: the end of that
        message's turn (up to the next user message), so a tool call is never separated from its result.
        None when the message is not among the visible ones.
        """
        index = next((i for i, message in enumerate(messages) if message["id"] == message_id), None)
        if index is None:
            return None
        end = index
        while end + 1 < len(messages) and messages[end + 1]["role"] != "user":
            end += 1
        return end

    def fork_conversation(self, source: dict[str, Any], messages: list[dict[str, Any]], title: str, *,
                          conversation_id: str | None = None, on_insert=None) -> dict[str, Any]:
        """
        A new chat of the same owner with the same settings and a COPY of `messages` (new ids, same order, contents,
        tool calls, attachments and statistics). The source chat is only read: nothing of it changes.
        conversation_id: the id to give the fork (chosen beforehand when its attachments are copied first);
        on_insert(conn): more rows written in the same transaction (the fork's copies of the attachments).
        """
        conversation_id, now = conversation_id or new_id(), utc_now_iso()
        temporary_chat.mark(conversation_id, bool(source.get("temporary")))   # a temporary chat's fork: its folder too
        fields = {name: source.get(name) for name in self.FORK_FIELDS}
        fields = {name: (int(value) if isinstance(value, bool) else value) for name, value in fields.items()}
        columns = ["id", "title", "user_id", "created_at", "updated_at", *fields]
        values = [conversation_id, title, source.get("user_id"), now, now, *fields.values()]
        with self._db.transaction() as conn:
            conn.execute(f"INSERT INTO conversations ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                         tuple(values))
            space_routing.register_here(self._db, conn, conversation_id)
            for message in messages:
                conn.execute(
                    """INSERT INTO messages (id, conversation_id, role, content, thinking, tool_calls, tool_call_id,
                                             tool_name, tool_ok, attachments, model, stats, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (new_id(), conversation_id, message["role"], message.get("content") or "",
                     message.get("thinking") or None,
                     json.dumps(message["tool_calls"], ensure_ascii=False) if message.get("tool_calls") else None,
                     message.get("tool_call_id"), message.get("tool_name"),
                     None if message.get("tool_ok") is None else int(message["tool_ok"]),
                     json.dumps(message["attachments"], ensure_ascii=False) if message.get("attachments") else None,
                     message.get("model"),
                     json.dumps(message["stats"], ensure_ascii=False) if message.get("stats") else None,
                     message.get("created_at") or now))
            if on_insert is not None:
                on_insert(conn)
        self._cache.invalidate(conversation_id)
        return self.get_conversation(conversation_id)


def _forget_exchanges(conn, conversation_id: str, from_seq: int) -> None:
    """The recall index's exchanges from `from_seq` on: their answers were just hidden, the next indexing writes them
    again with the visible ones (review 2026-10-29: a rejected answer came back as "how we solved it")."""
    from engine.storage.person_split import has_table
    if has_table(conn, "conversation_exchanges"):
        conn.execute("DELETE FROM conversation_exchanges WHERE conversation_id = ? AND user_seq >= ?",
                     (conversation_id, from_seq))
