"""
artifact_data: the assistant reads and writes the shared database of an artifact (docs/ARTIFACTS.md §4 db, §6) — the
same documents its page's viewers read and write through window.carlegid.db (engine/assistant/artifacts/runtime/
db.py). Refused unless the turn's user may open the artifact and the artifact declared `db`; the limits and the
conditional writes (if_version) are the database's own. What the assistant writes is marked "assistant".
"""

from __future__ import annotations

from engine.assistant.artifacts.runtime import DB
from engine.assistant.artifacts.runtime.access import RuntimeRefused, require
from engine.assistant.artifacts.runtime.db import ArtifactDatabase
from engine.core.service_views import ConversationStorage
from engine.tools.artifacts.turn_access import ASSISTANT_AUTHOR, as_text, open_for_turn
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties, typed_brief_properties

ACTIONS = ("collections", "get", "list", "query", "set", "update", "delete", "batch")

FILTER = {"type": "object", "description": "One condition: the field, the comparison, the value", "properties": {
    "field": {"type": "string", "description": "A field name or a path like a.b"},
    "op": {"type": "string", "enum": ["eq", "ne", "lt", "lte", "gt", "gte", "in", "contains"],
           "description": "eq when omitted; in: value is a list; contains: a text or a list holding the value"},
    "value": {"type": ["string", "number", "boolean", "null", "array"],
              "items": {"type": ["string", "number", "boolean", "null"]}, "description": "A text, number, true / false or null (a list for in)"}}, "required": ["field"]}
WRITE = {"type": "object", "description": "One write of the batch", "properties": {
    "op": {"type": "string", "enum": ["set", "update", "delete"], "description": "The write"},
    "collection": {"type": "string", "description": "The collection"},
    "id": {"type": "string", "description": "The document id"},
    "data": {"type": "object", "additionalProperties": {}, "description": "set / update: the JSON object"},
    "if_version": {"type": "integer", "description": "Write only if the document is at this version (0 = new)"}},
    "required": ["op", "collection", "id"]}

PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do (see the description)"},
    "artifact_id": {"type": "string", "description": "The artifact whose database to use"},
    "collection": {"type": "string", "description": "The collection (letters, digits, - and _)"},
    "doc_id": {"type": "string", "description": "The document id (get, set, update, delete)"},
    "data": {"type": "object", "additionalProperties": {}, "description": "set: the whole JSON object; update: the "
                                                                          "top-level fields to change"},
    "if_version": {"type": "integer", "description": "set / update / delete only if the document is at this version "
                                                     "(0 = it must not exist yet); a mismatch changes nothing"},
    "filters": {"type": "array", "items": FILTER, "description": "query: conditions that must all hold"},
    "order_by": {"type": "string", "description": "query: the field to sort on (the document id when omitted)"},
    "descending": {"type": "boolean", "description": "query: newest / largest first"},
    "limit": {"type": "integer", "description": "list / query: documents per page (100 when omitted, at most 500)"},
    "after": {"type": "string", "description": "list: the `next` of the previous page"},
    "offset": {"type": "integer", "description": "query: the `next_offset` of the previous page"},
    "operations": {"type": "array", "items": WRITE, "description": "batch: up to 100 writes, all applied or none"},
}


def _args(names: tuple[str, ...], required: tuple[str, ...]) -> dict:
    return {"type": "object", "properties": {name: PROPERTIES[name] for name in ("artifact_id", *names)},
            "required": ["artifact_id", *required]}


class ArtifactDataTool(Tool):
    name = "artifact_data"
    group = "documents"
    keyword_only = True
    description = (
        "Reads and writes the shared DATABASE of an artifact (a page made with CarlEgid that declared db): "
        "collections of JSON documents its viewers also read and write. 'collections' lists them; 'get' / 'list' / "
        "'query' read; 'set' replaces, 'update' merges top-level fields, 'delete' removes, 'batch' several writes "
        "at once. Read before writing; if_version makes a write conditional."
    )
    # The model-facing schema: names and types, short descriptions (the catalogue keeps the detail, validation uses it)
    input_schema = {"type": "object", "required": ["action", "artifact_id"], "properties": {
        **brief_properties({name: PROPERTIES[name] for name in ("action", "data", "filters", "operations")},
                           {"action": "Action", "data": "JSON object", "filters": "query: conditions",
                            "operations": "batch: writes"}),
        **typed_brief_properties(PROPERTIES, {
            "artifact_id": "Artifact", "collection": "Collection", "doc_id": "Document id",
            "if_version": "Expected version",
            "order_by": "query: sort field", "descending": "query: descending", "limit": "Page size",
            "after": "list: next page", "offset": "query: next page"})}}
    operation_key = "action"
    operations = {
        "collections": OperationSpec("The collections with their document counts, and the space used", _args((), ())),
        "get": OperationSpec("One document", _args(("collection", "doc_id"), ("collection", "doc_id"))),
        "list": OperationSpec("A page of a collection in id order", _args(("collection", "limit", "after"),
                                                                           ("collection",))),
        "query": OperationSpec("The documents matching every filter", _args(
            ("collection", "filters", "order_by", "descending", "limit", "offset"), ("collection",))),
        "set": OperationSpec("Replace (or create) a document", _args(("collection", "doc_id", "data", "if_version"),
                                                                    ("collection", "doc_id", "data"))),
        "update": OperationSpec("Merge top-level fields into a document", _args(
            ("collection", "doc_id", "data", "if_version"), ("collection", "doc_id", "data"))),
        "delete": OperationSpec("Remove a document", _args(("collection", "doc_id", "if_version"),
                                                           ("collection", "doc_id"))),
        "batch": OperationSpec("Several writes, all or none", _args(("operations",), ("operations",))),
    }
    # The viewers' data: a delete or a set replaces what they wrote (no undo)
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = arguments.get("action")
        if action not in ACTIONS:
            return ToolResult.failure("unknown action: use " + ", ".join(ACTIONS))
        services: ConversationStorage = context.services
        try:
            opened = open_for_turn(context, arguments.get("artifact_id"))
            require(opened, DB)
            return ToolResult(as_text(self._act(ArtifactDatabase(services.database), opened.artifact_id, action,
                                                arguments)))
        except RuntimeRefused as exc:
            return ToolResult.failure(str(exc.message))

    @staticmethod
    def _act(store: ArtifactDatabase, artifact_id: str, action: str, arguments: dict):
        collection, doc_id = arguments.get("collection"), arguments.get("doc_id")
        if action == "collections":
            return {"collections": store.collections(artifact_id), **store.usage(artifact_id)}
        if action == "get":
            return {"found": (document := store.get(artifact_id, collection, doc_id)) is not None, "document": document}
        if action == "list":
            return store.list(artifact_id, collection, arguments.get("after"), arguments.get("limit"))
        if action == "query":
            return store.query(artifact_id, collection, arguments.get("filters"), arguments.get("order_by"),
                               bool(arguments.get("descending")), arguments.get("limit"), arguments.get("offset"))
        if action == "batch":
            return {"results": store.batch(artifact_id, arguments.get("operations"), ASSISTANT_AUTHOR)}
        write = {"op": action, "collection": collection, "id": doc_id, "data": arguments.get("data"),
                 "if_version": arguments.get("if_version")}
        return store.batch(artifact_id, [write], ASSISTANT_AUTHOR)[0]
