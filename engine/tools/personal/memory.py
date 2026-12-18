"""
Tools the agent uses to manage its own memories explicitly.

  - update_working_memory  rewrites the notepad of the current task (or one section of it)
  - remember               saves/updates a long-term memory
  - recall                 searches the long-term memory (stale references marked, engine/memory/reference_checks)
  - forget                 deletes a wrong or outdated memory
"""

from __future__ import annotations

from engine.core.i18n import msg
from engine.memory import reference_checks
from engine.memory.long_term_memory.helpers import DOCUMENT_MARK, unverified_document
from engine.memory.long_term_memory.history import ACTOR_REMEMBER_TOOL
from engine.tools.framework.base import Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import MemoryKnowledge


class UpdateWorkingMemoryTool(Tool):
    name = "update_working_memory"
    group = "memory"
    description = (
        "Writes your WORKING MEMORY for the current task (this chat only). Write it at the start of multi-step tasks "
        "and after important steps: it is shown to you at the start of your next turns in this chat and survives when "
        "old messages leave the context. Use this structure (Markdown):\n"
        "## Goal\n...\n## Plan\n- [x] step done\n- [ ] step to do\n## Facts found\n- (e.g. 'the "
        "config is read in config_loader.py:15')\n## Useful commands\n- (e.g. tests: run_tests tests/test_api.py)\n"
        "To change ONE section pass its title in 'section' and only its new text in 'content'; without 'section' "
        "the content replaces everything. The 'Code state' section is updated automatically: do not rewrite it."
    )
    input_schema = {
        "type": "object",
        "properties": {
            # An empty call without 'section' is refused by run() (it would wipe the notepad: found live)
            "content": {"type": "string", "description": "Whole notepad (Markdown), or the new text of 'section' "
                                                         "(empty only with 'section')"},
            "section": {"type": "string", "description": "Optional: title of the one section to replace or add "
                                                         "(e.g. 'Plan')"},
        },
        "required": ["content"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.turn.work_state import SECTION_TITLE, keep_code_state, replace_section, split_code_state

        content = str(arguments.get("content") or "")
        section = str(arguments.get("section") or "").strip()
        if not section and not content.strip():
            # Found live: {} or {"content": ""} replaced the whole notepad with nothing
            return ToolResult.failure("Nothing to write: 'content' is empty (to empty one section pass its 'section'); "
                                      "the working memory was left unchanged.", "invalid_input")
        services: MemoryKnowledge = context.services
        current = services.working_memory.get(context.conversation_id)
        from engine.coding.turn.task_ledger import keep_ledger
        kept = keep_ledger(content, section, current)       # agent.task_ledger: merged by id, an entry left out stays
        if kept is not None:
            content, section = kept, ""
        if section and f"## {section.lstrip('#').strip()}".lower() != SECTION_TITLE.lower():
            written, _ = split_code_state(current or "")
            content = replace_section(written, section, content)
        content = keep_code_state(content, current)
        saved = services.working_memory.set(context.conversation_id, content)
        return ToolResult(f"Working memory updated ({len(saved)} characters).")


class RememberTool(Tool):
    name = "remember"
    group = "memory"
    # A memory almost identical in meaning (embedding similarity) is updated too; a temporary chat saves nothing
    description = (
        "Saves a LASTING fact in the long-term memory (shared by all chats). One fact per memory. Save when the user "
        "asks you to remember something. The same name updates an existing memory."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "kebab-case slug, e.g. 'language-preference' (omitted: from "
                                                      "description)"},
            # No enum: long_term_memory.normalize_type maps any other value to user (TM-5)
            "type": {"type": "string", "default": "user",
                     "description": "user: who they are, preferences; feedback: how to work (add Why and How to "
                                    "apply); project: ongoing work, absolute dates; reference: URLs, paths; other: "
                                    "user"},
            "description": {"type": "string", "description": "One-line summary"},
            "content": {"type": "string", "description": "The complete fact"},
        },
        "required": ["description", "content"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not getattr(context, "learn", True):
            # Temporary chat or evaluation turn (benchmarks, smoke tests): nothing may become a memory of the real user
            return ToolResult(msg("Not saved: memory is off in this chat (temporary chat or test run)."))
        from engine.memory.memory_origin import for_tool_call

        services: MemoryKnowledge = context.services
        content, description = str(arguments.get("content", "")), str(arguments.get("description", ""))
        # SR26-32: read in a tool result or a document of this turn -> "document": unconfirmed, never a rule
        origin, source = for_tool_call(context, f"{description}\n{content}")
        memory = await services.long_term_memory.save(
            content=content,
            description=description,
            memory_type=arguments.get("type"),
            name=arguments.get("name"),
            source_conversation_id=context.conversation_id,
            user_id=context.user_id,
            actor=ACTOR_REMEMBER_TOOL,
            origin=origin,
        )
        if source:
            return ToolResult(f"Memory saved: {memory['name']} [{memory['type']}], {DOCUMENT_MARK} (read in "
                              f"{source}): the user confirms it in the memory panel.")
        return ToolResult(f"Memory saved: {memory['name']} [{memory['type']}]")


class RecallTool(Tool):
    name = "recall"
    read_only = True
    group = "memory"
    description = "Searches the long-term memory by meaning."
    input_schema = {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Question or topic"}},
        "required": ["query"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: MemoryKnowledge = context.services
        results = await services.long_term_memory.search(
            str(arguments.get("query", "")), top_k=10, min_similarity=0.3, user_id=context.user_id,
        )
        if not results:
            return ToolResult("No relevant memories.")
        # SG-8: the stale references marked here too, as in the turn's memories (engine/memory/reference_checks)
        results = await reference_checks.for_turn(services, results, user_id=context.user_id,
                                                  computer=context.computer_access, project_root=context.project_root,
                                                  remote=context.remote is not None)
        if getattr(services.long_term_memory, "dated", False):     # memory.dated_memory (EV-4): an expired fact marked
            from engine.memory.memory_dating import expired

            results = [{**m, "content": f"[no longer holds: it held until {m['valid_until']}] {m['content']}"}
                       if expired(m) else m for m in results]
        return ToolResult("\n\n".join(
            f"[{m['type']}] {m['name']} (updated {m['updated_at'][:10]}"
            f"{', ' + DOCUMENT_MARK if unverified_document(m) else ''})\n{m['content']}" for m in results
        ))


class ForgetTool(Tool):
    name = "forget"
    group = "memory"
    # A memory with a photo (remember_where) is refused: the user deletes it from the memory panel
    description = "Deletes a wrong or outdated long-term memory."
    input_schema = {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "Name or id"}},
        "required": ["name"],
    }
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.memory.photo_memories import photo_store

        if not getattr(context, "learn", True):
            # Temporary chat or evaluation turn: it never changes the real user's long-term memory, deletions included
            return ToolResult(msg("Not deleted: memory is off in this chat (temporary chat or test run)."), ok=False)
        services: MemoryKnowledge = context.services
        memory = services.long_term_memory.get_by_name(str(arguments.get("name", "")), context.user_id)
        if memory is None:
            memory = services.long_term_memory.get(str(arguments.get("name", "")))
            memory = memory if memory and memory["user_id"] == context.user_id else None
        if memory and photo_store(context.services).has_photo(memory["id"], context.user_id):
            # A memory with a photo ("remember where I put this") is deleted by the user only, from the memory panel
            return ToolResult("This memory has a photo: only the user can delete it, from the memory panel.", ok=False)
        deleted = services.long_term_memory.delete(str(arguments.get("name", "")), context.user_id,
                                                   actor=ACTOR_REMEMBER_TOOL, action="forgotten")
        return ToolResult("Memory deleted." if deleted else "Memory not found.", ok=deleted)


class SearchConversationsTool(Tool):
    name = "search_conversations"
    read_only = True
    group = "memory"
    description = (
        "Searches the user's PAST CONVERSATIONS (by meaning): what was said, decided or solved in other "
        "chats. Use it when the user refers to earlier discussions ('as we did before...', 'last time', "
        "'we talked about it') or when similar work has probably already been done. Returns excerpts and links."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for (topic, problem, keywords)"},
            "max_results": {"type": "integer", "default": 5, "description": "1-10, clamped"},
        },
        "required": ["query"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.memory.conversation_recall import format_recall_hits

        services: MemoryKnowledge = context.services
        recall = services.recall
        if recall is None:
            return ToolResult.failure("conversation search is not available")
        try:
            top_k = min(max(int(arguments.get("max_results") or 5), 1), 10)
        except (TypeError, ValueError):
            top_k = 5
        hits = await recall.search(str(arguments.get("query", "")), context.user_id, top_k,
                                   exclude_conversation_id=context.conversation_id)
        if not hits:
            return ToolResult("No relevant past conversations.")
        return ToolResult("From past conversations (cite the chat when you use this information):\n\n" + format_recall_hits(hits))
