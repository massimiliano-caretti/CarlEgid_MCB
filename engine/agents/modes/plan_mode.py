"""
Plan mode ("Plan first"): a per-chat switch.

When it is on, the turn is an EXPLORATION turn: the agent can use only the read-only
tools (Tool.read_only: reading files, searching, listing, reading the web, code
intelligence...) and its answer is a PLAN (goal, files involved, numbered steps, risks,
verification). The plan is saved as a special attachment of the answer (kind "plan")
and the interface shows it as a card with "Approve and run", "Edit plan" and "Discard".

Approving sends a normal turn (plan mode off for that turn only) whose task is the
approved plan text (approved_plan_message).
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from engine.core.ids import new_id, utc_now_iso
from engine.core.service_views import ToolCatalogue
from engine.tools.framework.base import Tool

if TYPE_CHECKING:
    from engine.storage.database import Database

ATTACHMENT_KIND = "plan"
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DISCARDED = "discarded"
STATUSES = (STATUS_PENDING, STATUS_APPROVED, STATUS_DISCARDED)
MAX_PLAN_CHARS = 20000

# Read-only tools always offered in plan mode (when available to the chat), on top of the
# read-only ones chosen for the request: exploring the code, the files and the web
PLAN_TOOLS = (
    "find_tools", "ask_user", "read_file", "list_directory", "search_code", "find_files", "file_outline",
    "code_navigation", "editor_context", "git_status", "git_diff", "git_log", "web_search", "fetch_webpage",
)

PLAN_MODE_PROMPT = """## PLAN MODE (active for this request: it takes precedence over the method above)
The user wants a PLAN to approve BEFORE anything is changed. In this turn:
1. EXPLORE with the read-only tools only (read_file, search_code, find_files, file_outline, code_navigation,
   list_directory, git_status/git_diff, web_search, fetch_webpage...). You cannot write or edit files, run
   commands or code, send messages or change anything: those tools are refused in plan mode.
2. Do NOT carry out the task. Do not write the final code: describe the changes precisely instead.
3. Interview first when the plan depends on choices only the user can make (scope, behaviour, trade-offs): ask
   them ALL in ONE ask_user call (more_questions, up to 4, each with options and the one you recommend), after
   exploring and never about what the code answers. Otherwise make reasonable assumptions and state them.
4. Your final answer is ONLY the plan, in Markdown, with exactly these sections:
## Goal
(one or two sentences: what will be achieved)
## Files involved
(bullet list: path - what changes there; mark new files as "new")
## Steps
(numbered list: small, concrete, ordered steps that another agent can follow without re-exploring)
## Risks
(what could break, open questions, assumptions)
## Verification
(how the result will be checked: tests to run or write, commands, what to look at)
The user will approve, edit or discard the plan; after the approval you will carry it out."""

PLAN_MODE_REFUSAL = (
    "the tool {name} is not available in PLAN MODE: in this turn you can only use read-only tools "
    "(read, search, list, web reading). Do not try to change anything now: finish exploring and write the plan "
    "(Goal, Files involved, Steps, Risks, Verification); the changes will be made after the user approves it."
)

APPROVED_PLAN_PREFIX = (
    "[Approved plan] The user approved this plan: carry it out now, step by step, with the tools. "
    "Follow the steps in order, then run the verification it describes and report what you did.\n\n"
)

NUMBERED_LINE = re.compile(r"^\s*\d+[.)]\s+\S", re.MULTILINE)
SECTION_HEADING = re.compile(r"^\s*#{1,4}\s*(steps|goal|verification|risks|files)", re.IGNORECASE | re.MULTILINE)


def plan_tools(services: ToolCatalogue, selected: list[Tool], computer_access: bool,
               allowed: set[str] | None = None) -> list[Tool]:
    """
    Tools of a plan-mode turn: the read-only tools among those selected for the request,
    plus the exploration tools of PLAN_TOOLS. `allowed` limits the names (assistant with its own tools).
    """
    chosen = [tool for tool in selected if tool.read_only]
    names = {tool.name for tool in chosen}
    for tool in services.tools.select(list(PLAN_TOOLS), computer_access=computer_access):
        if tool.read_only and tool.name not in names and (allowed is None or tool.name in allowed):
            chosen.append(tool)
            names.add(tool.name)
    return chosen


def looks_like_plan(text: str) -> bool:
    """A plan has numbered steps (at least two) or the expected sections: a question or an error message does not."""
    stripped = (text or "").strip()
    if len(stripped) < 40:
        return False
    return len(NUMBERED_LINE.findall(stripped)) >= 2 or len(SECTION_HEADING.findall(stripped)) >= 2


def plan_attachment(text: str, message_id: str) -> dict:
    """Special attachment of the answer that holds the plan (shown as a card)."""
    return {"id": new_id(), "kind": ATTACHMENT_KIND, "name": "plan", "message_id": message_id,
            "text": text.strip()[:MAX_PLAN_CHARS], "status": STATUS_PENDING, "updated_at": utc_now_iso()}


def approved_plan_message(plan_text: str) -> str:
    """Task of the turn that carries out an approved plan."""
    text = plan_text.strip()[:MAX_PLAN_CHARS]
    return text if text.startswith(APPROVED_PLAN_PREFIX) else APPROVED_PLAN_PREFIX + text


def update_plan(database: "Database", message: dict, attachment_id: str, text: str | None = None,
                status: str | None = None) -> dict | None:
    """Edits the text and/or the status of a plan attachment; returns the updated attachment (None if not found)."""
    if status is not None and status not in STATUSES:
        raise ValueError(status)
    updated = None
    with database.transaction() as conn:
        # The attachments are re-read inside the write: one added since `message` was loaded is not lost.
        row = conn.execute("SELECT attachments FROM messages WHERE id = ?", (message["id"],)).fetchone()
        try:
            attachments = list(json.loads(row[0]) or []) if row is not None and row[0] else []
        except (TypeError, ValueError):
            attachments = []
        for index, attachment in enumerate(attachments):
            if isinstance(attachment, dict) and attachment.get("id") == attachment_id \
                    and attachment.get("kind") == ATTACHMENT_KIND:
                updated = dict(attachment)
                if text is not None:
                    updated["text"] = text.strip()[:MAX_PLAN_CHARS]
                if status is not None:
                    updated["status"] = status
                updated["updated_at"] = utc_now_iso()
                attachments[index] = updated
                conn.execute("UPDATE messages SET attachments = ? WHERE id = ?",
                             (json.dumps(attachments, ensure_ascii=False), message["id"]))
                break
    if updated is None:
        return None
    from engine.storage.conversation_store import invalidate_message_cache
    invalidate_message_cache(database, message.get("conversation_id"))    # written outside the store
    return updated
