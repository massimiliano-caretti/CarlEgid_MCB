"""
The original records of one memory (P33), what a node of the map leads down to: the conversation it was learned in
and the user's message it came from, its versions with who changed it (P32, history.py), its corrections, the other
memories of the same conversation and the memories it links with [[name]], and the map's nodes it belongs to.

The memories keep only the CONVERSATION they came from (memories.source_conversation_id), not the message: the
message shown is the user's last visible message of that conversation written before the memory (the extractor
reads the turn after it is answered), and is labelled so in the interface.

The corrections of a memory: its versions written by the correction learner, a proposal the user saved or the comment
of a thumbs-down (history.py actors); the learned-rule mark of its text (correction_learner: date and origin); the
spellings of a name it corrects and those corrected in it (name_corrections). The one corrections registry of the
corrected lines (engine/assistant/corrections/registry.py) keeps kinds and counts of the whole install, never which
memory: it has nothing to link here.

Per user: another user's memory, or another user's conversation, is never read (None / "exists": false).
"""

from __future__ import annotations

import re
from typing import Any

from engine.memory.correction_learner.common import LEARNED_MARK
from engine.memory.long_term_memory.history import ACTOR_CORRECTION, ACTOR_PROPOSAL, ACTOR_RATING
from engine.memory.name_corrections import corrections_in

MESSAGE_EXCERPT_CHARS = 400
SAME_CONVERSATION_LIMIT = 10
LINKS_LIMIT = 10
CORRECTION_ACTORS = (ACTOR_CORRECTION, ACTOR_PROPOSAL, ACTOR_RATING)
LINK = re.compile(r"\[\[([\w][\w.-]{0,79})\]\]")
LEARNED = re.compile(rf"{re.escape(LEARNED_MARK)} (\d{{4}}-\d\d-\d\d)(?:; origin: (\w+))?")
_SUMMARY = "id, name, type, description"


def _summaries(rows) -> list[dict[str, Any]]:
    return [{key: row[key] for key in ("id", "name", "type", "description")} for row in rows]


def _conversation(database, conversation_id: str | None, user_id: str | None, written_at: str) -> tuple[dict | None,
                                                                                                         dict | None]:
    """(the conversation, the message) the memory came from; another user's conversation reads as gone."""
    if not conversation_id:
        return None, None
    rows = database.query("SELECT id, title, created_at, archived, temporary FROM conversations "
                          "WHERE id = ? AND user_id IS ?", (conversation_id, user_id))
    if not rows:
        return {"id": conversation_id, "title": None, "created_at": None, "exists": False}, None
    row = rows[0]
    conversation = {"id": row["id"], "title": row["title"], "created_at": row["created_at"], "exists": True,
                    "archived": bool(row["archived"])}
    found = database.query("""SELECT id, role, content, created_at FROM messages
                              WHERE conversation_id = ? AND role = 'user' AND hidden = 0 AND created_at <= ?
                              ORDER BY seq DESC LIMIT 1""", (conversation_id, written_at or "9999"))
    if not found:
        return conversation, None
    message = found[0]
    text = str(message["content"] or "")
    return conversation, {"id": message["id"], "role": message["role"], "created_at": message["created_at"],
                          "excerpt": text[:MESSAGE_EXCERPT_CHARS], "cut": len(text) > MESSAGE_EXCERPT_CHARS}


def _corrections(memory: dict, versions: list[dict], names: dict[str, str]) -> list[dict[str, Any]]:
    found = [{"kind": version["actor"], "at": version["created_at"], "version": version["version"],
              "detail": version["detail"]} for version in versions if version["actor"] in CORRECTION_ACTORS]
    learned = LEARNED.search(str(memory.get("content") or ""))
    if learned:
        found.append({"kind": "learned", "at": learned.group(1), "version": None, "detail": learned.group(2) or None})
    for wrong, right in corrections_in([memory]).items():
        found.append({"kind": "name", "at": None, "version": None, "detail": f"{right} ≠ {wrong}"})
    text = f"{memory.get('description') or ''} {memory.get('content') or ''}"
    for wrong, right in names.items():
        if re.search(rf"(?<!\w){re.escape(wrong)}(?!\w)", text) and not corrections_in([memory]):
            found.append({"kind": "name_corrected", "at": None, "version": None, "detail": f"{wrong} → {right}"})
    return found


def memory_records(long_term, memory_id: str, user_id: str | None, index=None) -> dict[str, Any] | None:
    """Everything one memory of the user leads down to; None for another user's memory or an unknown one."""
    memory = long_term.get(memory_id)
    if memory is None or memory["user_id"] != user_id:
        return None
    database = long_term.database
    conversation, message = _conversation(database, memory.get("source_conversation_id"), user_id,
                                          memory.get("created_at") or "")
    versions = long_term.history.versions(memory_id, user_id)
    same = []
    if memory.get("source_conversation_id"):
        same = _summaries(database.query(
            f"SELECT {_SUMMARY} FROM memories WHERE source_conversation_id = ? AND user_id IS ? AND id != ? "
            "ORDER BY created_at LIMIT ?", (memory["source_conversation_id"], user_id, memory_id,
                                             SAME_CONVERSATION_LIMIT)))
    linked = []
    for name in list(dict.fromkeys(LINK.findall(str(memory.get("content") or ""))))[:LINKS_LIMIT]:
        target = long_term.get_by_name(name, user_id)
        if target is not None and target["id"] != memory_id:
            linked.append({key: target[key] for key in ("id", "name", "type", "description")})
    nodes = []
    if index is not None:
        nodes = [{key: index.nodes[node_id][key] for key in ("id", "kind", "label", "role", "word")}
                 for node_id in index.of_memory.get(memory_id, []) if node_id in index.nodes]
    return {
        "memory": {key: memory.get(key) for key in ("id", "name", "type", "description", "content", "why", "scope",
                                                     "confirmed", "created_at", "updated_at", "use_count",
                                                     "source_conversation_id")},
        "conversation": conversation, "message": message,
        "versions": [{key: version[key] for key in ("version", "action", "actor", "detail", "created_at")}
                     for version in versions],
        "corrections": _corrections(memory, versions, index.names if index is not None else {}),
        "same_conversation": same, "links": linked, "nodes": nodes,
    }


__all__ = ["memory_records"]
