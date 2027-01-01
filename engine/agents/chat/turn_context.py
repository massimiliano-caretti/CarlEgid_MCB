"""
Context of a chat turn: the material the prompt and the turn note are built from.

Relevant excerpts of the user's documents, the project section, the standing instructions, the environment
facts of an open code project, the user's open to-do items, the single batched embedding of the request and
the context window the steps of the agent loop will use (so the short-term summary covers what they leave out),
and the context budget of the turn (engine/agents/loop/context_budget.py) applied to the injected sources.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import asyncio
import json
import logging
from dataclasses import dataclass, replace
from pathlib import Path

from engine.agents.loop import context_budget
from engine.agents.loop.agent_loop import required_context
from engine.agents.chat.request import ChatTurnRequest
from engine.agents.specialists.project_assistant import project_memory_section
from engine.agents.prompts.prompts import PromptParts, labelled, memories_section
from engine.knowledge.retrieval import heuristic_subquestions, is_complex_question
from engine.agents.intent.detectors import is_follow_up
from engine.knowledge.evidence import KIND_AUTOMATIC, record_search
from engine.llm.backends import embedding_prompts
from engine.llm.context.context_builder import estimate_text_tokens, reply_reserve
from engine.security.guards.injection_guard import DOCUMENTS_SOURCE, fence_external
from engine.storage.conversation_store.turn_snapshot import chat_messages

if TYPE_CHECKING:                     # the document index (97 modules) is imported only where it is searched
    from engine.knowledge.knowledge_index import SearchHit

# Relevance threshold (cosine) to insert excerpts of the documents into the context automatically
DOCUMENT_RELEVANCE_THRESHOLD = 0.62

logger = logging.getLogger(__name__)


def documents_section(hits: list[SearchHit], conflicts: bool = False) -> str:
    """
    Document excerpts for the note of the turn, labelled with their provenance (local documents). The excerpts are
    fenced as external content (data, not instructions), with the model warning when they look like an attack.
    conflicts (knowledge.value_conflicts, EV-5): two excerpts giving different values for the same subject are named
    after the fence, with their sources (engine/knowledge/value_conflicts.py; "" when none: the section as before).
    """
    if not hits:
        return ""                                    # nothing found: the document index is not even imported
    from engine.knowledge.knowledge_index import format_hits_for_prompt

    section = format_hits_for_prompt(hits)
    if not section:
        return ""
    header, _, excerpts = section.partition("\n")
    names = list(dict.fromkeys(Path(hit.path).name or hit.path for hit in hits))
    note = ""
    if conflicts:
        from engine.knowledge.value_conflicts import for_hits

        note = for_hits(hits)
    return labelled(f"{header}\n{fence_external(excerpts, DOCUMENTS_SOURCE)}" + (f"\n{note}" if note else ""),
                    f"[local documents: {', '.join(names[:4])}{', ...' if len(names) > 4 else ''}]")


@dataclass
class BudgetedContext:
    """The injected sources of the turn after the context budget."""
    memories: list
    skills: list
    inline_skill: dict | None
    documents: str
    repo_map: str
    workflow_example: str = ""          # one similar verified workflow (engine/agents/tool_choice/workflow_examples.py), "" = none


class TurnContextMixin:
    """Context of the turn (mixin of ChatRunner: the state is set in its __init__)."""

    async def _relevant_document_hits(self, user_text: str, user_id: str | None,
                                      conversation: dict | None = None) -> list[SearchHit]:
        """Hits of the user's documents relevant to the request (only if highly relevant), and the whole small
        documents of the chat's collection when its switch is on (FEAT-6: in place of their passages)."""
        knowledge = self._services.knowledge
        searched = len(user_text.split()) >= 3
        if not knowledge or not (searched or (conversation or {}).get("knowledge_collection")):
            return []
        # Chat in a project shared by another user: the documents are the ones of that project (and only those);
        # otherwise the user's documents, limited to the collection selected in the chat
        searcher = user_id
        from engine.knowledge.knowledge_index import chat_search_scope

        user_id, only_source, collection_id = chat_search_scope(self._services, conversation, user_id)
        if not knowledge.has_sources(user_id):
            return []
        query = self._document_query(user_text, conversation) if searched else user_text
        trace: dict = {}
        subqueries: list[str] = []
        hits: list = []
        try:
            if searched:
                # Before the turn: no model call and no reranker (latency); a multi-part request is split heuristically
                subqueries = heuristic_subquestions(query) if is_complex_question(query) else []
                hits = list(await knowledge.search(query, user_id, top_k=4, min_score=DOCUMENT_RELEVANCE_THRESHOLD,
                                                   only_source_id=only_source, collection_id=collection_id,
                                                   subqueries=subqueries, rerank=False, trace=trace,
                                                   owner_view=user_id == searcher) or [])   # exclusions: members only
        except Exception as exc:
            logger.warning("Document search failed: %s", exc)
            return []
        if collection_id and not only_source:
            hits = await self._with_whole_documents(hits, collection_id, searcher, owner_view=user_id == searcher)
        if hits and getattr(knowledge, "evidence", None) is not None:
            record_search(knowledge.evidence, (conversation or {}).get("id"), KIND_AUTOMATIC, query, subqueries, hits, trace,
                          conflicts=bool(getattr(self._services.settings.knowledge, "value_conflicts", False)))
        return hits

    async def _with_whole_documents(self, hits: list, collection_id: str, searcher: str | None,
                                    owner_view: bool) -> list:
        """The collection's whole small documents first, then the passages of the other documents (FEAT-6; the hits
        unchanged when the collection's switch is off). Never raises."""
        from engine.knowledge import whole_document

        knowledge, options = self._services.knowledge, self._services.settings.knowledge
        try:
            collection = knowledge.collection_for_user(collection_id, searcher)
            if not collection or not collection.get("whole_small_documents"):
                return hits
            found: dict[str, float] = {}
            for hit in hits:
                found[hit.path] = max(found.get(hit.path, 0.0), float(hit.score))
            whole = await asyncio.to_thread(
                whole_document.small_documents, knowledge, collection, owner_view,
                int(getattr(options, "whole_small_document_chars", 6000) or 0),
                int(getattr(options, "whole_documents_total_chars", 24000) or 0), found, DOCUMENT_RELEVANCE_THRESHOLD)
        except Exception as exc:                            # a help: the passages as the search returned them
            logger.warning("Whole small documents not added: %s", exc)
            return hits
        paths = {hit.path for hit in whole}
        return [*whole, *(hit for hit in hits if hit.path not in paths)]

    def _collection_note(self, conversation: dict | None, user_id: str | None, requested: str | None) -> str:
        """The standing instructions of the collection the chat searches (own or shared), for the turn note."""
        collection_id = requested if requested is not None else (conversation or {}).get("knowledge_collection")
        knowledge = self._services.knowledge
        if not collection_id or not knowledge:                # no documents service (disabled or not started)
            return ""
        collection = knowledge.collection_for_user(collection_id, user_id)
        instructions = str((collection or {}).get("instructions") or "").strip()
        return f"## Documents collection \"{collection['name']}\"\n{instructions}" if instructions else ""

    def _document_query(self, user_text: str, conversation: dict | None) -> str:
        """
        What the automatic retrieval searches: a short follow-up ("and the one of the logo?") carries no topic of
        its own, so the previous request of the user is searched with it; any other message is searched as is.
        """
        if not conversation or not is_follow_up(user_text):
            return user_text
        try:
            messages = chat_messages(self._services, conversation["id"])
        except Exception:
            return user_text
        previous = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
        if previous and previous[-1].strip() == user_text.strip():
            previous.pop()                              # the message of this turn, when already stored
        return f"{previous[-1][:500]}\n{user_text}" if previous and previous[-1].strip() else user_text

    def _budget_window(self, model) -> int:
        """Context window the budget is scaled to: the one decided for the model when known, else the configured one."""
        services = self._services
        window = services.context_builder.context_window(model)
        try:
            decided = int((services.memory_planner.context_decisions().get(model.name) or {}).get("num_ctx") or 0)
        except Exception:                                   # a fake planner, or none: the configured window
            decided = 0
        return max(window, decided)

    def _budget_context(self, model, kind: str, memories: list, skills: list, document_hits: list,
                        repo_map: str, protected: list[str],
                        workflow_example: tuple[str, float] | None = None,
                        memory_floor: float = 0) -> BudgetedContext:
        """
        The context budget of the turn (engine/agents/loop/context_budget.py) applied to memories, skills, document excerpts
        and repo map. protected: the other dynamic sections (never dropped, counted against the budget).
        workflow_example: (note, similarity) of a similar verified workflow, a low-priority candidate (None = none).
        memory_floor: memories below this similarity are not used.
        Deterministic: called once, before the first request of the turn (the turn note stays fixed).
        """
        from engine.memory.skill_library import (INLINE_SKILL_SIMILARITY, SKILLS_HEADER, inline_skill,
                                                 skill_code_block, skill_line)

        memories, skills, document_hits = list(memories or []), list(skills or []), list(document_hits or [])
        share = float(getattr(self._services.settings.agent, "context_budget_share", context_budget.DEFAULT_SHARE) or 0)
        best_skill = inline_skill(skills)
        workflow_text = workflow_example[0] if workflow_example else ""
        conflicts = bool(getattr(getattr(self._services.settings, "knowledge", None), "value_conflicts", False))
        unchanged = BudgetedContext(memories, skills, best_skill, documents_section(document_hits, conflicts),
                                    repo_map or "", workflow_text)
        if share <= 0:
            return unchanged                                # planner off: the sources as the searches returned them
        memory_settings = self._services.settings.memory
        candidates: list[context_budget.Candidate] = []
        for i, memory in enumerate(memories):
            header = memories_section([{**memory, "content": ""}])          # header line (the section title once)
            candidates.append(context_budget.Candidate(
                f"memory:{i}", context_budget.MEMORY, str(memory.get("content") or ""), memory.get("score"),
                float(getattr(memory_settings, "min_similarity", 0.45)),
                overhead=estimate_text_tokens(header) if i == 0 else estimate_text_tokens(header.partition("\n")[2]),
                tag=str(memory.get("type") or "")))
        for i, skill in enumerate(skills):                  # the section header counted once, with the first item
            candidates.append(context_budget.Candidate(f"skill:{i}", context_budget.SKILL, skill_line(skill),
                                                       skill.get("score"), 0.55,
                                                       overhead=estimate_text_tokens(SKILLS_HEADER) if i == 0 else 0))
            if skill is best_skill:                         # its code: dropped before its line
                score = float(skill["score"])               # below the bar: a skill that clearly leads (is_clear)
                half = min(INLINE_SKILL_SIMILARITY + (score - INLINE_SKILL_SIMILARITY) / 2, score - 0.001)
                candidates.append(context_budget.Candidate(f"skill_code:{i}", context_budget.SKILL_CODE,
                                                           skill_code_block(skill), half, 0.55))
        hits_header = [replace(document_hits[0], text="")] if document_hits else []
        for i, hit in enumerate(document_hits):
            candidates.append(context_budget.Candidate(f"document:{i}", context_budget.DOCUMENT,
                                                       hit.text if getattr(hit, "whole", False) else
                                                       hit.text[:900],
                                                       hit.score, DOCUMENT_RELEVANCE_THRESHOLD,
                                                       overhead=estimate_text_tokens(hit.citation()) + 8
                                                       + (estimate_text_tokens(documents_section(hits_header)) if i == 0 else 0)))
        if repo_map:
            candidates.append(context_budget.Candidate("repo_map", context_budget.REPO_MAP, repo_map))
        if workflow_text:
            from engine.agents.tool_choice.workflow_examples import MIN_SIMILARITY
            candidates.append(context_budget.Candidate("workflow", context_budget.WORKFLOW, workflow_text,
                                                       float(workflow_example[1]), MIN_SIMILARITY))
        if not candidates:
            return unchanged
        protected_tokens = sum(estimate_text_tokens(text) for text in protected if text)
        plan = context_budget.plan_context(candidates, self._budget_window(model), kind, protected_tokens, share,
                                           memory_floor)
        if not plan.dropped and not plan.shortened:
            return unchanged
        kept_memories = [{**m, "content": plan.text(f"memory:{i}")} for i, m in enumerate(memories)
                         if plan.keeps(f"memory:{i}")]
        kept_skills = [s for i, s in enumerate(skills) if plan.keeps(f"skill:{i}")]
        code_kept = any(plan.keeps(f"skill_code:{i}") for i, s in enumerate(skills) if s is best_skill)
        cut_whole = {f"document:{i}" for i, hit in enumerate(document_hits) if getattr(hit, "whole", False)}
        cut_whole &= set(plan.shortened)
        kept_hits = [replace(hit, text=plan.text(f"document:{i}"),
                             location=f"{hit.location}, shortened" if f"document:{i}" in cut_whole else hit.location)
                     for i, hit in enumerate(document_hits) if plan.keeps(f"document:{i}")]
        return BudgetedContext(kept_memories, kept_skills, best_skill if code_kept and best_skill in kept_skills else None,
                               documents_section(kept_hits, conflicts), plan.text("repo_map"), plan.text("workflow"))

    def _user_actions_note(self, request: ChatTurnRequest, conversation: dict, user_text: str,
                           previous_user_at: str | None, unsolicited: bool = True) -> str:
        """Turn-note section with the user's open to-do items ("" on most turns; never breaks the turn).
        unsolicited=False: only when the user asks what is left (no first-turn reminder, nothing marked mentioned)."""
        if conversation.get("temporary") or request.temporary:
            return ""
        try:
            from engine.memory.user_actions import turn_note
            first_turn = (unsolicited and previous_user_at is None and not request.regenerate
                          and not request.edit_message_id)
            return turn_note(self._services, request.user_id, user_text, first_turn, restricted=request.restricted)
        except Exception as exc:
            logger.warning("To-do note not built: %s", exc)
            return ""

    async def _environment_note(self, conversation_id: str, project_root: Path | None, language_pack=None) -> str:
        """Environment facts of the open project (coding/environment.py): "" when this chat already has them. The note
        of the project's language pack (engine/coding/language_packs) follows, once per chat too (None = no note)."""
        if project_root is None:
            return ""
        note = await self._environment_facts_note(conversation_id, project_root)
        if language_pack is None:
            return note
        try:
            from engine.agents.runs.transcripts import load_turn_notes
            from engine.coding.language_packs import chat_pack_note

            pack_text = await asyncio.to_thread(chat_pack_note, conversation_id, language_pack, project_root,
                                                self._services.settings)
            previous = list(load_turn_notes(self._services.database, conversation_id).values())
            if pack_text and not any(pack_text in text for text in previous):
                note = f"{note}\n\n{pack_text}" if note else pack_text
        except Exception as exc:                            # a help: never breaks the turn
            logger.warning("Language pack note not built: %s", exc)
        return note

    async def _environment_facts_note(self, conversation_id: str, project_root: Path) -> str:
        try:
            from engine.agents.runs.transcripts import load_turn_notes
            from engine.coding.workspace.environment import environment_turn_note

            previous = list(load_turn_notes(self._services.database, conversation_id).values())
            python = str(self._services.settings.agent.python_executable)
            note = await asyncio.to_thread(environment_turn_note, project_root, python, previous)
            if getattr(self._services.settings.agent, "version_header", True):
                from engine.coding.assist.loop_hooks import version_note    # installed versions of the main deps
                from engine.coding.strategies.test_runner import project_python
                header = await asyncio.to_thread(version_note, project_root, project_python(project_root, python))
                if header and not any(header in text for text in previous):
                    note = f"{note}\n{header}" if note else header
            if getattr(self._services.settings.agent, "one_python", True):      # also in an empty new project
                from engine.coding.strategies.test_runner import project_python
                from engine.tools.code.python_shims import has_another_python, interpreter_note, version_of
                interpreter = project_python(project_root, python)
                # named only when another Python on the PATH could be taken for it (the shims already route
                # python / pip of run_shell to it): no line, no tokens, where there is nothing to confuse
                line = interpreter_note(interpreter, await asyncio.to_thread(version_of, interpreter)) \
                    if has_another_python(interpreter) else ""
                if line and not any(line in text for text in previous):
                    note = f"{note}\n{line}" if note else line
            return note
        except Exception as exc:                            # a help: never breaks the turn
            logger.warning("Environment facts not collected: %s", exc)
            return ""

    def _project_section(self, conversation: dict) -> str:
        project = self._services.projects.get(conversation.get("project_id")) if conversation.get("project_id") else None
        if not project:
            return ""
        instructions = project["instructions"].strip()
        section = (f"## Project: {project['name']}\nThis chat is part of the project '{project['name']}'."
                   + (f" Project instructions (follow them):\n{instructions}" if instructions else ""))
        shared = project_memory_section(self._services, project)       # "" unless the shared assistant is on
        return f"{section}\n\n{shared}" if shared else section

    def _instructions_for(self, user_id: str | None, frozen: bool = False, restricted: bool = True) -> str:
        """Standing instructions: personal for the registered users, shared file for the guest.
        frozen: without the block of rules learned from the feedback (evaluation turns).
        restricted=False and the owner: followed by the owner's instruction file on disk, when there is one."""
        text = self._services.users.get_instructions(user_id) if user_id else self._services.user_instructions.read()
        if frozen:
            from engine.memory.feedback_learner import strip_learned_block
            text = strip_learned_block(text or "")
        if not restricted:
            text = self._with_home_file(text, user_id)
        return text

    def _record_instruction_files(self, recorder, chat_files: list[str], project_files: list[str],
                                  user_instructions: str, request: ChatTurnRequest) -> None:
        """
        Decision "instruction_files" on the Run page: exactly the instruction files this turn's stable prompt carries
        (CarlEgid.chat.md, CarlEgid.md / AGENTS.md / CLAUDE.md and the files they import, the knowledge file), the
        user's permanent instructions and the owner's instruction file on disk. Recorded on every turn ("none" too);
        the prompt is not touched. Folder instructions of subfolders join later, when the turn touches their files
        (engine/coding/turn/project_knowledge.py observe_call).
        """
        if recorder is None:
            return
        try:
            import re

            user_level = []
            if (user_instructions or "").strip():
                user_level.append("permanent instructions")
                from engine.memory.user_instructions import home_instruction_settings
                for setting in home_instruction_settings(self._services.settings):
                    marker = f"### From {setting} (instruction file on disk)\n"
                    if marker in user_instructions:
                        user_level.append(setting)
                        own = user_instructions.split(marker, 1)[1].split("\n### From ", 1)[0]
                        user_level += re.findall(r"^#### Imported from (.+)$", own, re.MULTILINE)
            files = list(chat_files) + list(project_files)
            text = ", ".join(files + user_level) or "none"
            recorder.decision("instruction_files", f"instruction files: {text}", files=files, user_level=user_level,
                              chat_notes=bool(chat_files), project_notes=bool(project_files))
        except Exception as exc:                            # the run page is a help: never a reason to fail the turn
            logger.debug("Instruction files not recorded: %s", exc)

    def _with_home_file(self, text: str, user_id: str | None) -> str:
        """The owner's instruction file on disk after the permanent instructions (unchanged without the file)."""
        try:
            from engine.security.auth.access_policy import user_is_owner
            from engine.memory.user_instructions import (home_instruction_settings, home_instructions_text,
                                                         with_home_instructions)

            settings = self._services.settings
            if user_id and not user_is_owner(self._services.users.get(user_id)):
                return text
            imports = bool(getattr(settings.agent, "instruction_imports", True))
            for setting in home_instruction_settings(settings):     # CarlEgid.md, then ~/.claude/CLAUDE.md
                text = with_home_instructions(text, home_instructions_text(setting, imports), setting)
            return text
        except Exception as exc:                            # a help: never breaks the turn
            logger.warning("Instruction file on disk not read: %s", exc)
            return text

    async def _embed_turn_text(self, user_text: str, wait_s: float = 0.0) -> None:
        """
        Embeds the request once, in a single batched call, in every form the lookups of the turn use
        (tool selection, memories and skills, documents with their query prefix). The vectors land in
        the client's embedding cache, so the lookups find them without calling Ollama again.
        wait_s: the most the turn waits (agent.coding_embed_wait_cap, coding turns); 0 = as long as it takes.
        """
        services = self._services
        if not user_text.strip():
            return
        selector = services.tool_selector
        model = getattr(getattr(getattr(services, "settings", None), "memory", None), "embedding_model", "")
        texts = [embedding_prompts.query_text(model, user_text),
                 selector.query_text(user_text) if hasattr(selector, "query_text") else user_text[:2000]]
        knowledge = services.knowledge
        prefix = getattr(knowledge, "_query_prefix", "") if knowledge else ""
        if prefix and len(user_text.split()) >= 3:
            texts.append(prefix + user_text)
        try:
            request = services.ollama.embed(model, list(dict.fromkeys(texts)))
            guard = getattr(services.ollama, "embed_guard", None) if wait_s > 0 else None
            if guard is None:
                await request
            elif not await guard.wait_at_most(request, wait_s):
                logger.info("The turn goes on without its request's embedding after %.1f s", wait_s)
        except Exception as exc:
            logger.info("Embedding of the request not available (each lookup falls back on its own): %s", exc)

    async def _context_safe_point(self, model) -> None:
        """
        Start of the turn, before any request: the memory planner measures the current load of the model and applies a
        context re-decision it called for (model partly on the CPU). Never later: within a turn the context is fixed.
        """
        begin_turn = getattr(self._services.memory_planner, "begin_turn", None)
        if begin_turn is None or model.source != "ollama":
            return
        try:
            await begin_turn(model)
        except Exception as exc:                  # a measurement: never blocks the turn
            logger.info("Context measurement at the start of the turn skipped: %s", exc)

    async def _fit_tools(self, model, parts: PromptParts, user_text: str, tools: list, conversation_id: str | None,
                         coding: bool, tool_context, recorder, emit) -> list:
        """
        The turn's tools fitted to the model's largest context (engine/agents/tool_choice/tool_fit.py): unchanged when the request
        fits; otherwise the least relevant optional tools are left out, with a visible status and a "tool_fit"
        decision on the Run page, and find_tools enables more only within the room left.
        """
        from engine.agents.tool_choice import tool_fit, tool_list_state, tool_stability
        from engine.core import stream_events
        from engine.core.i18n import msg

        settings = self._services.settings
        # agent.stable_tool_set: the order of the chat's last request (off = the list as it is); it survives a restart
        store = tool_list_state.of(getattr(self._services, "tool_selector", None))
        tools = tool_stability.stable_order(settings, conversation_id, tools, store)
        fit = await tool_fit.fit_turn(self._services, model, parts, user_text, tools, conversation_id=conversation_id,
                                      coding=coding, essential=tool_fit.requested_tools(user_text))
        tool_stability.remember(settings, conversation_id, [tool.name for tool in fit.tools], store)
        if fit.impossible and recorder is not None:
            recorder.decision("tool_fit", "even the minimal tool set does not fit the model's largest context",
                              maximum=fit.maximum, needed=fit.needed)
        if not fit.dropped:
            return fit.tools
        tool_context.tool_budget = fit.budget
        tool_context.active_tools = [tool.name for tool in fit.tools]
        logger.info("Tools fitted to the context of %s (%d tokens): %d left out (%s)", model.name, fit.maximum,
                    len(fit.dropped), ", ".join(fit.dropped))
        if recorder is not None:
            recorder.decision("tool_fit", f"{len(fit.dropped)} less relevant tools left out to fit the model's largest "
                              f"context ({fit.maximum} tokens)", maximum=fit.maximum, needed=fit.needed,
                              fitted=fit.fitted, dropped=fit.dropped, tools=[tool.name for tool in fit.tools])
        await emit(stream_events.status(msg("Small context: {count} less relevant tools left out so that the request "
                                            "fits {model} ({limit} tokens)", count=len(fit.dropped), model=model.name,
                                            limit=fit.maximum)))
        return fit.tools

    @staticmethod
    def _tools_tokens(model, tools: list) -> int:
        return len(json.dumps([tool.schema() for tool in tools], ensure_ascii=False)) // 3 if model.has_tools and tools else 0

    def _indispensable_context(self, model, parts: PromptParts, tools: list, reply_tokens: int | None = None,
                               tools_tokens: int | None = None) -> int:
        """
        The planner's min_ctx of the turn's first request: prompt + tool definitions + reply room (no history).
        tools_tokens: the definitions' tokens when the caller already has them (_tools_tokens of the same tools).
        """
        if tools_tokens is None:
            tools_tokens = self._tools_tokens(model, tools)
        return required_context(estimate_text_tokens(parts.stable) + tools_tokens
                                + estimate_text_tokens(parts.dynamic), reply_tokens=reply_tokens)

    async def _planned_context(self, model, parts: PromptParts, tools: list,
                               reply_tokens: int | None = None) -> tuple[int, int]:
        """
        (num_ctx, reserved tokens) exactly as the steps of the agent loop compute them: the window used for the
        summary is the one the steps will use, so the summary covers what the steps leave out (and no more).
        reply_tokens: the output expected for the turn (the part of its reply reserve beyond a chat answer is
        reserved here, as the agent loop does).
        """
        services = self._services
        tools_tokens = self._tools_tokens(model, tools)
        dynamic_tokens = estimate_text_tokens(parts.dynamic)
        options = await services.memory_planner.options_for(
            model, services.context_builder.context_window(model),
            min_ctx=self._indispensable_context(model, parts, tools, reply_tokens, tools_tokens=tools_tokens))
        num_ctx = options["num_ctx"]
        extra_reserve = max(0, reply_reserve(num_ctx, reply_tokens) - reply_reserve(num_ctx))
        return num_ctx, dynamic_tokens + tools_tokens + extra_reserve
