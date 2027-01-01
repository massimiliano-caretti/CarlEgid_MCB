"""ToolSelector: the core tools, the keyword and semantic extras, the sticky set per chat."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

import numpy as np

from engine.agents.tool_choice import embedding_cache, tool_search, tool_stability
from engine.llm.backends import embedding_prompts
from engine.llm.backends.ollama_client import OllamaClient
from engine.tools.framework.base import Tool
from engine.tools.framework.registry import ToolRegistry

from engine.agents.tool_choice.tool_selector.keywords import (
    KEYWORD_ONLY_TOOLS,
    OPTIONAL_KEYWORD_TOOLS,
    compiled,
    keyword_tool_names,
)
from engine.agents.tool_choice.tool_selector import coding_base as _coding_base
from engine.agents.tool_choice.tool_selector import displacement
from engine.agents.tool_choice.tool_selector import keywords as _keywords_module   # patched names: read at call time

logger = logging.getLogger("engine.agents.tool_choice.tool_selector")

CORE_TOOLS = (
    "find_tools", "load_instructions", "web_search", "fetch_webpage", "run_python", "python_session", "read_file", "list_directory",
    "write_file", "create_document", "generate_image", "analyze_image", "show_to_user", "delegate_task",
    "update_working_memory", "remember", "recall", "schedule_task", "search_documents",
)
# P2-9 (agent.lean_core_tools): rarely used base tools, sent only when a request's keywords ask for them; the loop keeps
# them callable by name (engine/agents/chat/turn_phases/loop_run.py, hidden tools)
LEAN_OUT = ("schedule_task", "remember", "create_document")
LEAN_CORE_TOOLS = tuple(name for name in CORE_TOOLS if name not in LEAN_OUT)


def core_tools() -> tuple[str, ...]:
    """The base tools of a chat turn: the lean set unless agent.lean_core_tools is off."""
    try:
        from engine.core.settings.loading import get_settings
        lean = getattr(get_settings().agent, "lean_core_tools", True)
    except Exception:
        lean = True
    return LEAN_CORE_TOOLS if lean else CORE_TOOLS


MAX_EXTRA_TOOLS = 6
QUERY_CHARS = 2000             # part of the request embedded for the semantic selection
MIN_SIMILARITY = 0.5
# Tools a chat's list may hold BEYOND the base set of its mode: above it the list starts again from scratch
# (relative to the base set: CODING_TOOLS alone is as long as an absolute limit would be)
MAX_STICKY_EXTRA = 14                # performance.sticky_extra_tools overrides it (item 5's A/B; the default the same)
# Per-chat lists (sticky tools, find_tools, edit format) kept for the most recent chats only
MAX_TRACKED_CHATS = 256
PER_CHAT_STATE = ("_sticky", "_enabled", "_edit_formats", "_edit_notes")
# Coding mode: ONLY these (the others stay reachable with find_tools). The tool definitions
# take many tokens (with qwen3-coder ~200-300 each): a lean list leaves room for the code.
# undo_changes is not in the base set: offered when the request asks to undo / revert (keywords.py), else reachable
# with find_tools. Measured 2026-11-22 (dual-9b-v2, arm A): both failed runs called it and wiped the model's own edits.
CODING_TOOLS = (
    "find_tools", "read_file", "edit_file", "multi_edit", "write_file", "search_code", "find_files", "file_outline",
    "code_navigation", "lookup_api", "editor_context", "run_tests", "run_python", "run_shell", "shell_session",
    "install_package", "git_status", "git_diff", "open_project", "try_candidates", "ask_user",
    "update_working_memory", "delegate_task", "web_search", "fetch_webpage", "list_directory", "update_todos",
    "explore", "replace_symbol",
)
MAX_EXTRA_TOOLS_CODING = 2
# Which extras a turn gets beyond the base set of its mode (agent.tool_extras, the request's tool_extras; I217 M0 e):
# full = the keyword and semantic extras (as before) | core = the base set alone (the rest only through find_tools)
EXTRAS_FULL, EXTRAS_CORE = "full", "core"
EXTRAS_MODES = (EXTRAS_FULL, EXTRAS_CORE)


def extras_mode(value: Any, default: str = EXTRAS_FULL) -> str:
    """A tool_extras value as one of EXTRAS_MODES (anything else = default)."""
    text = str(value or "").strip().lower()
    return text if text in EXTRAS_MODES else default


def precompile_keywords() -> int:
    """Every keyword pattern compiled ahead (about 190 ms of the CPU): called by the engine's warm-up in a thread,
    never at import (the start-up waited for it); compiled() still compiles one at its first use. The count."""
    for pattern, _ in _keywords_module.KEYWORD_TOOLS + OPTIONAL_KEYWORD_TOOLS:
        compiled(pattern)
    return len(_keywords_module.KEYWORD_TOOLS) + len(OPTIONAL_KEYWORD_TOOLS)


class ToolSelector:
    def __init__(self, registry: ToolRegistry, client: OllamaClient, embedding_model: str, cache_path: Path | None = None):
        self._registry = registry
        self._client = client
        self._model = embedding_model
        self._names: list[str] = []
        self._matrix: np.ndarray | None = None
        # Embeddings of the descriptions persisted on disk, keyed by hash of (model, text): computed once per change
        self._cache_path = cache_path
        self._persisted: dict[str, np.ndarray] | None = None
        self._embeddings_lock = asyncio.Lock()
        self._sticky: dict[str, list[str]] = {}      # chat -> list of offered tools (in order)
        self._enabled: dict[str, list[str]] = {}     # chat -> tools enabled with find_tools (kept across resets)
        # Where the two lists survive a restart (engine/agents/tool_choice/tool_list_state.py; None = memory only)
        self.state_store = None

    def query_text(self, request_text: str) -> str:
        """The text embedded for a request (embedded once per turn, shared through the cache; the model's query prompt)."""
        return embedding_prompts.query_text(self._model, request_text[:QUERY_CHARS])

    def _text_key(self, text: str) -> str:
        return hashlib.sha256(f"{self._model}\n{text}".encode("utf-8")).hexdigest()

    def _load_persisted(self) -> dict[str, np.ndarray]:
        if self._persisted is None:
            self._persisted = embedding_cache.load(self._cache_path)
        return self._persisted

    def _save_persisted(self, entries: dict[str, np.ndarray]) -> None:
        embedding_cache.save(self._cache_path, entries)

    async def warm_up(self) -> bool:
        """Computes (or loads from disk) the embeddings of the descriptions before the first turn. True when ready."""
        return (await self._tool_embeddings())[1] is not None

    async def _tool_embeddings(self) -> tuple[list[str], np.ndarray | None]:
        """Embeddings of the descriptions (recomputed if the list of tools changes, e.g. MCP servers)."""
        # Keyed by name AND description: a tool whose description changed (an MCP server reconnected with new text,
        # a settings variant) kept the vector of its old text (review 2026-10-29)
        signature = [(tool.name, tool.description) for tool in self._registry.all()]
        if signature == self.__dict__.get("_signature") and self._matrix is not None:
            return self._names, self._matrix
        async with self._embeddings_lock:
            tools = self._registry.all()
            names, signature = [tool.name for tool in tools], [(tool.name, tool.description) for tool in tools]
            if signature == self.__dict__.get("_signature") and self._matrix is not None:
                return self._names, self._matrix
            try:
                # the definitions of ~190 tools, their keys and the matrix off the loop (a 257 ms stall at warm-up,
                # log of 14 November)
                texts, keys = await asyncio.to_thread(self._texts_and_keys, tools)
                persisted = await asyncio.to_thread(self._load_persisted)
                missing = [i for i, key in enumerate(keys) if key not in persisted]
                for start in range(0, len(missing), 32):
                    batch = missing[start:start + 32]
                    vectors = await self._client.embed(self._model, [texts[i] for i in batch])
                    for index, vector in zip(batch, vectors):
                        persisted[keys[index]] = np.asarray(vector, dtype=np.float32)
                if missing:
                    current = {key: persisted[key] for key in keys}
                    self._persisted = current
                    await asyncio.to_thread(self._save_persisted, current)
                self._matrix = await asyncio.to_thread(self._normalised, [persisted[key] for key in keys])
                self._names, self._signature = names, signature
            except Exception as exc:
                logger.warning("Tool embeddings not available: %s", exc)
                return names, None
        return self._names, self._matrix

    async def _embeddings_soon(self) -> tuple[list[str], np.ndarray | None]:
        """
        _tool_embeddings() for a coding turn: ready as a rule, else waited for CODING_WAIT_S and left to finish behind
        the turn, which goes on with the base and keyword tools (find_tools reaches the others). After a start with new
        descriptions the ~240 texts take about 40 s on the CPU, and the first coding turn stood behind them for 17-21 s
        (7 of 7 engines, 2026-12-28) for at most two extra tools.
        """
        from engine.llm.backends.embed_guard import CODING_WAIT_S
        task = asyncio.ensure_future(self._tool_embeddings())      # never raises: a failure is (names, None)
        done, _ = await asyncio.wait({task}, timeout=CODING_WAIT_S)
        if done:
            return task.result()
        self._behind = task                                        # kept: a task nobody refers to may be collected
        logger.info("The coding turn goes on without the tool embeddings: still being computed")
        return [], None

    def _texts_and_keys(self, tools: list) -> tuple[list[str], list[str]]:
        texts = [f"{d.name.replace('_', ' ')}: {d.description}" for d in (tool.definition() for tool in tools)]
        return texts, [self._text_key(text) for text in texts]

    @staticmethod
    def _normalised(vectors: list) -> np.ndarray:
        matrix = np.vstack(vectors).astype(np.float32)
        return matrix / (np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9)

    def edit_format_for(self, conversation_id: str, decide: Callable[[], Any]) -> Any:
        """
        Edit format of the chat (engine/coding/assist/edit_format.py), decided at its first coding turn and kept for
        the chat (the tool list is sticky). Its note, when it has one, is handed out once (take_edit_note).
        """
        formats = self.__dict__.setdefault("_edit_formats", {})
        self._touch_chat(conversation_id)
        if conversation_id not in formats:
            formats[conversation_id] = decide()
            note = getattr(formats[conversation_id], "note", "")
            if note:
                self.__dict__.setdefault("_edit_notes", {})[conversation_id] = note
        return formats[conversation_id]

    def take_edit_note(self, conversation_id: str) -> str:
        """The note of the chat's edit format, the first time only ("" afterwards)."""
        return self.__dict__.setdefault("_edit_notes", {}).pop(conversation_id, "")

    async def select(self, request_text: str, computer_access: bool, conversation_id: str | None = None,
                     coding: bool = False, edit_format: Any = None, toolbox: Any = None,
                     compact_base: bool = False, large_project: bool = False, keyword_guard: bool = False,
                     extras: str = EXTRAS_FULL) -> list[Tool]:
        """
        Tools to offer to the model for this request (edit_format: the chat's edit tools in coding mode). toolbox
        (engine/agents/toolbox.ProjectPolicy): only its permitted tools are ranked, so the semantic extras are filled
        with tools the project allows (None: every tool, as before). compact_base, large_project, keyword_guard: the
        coding switches of coding_base.py (False: as before). extras "core": the base set of the mode alone, no
        keyword and no semantic extra and no embedding request (the CORE arm of the tool-count A/B); "full": as before.
        """
        coding_base = _coding_base.compact_base(CODING_TOOLS, large_project) if coding and compact_base else CODING_TOOLS
        if coding and edit_format is not None:
            from engine.coding.assist.edit_format import coding_tools
            coding_base = coding_tools(coding_base, edit_format)
        chosen: list[str] = list(coding_base if coding else core_tools())
        if extras_mode(extras) == EXTRAS_CORE:
            return await self._core_selection(request_text, chosen, computer_access, conversation_id, coding, toolbox)
        extra_limit = MAX_EXTRA_TOOLS_CODING if coding else MAX_EXTRA_TOOLS
        guarded = coding and keyword_guard
        lowered = _coding_base.without_identifiers(request_text) if guarded else request_text.lower()
        keyword_names = keyword_tool_names(lowered)
        optional = self.optional_keyword_tools(lowered)
        if guarded:
            allowed = [n for n in dict.fromkeys((*keyword_names, *optional)) if n not in chosen]
            allowed = set(allowed[:_coding_base.MAX_KEYWORD_EXTRAS]) | set(chosen)
            keyword_names = tuple(n for n in keyword_names if n in allowed)
            optional = [n for n in optional if n in allowed]
        chosen += [n for n in keyword_names if n not in chosen]
        chosen += [n for n in optional if n not in chosen]
        base_count, keyword_count = len(coding_base if coding else core_tools()), len(chosen)
        names, matrix = await (self._embeddings_soon() if coding else self._tool_embeddings())
        if matrix is not None and request_text.strip():
            try:
                vector = np.array((await self._client.embed(self._model, [self.query_text(request_text)]))[0], dtype=np.float32)
                vector /= np.linalg.norm(vector) + 1e-9
                scores = matrix @ vector
                extras = [names[i] for i in np.argsort(-scores) if scores[i] >= MIN_SIMILARITY and names[i] not in chosen
                          and names[i] not in KEYWORD_ONLY_TOOLS and not self._keyword_only(names[i])]
                if toolbox is not None:
                    extras = [n for n in extras if self._registry.get(n) is not None and toolbox.permits(self._registry.get(n))]
                chosen += extras[:extra_limit]
            except Exception as exc:
                logger.warning("Semantic selection of the tools failed: %s", exc)
        # Where each tool comes from (engine/agents/strategy/turn_classification.py; read with provenance(), never sent anywhere)
        sources = {name: "base" if index < base_count else "keyword" if index < keyword_count else "semantic"
                   for index, name in enumerate(chosen)}
        # MCP tools doing the same job as a built-in or as another connector's (engine/integrations/mcp_duplicates.py):
        # the request's list ranked, the chat's sticky list kept as it is (rank=False)
        permits = None if toolbox is None else (lambda tool: toolbox.permits(tool))
        replaced: dict[str, str] = {}
        chosen = self._duplicates(chosen, computer_access, True, permits, replaced)
        sources.update({new: sources.get(old, "semantic") for new, old in replaced.items() if new not in sources})
        if conversation_id:
            essential = self._essential_tools(lowered, coding, coding_base, keyword_names) | set(optional)
            chosen = self._sticky_selection(conversation_id, chosen,
                                            essential=set(self._duplicates(sorted(essential), computer_access, True, permits)),
                                            base_size=len(coding_base if coding else core_tools()))
            chosen = self._duplicates(chosen, computer_access, False, permits)
            self.__dict__.setdefault("_provenance", {})[conversation_id] = {
                name: sources.get(name, "sticky") for name in chosen}
        selected = self._registry.select(chosen, computer_access=computer_access)
        selected = selected if toolbox is None else toolbox.filter(selected)
        # a tool that takes the job displaces its rivals (an artifact by name: no file-making tool; a 3D video:
        # no AI video generator), on the final list so a rule's taker is really offered (displacement.py)
        return displacement.without_displaced(selected, lowered, coding)

    async def _core_selection(self, request_text: str, base: list[str], computer_access: bool,
                              conversation_id: str | None, coding: bool, toolbox: Any) -> list[Tool]:
        """select() with extras "core": the base set of the mode, kept sticky per chat like any selection."""
        chosen = list(base)
        if conversation_id:
            chosen = self._sticky_selection(conversation_id, chosen, essential=set(base), base_size=len(base))
            self.__dict__.setdefault("_provenance", {})[conversation_id] = {
                name: "base" if name in base else "sticky" for name in chosen}
        selected = self._registry.select(chosen, computer_access=computer_access)
        selected = selected if toolbox is None else toolbox.filter(selected)
        return displacement.without_displaced(selected, request_text.lower(), coding)

    def _duplicates(self, names: list[str], computer_access: bool, rank: bool, permits=None,
                    replaced: dict | None = None, present=()) -> list[str]:
        """names with the built-in vs MCP and connector-vs-connector switches applied (as given when none applies)."""
        try:
            from engine.integrations.mcp_duplicates import resolve
            return resolve(names, self._registry, computer_access=computer_access, rank=rank, permits=permits,
                           present=present, replaced=replaced)
        except Exception as exc:                       # a guard: the list as it was, never a failed turn
            logger.warning("MCP duplicate choice skipped: %s", exc)
            return names

    def provenance(self, conversation_id: str | None) -> dict[str, str]:
        """{tool: base | keyword | semantic | sticky} of the chat's last selection ({} when unknown)."""
        return dict(self.__dict__.get("_provenance", {}).get(conversation_id or "", {}))

    def _sticky_selection(self, conversation_id: str, chosen: list[str], essential: set[str] | None = None,
                          base_size: int | None = None) -> list[str]:
        """
        Reuses the list already offered in this chat so as not to invalidate the cache: the tool definitions
        sit at the beginning of the prompt, any change makes the backend evaluate the whole chat again.
        The list changes only when an ESSENTIAL tool is missing (base set of the mode, keyword match;
        essential=None: every chosen tool counts): then the new ones are appended, together with the
        semantic suggestions, which alone would not be worth a change (find_tools covers them).
        """
        self._touch_chat(conversation_id)
        self._restore(conversation_id)
        previous = self._sticky.get(conversation_id, [])
        missing = [name for name in chosen if name not in previous]
        if previous and not any(essential is None or name in essential for name in missing):
            return previous
        merged = previous + missing
        limit = (len(CORE_TOOLS) if base_size is None else base_size) + tool_stability.sticky_extra(MAX_STICKY_EXTRA)
        if len(merged) > limit:
            # Start again from this request's tools, keeping the ones the model enabled with find_tools
            merged = chosen + [name for name in self._enabled.get(conversation_id, []) if name not in chosen]
        self._sticky[conversation_id] = merged
        self._persist(conversation_id)
        return merged

    def _restore(self, conversation_id: str) -> None:
        """The chat's lists as saved before a restart, the first time it is seen in this run (tool_list_state.py)."""
        store = getattr(self, "state_store", None)
        if store is None or conversation_id in self._sticky:
            return
        from engine.agents.tool_choice import tool_list_state
        saved = tool_list_state.load(store, conversation_id)
        if saved.get("sticky"):
            self._sticky[conversation_id] = list(saved["sticky"])
        if saved.get("enabled"):
            self._enabled.setdefault(conversation_id, list(saved["enabled"]))

    def _persist(self, conversation_id: str) -> None:
        store = getattr(self, "state_store", None)
        if store is not None:
            from engine.agents.tool_choice import tool_list_state
            tool_list_state.save(store, conversation_id, sticky=self._sticky.get(conversation_id, []),
                                 enabled=self._enabled.get(conversation_id, []))

    def _touch_chat(self, conversation_id: str) -> None:
        """Most recent chat last; beyond MAX_TRACKED_CHATS the state of the least recent chat is dropped."""
        order = self.__dict__.setdefault("_chat_order", OrderedDict())
        order[conversation_id] = None
        order.move_to_end(conversation_id)
        while len(order) > MAX_TRACKED_CHATS:
            dropped, _ = order.popitem(last=False)
            for name in (*PER_CHAT_STATE, "_provenance"):        # _provenance: the last selection's sources
                self.__dict__.get(name, {}).pop(dropped, None)

    def add_keyword_tools(self, pattern: str, names: tuple[str, ...]) -> None:
        """
        Keyword-only tools added at run time (the main-loop tools of the domain agents, engine/domains/framework/registry.py):
        offered like OPTIONAL_KEYWORD_TOOLS, only while registered. Adding the same entry again changes nothing.
        """
        added = self.__dict__.setdefault("_added_keyword_tools", [])
        entry = (pattern, tuple(names))
        if pattern and names and entry not in added:
            added.append(entry)

    def _keyword_only(self, name: str) -> bool:
        tool = self._registry.get(name)
        return bool(getattr(tool, "keyword_only", False)) if tool is not None else False

    def optional_keyword_tools(self, lowered_text: str) -> list[str]:
        """
        Matches of OPTIONAL_KEYWORD_TOOLS and of the keyword tools added at run time whose tools are registered now
        ([] while their setting is off). lowered_text: the request, lower-cased.
        """
        found: list[str] = []
        for pattern, tool_names in [*OPTIONAL_KEYWORD_TOOLS, *self.__dict__.get("_added_keyword_tools", [])]:
            if compiled(pattern).search(lowered_text):
                found += [n for n in tool_names if n not in found and self._registry.get(n) is not None]
        return found

    _optional_keyword_tools = optional_keyword_tools          # former name (the agents' tests use it)

    @staticmethod
    def _essential_tools(lowered_text: str, coding: bool, coding_base: tuple[str, ...] = CODING_TOOLS,
                         keyword_names: tuple[str, ...] | None = None) -> set[str]:
        """Tools that must be offered for this request: the base set of the mode and the keyword matches."""
        names = keyword_tool_names(lowered_text) if keyword_names is None else keyword_names
        return set(coding_base if coding else core_tools()) | set(names)

    def remember_enabled(self, conversation_id: str, names: list[str]) -> None:
        """Tools enabled halfway through the work with find_tools: they stay offered in the following turns."""
        self._touch_chat(conversation_id)
        self._restore(conversation_id)
        current = self._sticky.setdefault(conversation_id, [])
        current += [name for name in names if name not in current]
        enabled = self._enabled.setdefault(conversation_id, [])
        enabled += [name for name in names if name not in enabled]
        self._persist(conversation_id)

    async def relevance(self, request_text: str, names: list[str]) -> dict[str, float]:
        """
        Similarity of each named tool's description to the request (the cached embeddings; the request's vector is the
        one the turn already embedded). {} without embeddings. Used to drop the least relevant tools of a turn that
        does not fit a small-context model (engine/agents/tool_choice/tool_fit.py).
        """
        known, matrix = await self._tool_embeddings()
        if matrix is None or not request_text.strip():
            return {}
        vector = np.array((await self._client.embed(self._model, [self.query_text(request_text)]))[0], dtype=np.float32)
        vector /= np.linalg.norm(vector) + 1e-9
        index = {name: position for position, name in enumerate(known)}
        return {name: float(matrix[index[name]] @ vector) for name in names if name in index}

    async def search(self, query: str, computer_access: bool, exclude: set[str]) -> list[Tool]:
        """find_tools: BM25, the request patterns and the embeddings, fused (engine/agents/tool_choice/tool_search.py)."""
        allowed = {t.name: t for t in self._registry.select(computer_access=computer_access) if t.name not in exclude}
        tools = [(d.name, d.description) for d in (tool.definition() for tool in self._registry.all())]
        if getattr(self, "_lexical", (None,))[0] != tools:
            self._lexical = (tools, tool_search.LexicalIndex(tools))
        try:
            similarity = await self.relevance(query, list(allowed)) if allowed and query.strip() else {}
        except Exception:                               # the embedding model is not there: the lexical rankings alone
            similarity = {}
        names = tool_search.search(self._lexical[1], query, allowed, keyword_tool_names(query.lower()), similarity)
        # the active tools (exclude) count as offered: a job one connector already does in this turn is not offered
        # again through another connector's copy (the slower one, ranked among the results alone)
        names = self._duplicates(names, computer_access, True, lambda tool: tool.name in allowed or tool.name in exclude,
                                 present=exclude)
        return [allowed[name] for name in names if name in allowed]
