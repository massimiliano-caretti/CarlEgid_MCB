"""
Shared project assistant: a memory that belongs to a PROJECT and is shared by its members.

When the owner turns on "shared assistant" for a project, the project gets a memory of
facts, decisions and conventions that every member sees:
  - in the project dialog (owner and editors change it, viewers read it);
  - in every chat of the project, as a short index in the STABLE part of the system prompt
    (it changes only when the project memory changes, so the prompt prefix cache holds);
  - the model saves to it with the tool `remember_for_project` (only owner and editors).

The personal long-term memory (engine/memory/long_term_memory/) stays private: nothing
here reads or writes it, and the project memory never enters chats outside the project.
"""

from __future__ import annotations

import re
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.core.service_views import ConversationStorage


PROJECT_MEMORY_KINDS = ("fact", "decision", "convention")
MEMBER_ROLES = ("editor", "viewer")
INDEX_MAX_ENTRIES = 40                 # entries shown in the chats (the newest ones, in order of creation)
INDEX_CONTENT_CHARS = 200              # part of the content shown next to the description in the index
MAX_ENTRIES = 300                      # per project
MAX_CONTENT_CHARS = 4000
MAX_DESCRIPTION_CHARS = 200


def project_memory_slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:60] or "note"


class ProjectMemoryStore:
    """Rows of project_memories plus the sharing switch and the member roles that govern them."""

    def __init__(self, database: Database):
        self._db = database

    # ------------------------------------------------------------------ #
    # Switch and permissions
    # ------------------------------------------------------------------ #

    def is_enabled(self, project: dict[str, Any] | None) -> bool:
        if not project:
            return False
        rows = self._db.query("SELECT shared_assistant FROM projects WHERE id = ?", (project["id"],))
        return bool(rows and rows[0]["shared_assistant"])

    def set_enabled(self, project_id: str, enabled: bool) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE projects SET shared_assistant = ?, updated_at = ? WHERE id = ?",
                         (int(bool(enabled)), utc_now_iso(), project_id))

    def member_role(self, project: dict[str, Any] | None, user_id: str | None) -> str | None:
        """'owner', 'editor', 'viewer' or None (not part of the project)."""
        if not project:
            return None
        if project["user_id"] == user_id:
            return "owner"
        if not user_id:
            return None
        rows = self._db.query("SELECT role FROM project_members WHERE project_id = ? AND user_id = ?", (project["id"], user_id))
        if not rows:
            return None
        return rows[0]["role"] if rows[0]["role"] in MEMBER_ROLES else "viewer"

    def can_read(self, project: dict[str, Any] | None, user_id: str | None) -> bool:
        return self.member_role(project, user_id) is not None

    def can_edit(self, project: dict[str, Any] | None, user_id: str | None) -> bool:
        return self.member_role(project, user_id) in ("owner", "editor")

    def set_member_role(self, project_id: str, user_id: str, role: str) -> None:
        if role not in MEMBER_ROLES:
            raise ValueError(msg("Invalid role: {role}", role=role))
        with self._db.transaction() as conn:
            conn.execute("UPDATE project_members SET role = ? WHERE project_id = ? AND user_id = ?", (role, project_id, user_id))

    def member_roles(self, project_id: str) -> dict[str, str]:
        rows = self._db.query("SELECT user_id, role FROM project_members WHERE project_id = ?", (project_id,))
        return {r["user_id"]: (r["role"] if r["role"] in MEMBER_ROLES else "viewer") for r in rows}

    # ------------------------------------------------------------------ #
    # Entries
    # ------------------------------------------------------------------ #

    def list(self, project_id: str) -> list[dict[str, Any]]:
        rows = self._db.query(
            """SELECT m.*, u.display_name AS author_name FROM project_memories m LEFT JOIN users u ON u.id = m.author_id
               WHERE m.project_id = ? ORDER BY m.created_at, m.rowid""", (project_id,))
        return [dict(r) for r in rows]

    def get(self, project_id: str, entry_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM project_memories WHERE project_id = ? AND id = ?", (project_id, entry_id))
        return dict(rows[0]) if rows else None

    def save(self, project_id: str, content: str, description: str = "", kind: str = "fact", name: str | None = None,
             author_id: str | None = None) -> dict[str, Any]:
        """Creates the entry, or updates the one with the same name (ValueError with a msg() text when invalid)."""
        content = (content or "").strip()[:MAX_CONTENT_CHARS]
        if not content:
            raise ValueError(msg("The project memory entry is empty"))
        description = " ".join((description or "").split())[:MAX_DESCRIPTION_CHARS] or content.splitlines()[0][:MAX_DESCRIPTION_CHARS]
        kind = kind if kind in PROJECT_MEMORY_KINDS else "fact"
        slug = project_memory_slug(str(name or "") or description)
        now = utc_now_iso()
        with self._db.transaction() as conn:
            # Looked up inside the write: two saves of the same name never create two entries
            existing = conn.execute("SELECT id FROM project_memories WHERE project_id = ? AND name = ?",
                                    (project_id, slug)).fetchall()
            if existing:
                entry_id = existing[0][0]
                conn.execute("""UPDATE project_memories SET kind = ?, description = ?, content = ?, author_id = ?, updated_at = ?
                                WHERE id = ?""", (kind, description, content, author_id, now, entry_id))
            else:
                count = conn.execute("SELECT COUNT(*) FROM project_memories WHERE project_id = ?", (project_id,)).fetchone()[0]
                if count >= MAX_ENTRIES:
                    raise ValueError(msg("The project memory is full ({count} entries): delete some first", count=MAX_ENTRIES))
                entry_id = new_id()
                conn.execute("""INSERT INTO project_memories (id, project_id, name, kind, description, content, author_id,
                                created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (entry_id, project_id, slug, kind, description, content, author_id, now, now))
        return self.get(project_id, entry_id)

    def update(self, project_id: str, entry_id: str, **fields: Any) -> dict[str, Any] | None:
        entry = self.get(project_id, entry_id)
        if not entry:
            return None
        content = (fields.get("content") if fields.get("content") is not None else entry["content"]).strip()[:MAX_CONTENT_CHARS]
        if not content:
            raise ValueError(msg("The project memory entry is empty"))
        description = fields.get("description")
        description = " ".join(description.split())[:MAX_DESCRIPTION_CHARS] if description is not None else entry["description"]
        kind = fields.get("kind") if fields.get("kind") in PROJECT_MEMORY_KINDS else entry["kind"]
        with self._db.transaction() as conn:
            conn.execute("""UPDATE project_memories SET kind = ?, description = ?, content = ?, author_id = ?, updated_at = ?
                            WHERE id = ?""", (kind, description or content.splitlines()[0][:MAX_DESCRIPTION_CHARS], content,
                                              fields.get("author_id", entry["author_id"]), utc_now_iso(), entry_id))
        return self.get(project_id, entry_id)

    def delete(self, project_id: str, entry_id: str) -> bool:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM project_memories WHERE project_id = ? AND id = ?", (project_id, entry_id)).rowcount > 0

    def index_text(self, project_id: str) -> str:
        """
        Short index for the chats of the project. Stable: the newest entries in order of creation; it
        changes only when an entry is written, so the prompt prefix stays byte-identical between turns.
        """
        rows = self._db.query(
            """SELECT name, kind, description, content FROM (
                   SELECT rowid, name, kind, description, content, created_at FROM project_memories WHERE project_id = ?
                   ORDER BY updated_at DESC, rowid DESC LIMIT ?)
               ORDER BY created_at, rowid""", (project_id, INDEX_MAX_ENTRIES))
        lines = []
        for row in rows:
            line = f"- [{row['kind']}] {row['name']}: {row['description']}"
            content = " ".join(row["content"].split())
            if content and content != row["description"]:
                line += f" | {content[:INDEX_CONTENT_CHARS]}{'...' if len(content) > INDEX_CONTENT_CHARS else ''}"
            lines.append(line)
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Prompt and tools of the chats of a project
# ---------------------------------------------------------------------------

def _store(services: ConversationStorage) -> ProjectMemoryStore:
    store = getattr(services, "project_memory", None)
    if store is None:
        store = ProjectMemoryStore(services.database)
        services.project_memory = store             # created once, on first use
    return store


def project_memory_store(services: ConversationStorage) -> ProjectMemoryStore:
    return _store(services)


def project_memory_section(services: ConversationStorage, project: dict[str, Any] | None) -> str:
    """Stable prompt section with the shared memory of the project ("" when the shared assistant is off)."""
    store = _store(services)
    if not project or not store.is_enabled(project):
        return ""
    index = store.index_text(project["id"])
    return ("## Shared project memory (facts, decisions and conventions of the project; every member of the project sees them)\n"
            + (index or "(empty)") + "\n"
            "Save with remember_for_project what the whole project team should know (decisions taken, conventions, "
            "shared facts). Personal facts about the user go with remember: they stay private.")


def with_project_tools(services: ConversationStorage, conversation: dict[str, Any], user_id: str | None, tools: list[Tool]) -> list[Tool]:
    """Chats of a project with the shared assistant: remember_for_project is offered to the editors."""
    if any(t.name == RememberForProjectTool.name for t in tools) or not conversation.get("project_id") or services.projects is None:
        return tools
    project = services.projects.get(conversation["project_id"])
    store = _store(services)
    if not store.is_enabled(project) or not store.can_edit(project, user_id):
        return tools
    return [*tools, RememberForProjectTool()]


class RememberForProjectTool(Tool):
    name = "remember_for_project"
    group = "memory"
    description = (
        "Saves a fact, decision or convention in the SHARED memory of the current project: every member of the "
        "project will see it in their chats of the project. Use it for team knowledge (e.g. 'we decided to use "
        "PostgreSQL', 'chapters are written in British English'); personal facts go with remember (private). "
        "Use the same name to update an entry."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "kebab-case slug, e.g. 'database-choice'"},
            "kind": {"type": "string", "enum": list(PROJECT_MEMORY_KINDS), "description": "What the entry is"},
            "description": {"type": "string", "description": "One-line summary"},
            "content": {"type": "string", "description": "The complete fact, decision (with why) or convention"},
        },
        "required": ["kind", "description", "content"],
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ConversationStorage = context.services
        conversation = services.conversations.get_conversation(context.conversation_id)
        project = services.projects.get(conversation.get("project_id")) if conversation and conversation.get("project_id") else None
        if not project:
            return ToolResult.failure("this chat is not part of a project: use remember for personal memories")
        store = _store(services)
        if not store.is_enabled(project):
            return ToolResult.failure("the shared assistant is turned off for this project")
        if not store.can_edit(project, context.user_id):
            return ToolResult.failure("only the owner and the editors of the project can write its shared memory")
        try:
            entry = store.save(project["id"], str(arguments.get("content", "")), str(arguments.get("description", "")),
                               str(arguments.get("kind", "fact")), arguments.get("name"), author_id=context.user_id)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Saved in the shared memory of the project '{project['name']}': {entry['name']} [{entry['kind']}]")
