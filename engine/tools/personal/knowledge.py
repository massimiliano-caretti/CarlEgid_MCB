"""
Knowledge tools: searching the user's documents and managing the indexed folders.

search_documents: hybrid search with optional filters (date range, file types, folder or file name, author),
the chunks around each excerpt while the output fits (knowledge.neighbour_chunks), the sub-questions used shown
to the user and in the result, and, once, a "To do for you" proposal to install a reranker when none is
available (the user installs it; CarlEgid never downloads models).
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time

from engine.core.platform import os_support
from engine.core.i18n import msg
from engine.core.platform.os_support import memory_mb
from engine.knowledge.evidence import KIND_TOOL, hit_entry, record_search, version_note, versions
from engine.knowledge.knowledge_index import SearchHit, chat_search_scope, describe_age, format_hit
from engine.knowledge.retrieval import MAX_SUBQUESTIONS, decompose_query
from engine.tools.framework.base import Tool, ToolContext, ToolResult, path_list
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ChatAgenda, ChatContext, MemoryKnowledge

logger = logging.getLogger(__name__)

FILTER_ARGUMENTS = ("date_from", "date_to", "types", "name", "author")
NEIGHBOUR_CHARS = 700                     # characters of context kept before and after an excerpt
DEFAULT_MAX_RESULTS = 6
MAX_RESULTS = 15
RERANKER_PROPOSAL_KEY = "reranker_proposed"
_memory_probe: tuple[float, tuple[int | None, int | None]] = (0.0, (None, None))


def memory_free_mb() -> tuple[int | None, int | None]:
    """(free RAM MB, free VRAM MB) of this machine, best effort and cached for a minute (None = unknown)."""
    global _memory_probe
    if time.monotonic() - _memory_probe[0] < 60:
        return _memory_probe[1]
    ram = vram = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    ram = int(line.split()[1]) // 1024
                    break
    except (OSError, ValueError):
        pass
    if ram is None and not sys.platform.startswith("linux"):
        ram = (memory_mb() or (None, None))[1]          # Windows / macOS: no /proc
    if os_support.find_program("nvidia-smi") or os_support.nvidia_smi() != "nvidia-smi":
        try:
            out = subprocess.run([os_support.nvidia_smi(), "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=5).stdout.strip().splitlines()
            vram = sum(int(line.split(",")[0]) for line in out) if out else None   # every GPU, not the first
        except (OSError, ValueError, subprocess.SubprocessError):
            vram = None
    _memory_probe = (time.monotonic(), (ram, vram))
    return ram, vram


def search_filters(arguments: dict) -> dict:
    """The filters of a search_documents call, cleaned (unknown or empty values dropped)."""
    filters: dict = {}
    for key in ("date_from", "date_to", "name", "author"):
        value = str(arguments.get(key) or "").strip()
        if value:
            filters[key] = value
    types = arguments.get("types") or []
    if isinstance(types, str):
        types = [types]
    cleaned = ["." + str(t).strip().lower().lstrip(".") for t in types if str(t).strip()]
    if cleaned:
        filters["types"] = cleaned
    return filters


def format_hits(hits: list[SearchHit], limit: int, subqueries: list[str] | None = None) -> str:
    """
    The excerpts for the model: the sub-questions searched first, then every excerpt; the chunks around each
    excerpt follow it while the whole output stays within the tool output limit (the budget).
    """
    lines = []
    if subqueries:
        lines.append("Searched as: " + " | ".join(subqueries))
    blocks = [format_hit(number, hit) for number, hit in enumerate(hits, 1)]
    used = sum(len(block) + 2 for block in blocks) + sum(len(line) + 2 for line in lines)
    for number, hit in enumerate(hits):
        context = []
        if hit.before:
            context.append(f"[{number + 1} context before] ...{hit.before[-NEIGHBOUR_CHARS:]}")
        if hit.after:
            context.append(f"[{number + 1} context after] {hit.after[:NEIGHBOUR_CHARS]}...")
        extra = "\n".join(context)
        if extra and used + len(extra) + 2 <= limit:
            blocks[number] += "\n" + extra
            used += len(extra) + 2
    return "\n\n".join(lines + blocks)


async def propose_reranker(services: MemoryKnowledge, user_id: str | None, conversation_id: str | None) -> bool:
    """
    One "To do for you" proposal per user to install a reranker when none is available (knowledge.reranker=auto):
    the item explains what it brings and what it needs on this machine (RAM / VRAM). True when proposed now.
    """
    from engine.knowledge.reranker import install_guide
    from engine.memory.user_actions import PROPOSED, enabled, user_action_store

    settings = services.settings.knowledge
    if settings.reranker == "off" or not enabled(services):
        return False
    try:
        status = await services.knowledge.reranker.status()
    except Exception:
        return False
    if status.available:
        return False
    store = user_action_store(services)
    key = f"{RERANKER_PROPOSAL_KEY}:{user_id or ''}"
    if store.meta(key):
        return False
    import asyncio

    ram_mb, vram_mb = await asyncio.to_thread(memory_free_mb)      # nvidia-smi may take seconds: off the event loop
    models_dir = str(getattr(getattr(services.settings, "paths", None), "models_dir", "") or "") or None
    llama_server = getattr(services.knowledge.reranker, "llama_server", None)
    guide = install_guide(ram_mb, vram_mb, models_dir=models_dir, llama_server=await llama_server() if llama_server else None)
    _, created = store.create(
        user_id, str(msg("Install a reranker for better document answers")),
        details=f"{guide['explanation']} Model: {guide['model']} ({guide['memory_mb']} MB).",
        command="\n".join(guide["steps"]), why=str(msg("CarlEgid never downloads models: the reranker is yours to install")),
        priority="low", status=PROPOSED, conversation_id=conversation_id, origin="documents",
        check={"kind": "reranker"})
    store.set_meta(key, time.time())
    return created


class SearchDocumentsTool(Tool):
    name = "search_documents"
    read_only = True
    group = "knowledge"
    description = (
        "Searches the USER'S DOCUMENTS AND PROJECTS already indexed (code, PDF, Word, slides, notes, email...) and "
        "returns the most relevant excerpts with file and position. Use it for questions about their work, files, "
        "projects ('where did I implement...', 'what do my notes say about...'). For a multi-part question pass one "
        "short query per part in `queries`. Not for files outside the index nor past chats. Cite the sources [n]; "
        "state only what the excerpts say."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for (descriptive sentence)"},
            "queries": {"type": "array", "items": {"type": "string"},
                        "description": f"Optional sub-questions (first {MAX_SUBQUESTIONS} used)"},
            "collection": {"type": "string", "description": "Optional collection name (omitted: the chat's)"},
            "max_results": {"type": "integer", "default": DEFAULT_MAX_RESULTS,
                            "description": f"1-{MAX_RESULTS}, clamped"},
            "date_from": {"type": "string", "format": "date", "description": "Documents dated from (YYYY-MM-DD)"},
            "date_to": {"type": "string", "format": "date", "description": "Documents dated up to (YYYY-MM-DD)"},
            "types": {"type": "array", "items": {"type": "string"}, "description": "File types, e.g. [\"pdf\"]"},
            "name": {"type": "string", "description": "Text in the file path"},
            "author": {"type": "string", "description": "Text in the author"},
        },
        "required": ["query"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ChatContext = context.services
        knowledge = services.knowledge
        conversation = services.conversations.get_conversation(context.conversation_id) if context.conversation_id else None
        owner, only_source, collection_id = chat_search_scope(services, conversation, context.user_id)
        requested = str(arguments.get("collection") or "").strip()
        if requested and not only_source:
            found = knowledge.find_collection(requested, owner)
            if found and owner != context.user_id and not knowledge.collection_for_user(found["id"], context.user_id):
                found = None                                 # another account's collection not shared with this one
            reachable = knowledge.list_collections(context.user_id)
            if not found:                                    # one shared with this account (a member, or a group)
                wanted = requested.casefold()
                found = next((c for c in reachable if "shared_by" in c
                              and wanted in (c["id"], c["name"].casefold())), None)
                owner = found["user_id"] if found else owner
            if not found:
                names = ", ".join(c["name"] for c in reachable) or "none"
                return ToolResult.failure(f"no collection named '{requested}' (collections: {names})")
            collection_id = found["id"]
        if not knowledge.has_sources(owner):
            return ToolResult.failure("no indexed folder: the user can add some from the Documents panel "
                                      "or ask you to use add_knowledge_source")
        query = str(arguments.get("query", "")).strip()
        subqueries = [q.strip() for q in path_list(arguments.get("queries"))][:MAX_SUBQUESTIONS]   # one string: one query
        options = services.settings.knowledge
        if not subqueries and options.query_decomposition != "off":
            # Complex question in one query: heuristic split, else a small model only if it does not evict the main one
            small_model = options.decomposition_model or services.settings.ollama.title_model
            subqueries = await decompose_query(query, services.ollama, small_model, getattr(services, "residency", None))
        if subqueries:
            await context.status(msg("Searching the documents: {parts}", parts=" | ".join(subqueries)[:200]))
        filters = search_filters(arguments)
        try:
            top_k = max(1, min(int(arguments.get("max_results") or DEFAULT_MAX_RESULTS), MAX_RESULTS))
        except (TypeError, ValueError):
            top_k = DEFAULT_MAX_RESULTS
        trace: dict = {}
        started = time.monotonic()
        hits = await knowledge.search(query, owner, top_k=top_k, only_source_id=only_source,
                                      collection_id=collection_id, subqueries=subqueries, filters=filters or None,
                                      neighbours=int(getattr(options, "neighbour_chunks", 1) or 0), trace=trace,
                                      owner_view=owner == context.user_id)   # exclusions hide files from members only
        # Evidence of the answer (card at the end of the turn): queries, excerpts with their ranks, reranker
        record_search(knowledge.evidence, context.conversation_id, KIND_TOOL, query, subqueries, hits, trace, filters,
                      time.monotonic() - started, conflicts=bool(getattr(options, "value_conflicts", False)))
        try:
            await propose_reranker(services, owner, context.conversation_id)
        except Exception as exc:                        # a help, never a failure of the search
            logger.debug("Reranker proposal skipped: %s", exc)
        if not hits:
            scope = " with these filters" if filters else ""
            return ToolResult(f"No relevant excerpt found{scope}.")
        output = format_hits(hits, services.settings.agent.max_tool_output_chars, subqueries)
        # Dated versions of the same document among the excerpts: say which is the newest
        note = version_note(versions([hit_entry(number, hit) for number, hit in enumerate(hits, 1)]))
        if getattr(options, "value_conflicts", False):     # EV-5: different values for one subject, both named
            from engine.knowledge.value_conflicts import for_hits

            note = "\n".join(part for part in (note, for_hits(hits)) if part)
        return ToolResult(f"{output}\n\n{note}" if note else output)


class AddKnowledgeSourceTool(Tool):
    name = "add_knowledge_source"
    path_scope = "file_read"
    paths_from_process_cwd = True
    group = "knowledge"
    # A folder already in the index is indexed again (updated); the files are read, never changed
    description = "Indexes a folder for search_documents (in the background)."
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "Folder"}},
                    "required": ["path"]}
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Index the documents of the folder: {path}", path=arguments.get("path"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ChatAgenda = context.services
        try:
            source = services.knowledge.add_source(str(arguments.get("path", "")), context.user_id)
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        services.scheduler.start_background_job(
            msg("Indexing {path}", path=source["path"]), "documents", context.user_id,
            lambda progress: services.knowledge.index_source(source["id"], progress),
        )
        return ToolResult(f"Folder added: {source['path']}. Indexing continues in the background "
                          "(progress in the Activity panel).")


class ListKnowledgeSourcesTool(Tool):
    name = "list_knowledge_sources"
    read_only = True
    group = "knowledge"
    description = "Lists the indexed folders (files, status, skipped files) and the document collections."
    input_schema = {"type": "object", "properties": {}, "required": []}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: MemoryKnowledge = context.services
        knowledge = services.knowledge
        sources = knowledge.list_sources(context.user_id)
        collections = knowledge.list_collections(context.user_id)      # own, and shared with the account (PC-4.3)
        if not sources and not collections:
            return ToolResult("No indexed folders.")
        lines = [] if sources else ["No indexed folders of your own."]
        for source in sources:
            line = (f"- {source['path']}: {source['file_count']} files, {source['chunk_count']} chunks, "
                    f"status {source['status']}, updated {describe_age(source['last_indexed_at'])}")
            problems = {k: v for k, v in (source.get("report") or {}).items() if k != "indexed" and v}
            if problems:
                line += " — not indexed: " + ", ".join(f"{count} {status.replace('_', ' ')}" for status, count in problems.items())
            if source.get("notice"):
                line += f" — {source['notice']['text']}"
            lines.append(line)
        paths = {s["id"]: s["path"] for s in sources}
        if collections:
            lines.append("Collections:")
            for c in collections:
                if "shared_by" in c:          # another account's: its folders' paths stay its owner's
                    lines.append(f"- {c['name']}: shared with you ({c.get('access') or 'read'}), "
                                 f"{len(c['source_ids'])} folders")
                else:
                    lines.append(f"- {c['name']}: " + (", ".join(paths.get(sid, "?") for sid in c["source_ids"])
                                                      or "empty"))
        return ToolResult("\n".join(lines))
