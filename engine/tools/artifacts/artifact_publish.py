"""The artifact_publish tool (its lenient arguments: publish_args.py)."""

from __future__ import annotations

import asyncio

from engine.assistant.artifacts.service import MAX_SOURCE_CHARS
from engine.assistant.artifacts.limits import switched_off
from engine.assistant.artifacts.store import KINDS, ArtifactConflict, ArtifactError
from engine.tools.artifacts import chat_pictures, kind_steps, news_check, schemas as s
from engine.tools.artifacts.common import GROUP, card, service_of, summary, target_id, viewer_of
from engine.assistant.artifacts import scope_guard
from engine.assistant.artifacts.naming import SHOWCASE, reply_wording
from engine.assistant.artifacts.edits import Problem, ops_from, wanted
from engine.tools.artifacts.publish_args import apply_edits, files_of, kind_of, sorted_changes, with_entry
from engine.tools.artifacts.publish_ops import before_texts, changes_note, ops_files, slide_edits
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.receipts import artifact_published


def folder(arguments: dict) -> str | None:
    """The folder the model named (None: keep it as it is)."""
    value = arguments.get("folder")
    return str(value)[:200] if isinstance(value, str) and value.strip() else None

class ArtifactPublishTool(Tool):
    name = "artifact_publish"
    visual_output = "page"                     # looked at before it is told (loop/visual_check.py)
    visual_repair = True
    group = GROUP
    keyword_only = True
    project_writes = ""
    description = ("Publishes an ARTIFACT (to the user an AppliCE): a page the user keeps (the Showcase, Vetrina), "
                   "reopens, updates, may share. Create: kind, title, content. Update: artifact_id with ops, edits "
                   "or the whole content. Runs sandboxed and offline: inline what it needs. "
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
                read_version = int(current["current_version"])          # the version edits and ops are applied on
                whole = arguments.get("content") is not None or bool(files)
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
                        found = service.read(current["id"], viewer, path=path, version=read_version,
                                             limit=MAX_SOURCE_CHARS)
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
                files, kept_to_sources = news_check.checked(files, context)
                listed = await asyncio.to_thread(kind_steps.current_paths, service, viewer, current)
                files, made = await kind_steps.prepared(current["kind"], files, context, listed)
                kept_to_sources += made
                files = await asyncio.to_thread(chat_pictures.referenced, files, context)
                before =await asyncio.to_thread(before_texts, service, viewer, current, files, read_version)
                # edits / ops were applied on the version read: that is their base (a save meanwhile is merged)
                base = arguments.get("base_version") if whole else read_version
                record = await asyncio.to_thread(
                    service.publish, current["id"], viewer, files, "assistant", arguments.get("label") or "",
                    base, False, arguments.get("title"), arguments.get("description"),
                    arguments.get("capabilities"), folder(arguments))
                verb = "Updated"
                changed = changes_note(before, files, record.get("merged_with"))
            else:
                if arguments.get("edits") is not None or wanted(arguments):
                    return ToolResult.failure("edits and ops change an existing artifact: give its artifact_id, or content "
                                              "to create one")
                kind = kind or "page"
                refused_kind = switched_off(getattr(getattr(context, "services", None), "settings", None), kind)
                if refused_kind:
                    return ToolResult.failure(f"{refused_kind}. Nothing was published.")
                files, kept_to_sources = news_check.checked(with_entry(files, arguments.get("content"), kind), context)
                files, made = await kind_steps.prepared(kind, files, context)
                kept_to_sources += made
                files = await asyncio.to_thread(chat_pictures.referenced, files, context)
                record = await asyncio.to_thread(
                    service.create, viewer, arguments.get("title") or "Artifact", files, kind, arguments.get("description") or "",
                    arguments.get("icon") or "", arguments.get("capabilities"), context.conversation_id, "assistant",
                    arguments.get("label") or "", folder(arguments) or "")
                verb, changed = "Created", ""
        except (chat_pictures.Refused, kind_steps.Refused, OSError) as refused:
            return ToolResult.failure(f"{refused}. Nothing was published.")
        except ArtifactConflict as error:
            current = error.extra.get("current_version")
            overlap = "; ".join(f"{item['path']} lines {'-'.join(map(str, item['lines'][0]))}" if item.get("lines")
                                else item["path"] for item in error.extra.get("conflicts") or [])
            same = f" and the user changed the same lines ({overlap})" if overlap else ""
            return ToolResult.failure(f"the artifact changed meanwhile: version {current} is the current one{same}. "
                                      f"Read it (artifact_read) and publish again with base_version {current}")
        except ArtifactError as error:
            return ToolResult.failure(str(error.message))
        text = (f"{verb} the artifact {summary(record)}\nThe user opens it in {SHOWCASE}; the page is "
                f"private unless the user shares it. {reply_wording(record)}{changed}{kept_to_sources}")
        return ToolResult(text, cards=[card(record)],         # the store holds that version (SG-2)
                          receipts=[artifact_published(record["id"], int(record.get("current_version") or 0))])
