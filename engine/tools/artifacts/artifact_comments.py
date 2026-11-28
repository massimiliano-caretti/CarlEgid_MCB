"""
artifact_comments: the assistant reads the comment threads of an artifact and answers them (docs/ARTIFACTS.md §4
comments, §6). A comment addressed to the assistant sends its owner a notification (engine/assistant/artifacts/
runtime/comments.py); this is how the assistant answers it. Refused unless the turn's user may open the artifact and
the artifact declared `comments`. The replies carry the author kind "assistant".
"""

from __future__ import annotations

from engine.assistant.artifacts.runtime import COMMENTS
from engine.assistant.artifacts.runtime.access import RuntimeRefused, require
from engine.assistant.artifacts.runtime.comments import ArtifactComments, Author
from engine.core.service_views import ConversationStorage
from engine.tools.artifacts.turn_access import as_text, open_for_turn
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties

ACTIONS = ("list", "reply")

PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "list: the threads; reply: answer one"},
    "artifact_id": {"type": "string", "description": "The artifact"},
    "open_only": {"type": "boolean", "description": "list: leave out the resolved threads"},
    "for_assistant": {"type": "boolean", "description": "list: only the threads addressed to the assistant"},
    "thread_id": {"type": "string", "description": "reply: the thread to answer (its id from list)"},
    "body": {"type": "string", "description": "reply: the text of the answer"},
}


def _args(names: tuple[str, ...], required: tuple[str, ...]) -> dict:
    return {"type": "object", "properties": {name: PROPERTIES[name] for name in ("artifact_id", *names)},
            "required": ["artifact_id", *required]}


class ArtifactCommentsTool(Tool):
    name = "artifact_comments"
    group = "documents"
    keyword_only = True
    description = (
        "Reads the COMMENT threads of an artifact (a page made with CarlEgid that declared comments) and answers "
        "them: 'list' gives each thread with its anchor in the page, its comments and whether it is resolved "
        "(for_assistant: addressed to you); 'reply' adds your answer to one thread."
    )
    input_schema = {"type": "object", "required": ["action", "artifact_id"], "properties": brief_properties(PROPERTIES, {
        "action": "Action", "artifact_id": "Artifact", "open_only": "list: open threads only",
        "for_assistant": "list: only those for you", "thread_id": "reply: thread", "body": "reply: text"})}
    operation_key = "action"
    operations = {
        "list": OperationSpec("The threads with their comments", _args(("open_only", "for_assistant"), ())),
        "reply": OperationSpec("Answer one thread", _args(("thread_id", "body"), ("thread_id", "body"))),
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = arguments.get("action")
        if action not in ACTIONS:
            return ToolResult.failure("unknown action: use list or reply")
        services: ConversationStorage = context.services
        try:
            opened = open_for_turn(context, arguments.get("artifact_id"))
            require(opened, COMMENTS)
            store = ArtifactComments(services.database)
            if action == "reply":
                thread = store.reply(opened.artifact_id, str(arguments.get("thread_id") or ""), Author.assistant(),
                                     arguments.get("body"))
                return ToolResult(f"Reply added to thread {thread['id']} ({len(thread['comments'])} comments).")
            threads = store.threads(opened.artifact_id, include_resolved=not arguments.get("open_only"))
            if arguments.get("for_assistant"):
                threads = [thread for thread in threads if thread["to_assistant"]]
            return ToolResult(as_text([_brief(thread) for thread in threads]) if threads else "No comments.")
        except RuntimeRefused as exc:
            return ToolResult.failure(str(exc.message))


def _brief(thread: dict) -> dict:
    """A thread as the model reads it: no ids of the people, only their names."""
    return {"thread_id": thread["id"], "anchor": thread["anchor"], "resolved": thread["resolved"],
            "for_assistant": thread["to_assistant"],
            "comments": [{"author": comment["author_name"] or comment["author_kind"], "kind": comment["author_kind"],
                          "text": comment["body"], "at": comment["created_at"]} for comment in thread["comments"]]}
