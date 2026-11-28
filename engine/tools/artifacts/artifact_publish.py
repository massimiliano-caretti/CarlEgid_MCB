"""The artifact_publish tool (its lenient arguments: publish_args.py)."""

from __future__ import annotations

import asyncio

from engine.assistant.artifacts.service import MAX_SOURCE_CHARS
from engine.assistant.artifacts.store import KINDS, ArtifactConflict, ArtifactError
from engine.tools.artifacts import chat_pictures, schemas as s
from engine.tools.artifacts.common import GROUP, card, service_of, summary, target_id, viewer_of
from engine.assistant.artifacts import scope_guard
from engine.assistant.artifacts.edits import Problem, ops_from, wanted
from engine.tools.artifacts.publish_args import apply_edits, files_of, kind_of, sorted_changes, with_entry
from engine.tools.artifacts.publish_ops import ops_files, slide_edits
from engine.tools.framework.base import Tool, ToolContext, ToolResult


def folder(arguments: dict) -> str | None:
    """The folder the model named (None: keep it as it is)."""
    value = arguments.get("folder")
    return str(value)[:200] if isinstance(value, str) and value.strip() else None

class ArtifactPublishTool(Tool):
    name = "artifact_publish"
    group = GROUP
    keyword_only = True
    project_writes = ""
    description = ("Publishes an ARTIFACT: a page the user keeps (the Artefatti section), opens again, updates and may "
                   "share. Create: kind, title, content (the kind's simple format). Update: artifact_id with ops, edits "
                   "[{old, new}] or the whole content. Runs sandboxed and offline: inline what it needs. "
                   "react: App.jsx; libs lucide-react, recharts, lodash, papaparse, xlsx, d3, mathjs; Tailwind ok.")
    input_schema = s.PUBLISH_SCHEMA
    annotations = s.PUBLISHING

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        arguments = sorted_changes(arguments)
        service, viewer = service_of(context), viewer_of(context)
        try:                                      # {"path", "from": <a picture of this chat>}: its bytes
            files = await asyncio.to_thread(chat_pictures.copied, files_of(arguments.get("files")), context)
        except (chat_pictures.Refused, OSError) as refused:
            return ToolResult.failure(f"{refused}. Nothing was published.")
        updating = arguments.get("edits") is not None or wanted(arguments) or arguments.get("base_version") is not None
        artifact_id = await asyncio.to_thread(target_id, service, viewer, str(arguments.get("artifact_id") or "").strip(),
                                              context, updating)
        kind = kind_of(arguments.get("kind")) if arguments.get("kind") else None
        if arguments.get("kind") and kind is None:
            return ToolResult.failure(f"unknown kind {str(arguments['kind'])[:40]!r}: one of {', '.join(KINDS)}")
        try:
            if artifact_id:
                current = await asyncio.to_thread(service.get, artifact_id, viewer)
                files = with_entry(files, arguments.get("content"), current["kind"])
                message = scope_guard.message_of(context, current["id"])     # the open artifact: its request
                if wanted(arguments):                     # kind-aware ops (slides / cells / sections / board / charts)
                    try:
                        refused = scope_guard.refused_ops(ops_from(arguments), message)
                    except Problem:
                        refused = ""
                    if refused:
                        return ToolResult.failure(f"{refused}. Nothing was published.")
                    files, problem = await asyncio.to_thread(ops_files, service, viewer, current, arguments, files)
                    if problem:
                        return ToolResult.failure(f"{problem}. Nothing was published.")
                if arguments.get("edits") is not None:
                    def read(path):
                        found = service.read(current["id"], viewer, path=path, limit=MAX_SOURCE_CHARS)
                        return found["path"], found.get("content") if isinstance(found.get("content"), str) else ""

                    edited, problem = await asyncio.to_thread(apply_edits, arguments.get("edits"), read, files)
                    if problem and current["kind"] == "slides":    # old copied from the note's slide view
                        edited, problem = await asyncio.to_thread(slide_edits, service, viewer, current,
                                                                  arguments.get("edits"), files, problem)
                    if problem:
                        return ToolResult.failure(f"{problem}. Nothing was published.")
                    touched = {item["path"] for item in edited}
                    files = [item for item in files if item.get("path") not in touched] + edited
                files = await asyncio.to_thread(scope_guard.guarded, service, viewer, current, files, message)
                files = await asyncio.to_thread(chat_pictures.referenced, files, context)
                record = await asyncio.to_thread(
                    service.publish, current["id"], viewer, files, "assistant", arguments.get("label") or "",
                    arguments.get("base_version"), False, arguments.get("title"), arguments.get("description"),
                    arguments.get("capabilities"), folder(arguments))
                verb = "Updated"
            else:
                if arguments.get("edits") is not None or wanted(arguments):
                    return ToolResult.failure("edits and ops change an existing artifact: give its artifact_id, or content "
                                              "to create one")
                kind = kind or "page"
                files = await asyncio.to_thread(chat_pictures.referenced, with_entry(files, arguments.get("content"),
                                                                                     kind), context)
                record = await asyncio.to_thread(
                    service.create, viewer, arguments.get("title") or "Artifact", files, kind, arguments.get("description") or "",
                    arguments.get("icon") or "", arguments.get("capabilities"), context.conversation_id, "assistant",
                    arguments.get("label") or "", folder(arguments) or "")
                verb = "Created"
        except (chat_pictures.Refused, OSError) as refused:
            return ToolResult.failure(f"{refused}. Nothing was published.")
        except ArtifactConflict as error:
            current = error.extra.get("current_version")
            return ToolResult.failure(f"the artifact changed meanwhile: version {current} is the current one. Read it "
                                      f"(artifact_read) and publish again with base_version {current}")
        except ArtifactError as error:
            return ToolResult.failure(str(error.message))
        text = (f"{verb} the artifact {summary(record)}\nThe user opens it in the Artefatti section; the page is "
                f"private unless the user shares it.")
        return ToolResult(text, cards=[card(record)])
