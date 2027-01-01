"""VirtualContext: the session archive of a chat, its recall and the view the context builder reads (SessionView)."""

from __future__ import annotations

import asyncio
import json
import os
from array import array
from collections import OrderedDict

from engine.core.service_views import ChatModels
from engine.agents.virtual_context.archive import SessionArchive, estimate_tokens
from engine.agents.virtual_context.index import IndexCache
from engine.agents.virtual_context.situation_words import PAST_RE
from engine.agents.virtual_context.retrieval import (
    Hit, extract_references, hybrid_rank, normalized, present_in, query_tokens,
)
from engine.agents.virtual_context.common import (  # noqa: F401
    EMBED_TIMEOUT_S,
    FALLBACK_MAX_WORDS,
    FILE_READ_TOOLS,
    INDEX_HEADER,
    MAX_EMBED_BATCHES_PER_RUN,
    MAX_MATCHED_WORDS,
    MAX_TRACKED_CHATS,
    MIN_MATCHED_WORDS,
    NOTE_KINDS,
    PLACEHOLDER_CACHE,
    PLAIN_MIN_COVERAGE,
    PREVIEW_CHARS,
    QUERY_EMBED_TIMEOUT_S,
    RARE_WORD_SHARE,
    RECALL_NOTE_PREFIX,
    RECALL_TOOL,
    RECALL_TOOL_MAX_SHARE,
    VirtualContextConfig,
    _DEFAULT_CONFIG,
    _fmt_tokens,
    _never_raises,
    _position,
    config_of,
    describe_item,
    excerpt,
    format_hits,
    format_recall_note,
    logger,
    plain_relevance,
)



def of(services: ChatModels) -> "VirtualContext | None":
    """The virtual context of the engine (created on first use); None when disabled or without a database."""
    existing = getattr(services, "virtual_context", None)
    if isinstance(existing, VirtualContext):
        return existing if existing.config.enabled else None
    if existing is False or getattr(services, "database", None) is None:
        return None
    instance = VirtualContext(services)
    try:
        setattr(services, "virtual_context", instance)
    except Exception:                                  # frozen / slotted services object: no virtual context
        return None
    return instance if instance.config.enabled else None


def prepare(services: ChatModels) -> None:
    """At start-up, in a thread: the archive's tables made or checked (0.3 s in the first message otherwise)."""
    context = of(services)
    if context is not None:
        context.archive.ready()


class VirtualContext:
    def __init__(self, services: ChatModels):
        self._services = services
        self.archive = SessionArchive(services.database)
        self.indexes = IndexCache()
        self._steps: "OrderedDict[str, int]" = OrderedDict()            # chat -> step boundaries seen (cooldown clock)
        self._recalled: "OrderedDict[str, dict[int, int]]" = OrderedDict()   # chat -> chunk id -> step when recalled
        self._embedding_tasks: dict[str, asyncio.Task] = {}
        self.placeholders: "OrderedDict[tuple, str]" = OrderedDict()   # rendered at every step: computed once
        self._embedding_disabled = False
        self._generation = self._database_generation()       # database generation the caches above describe

    def _database_generation(self) -> int:
        return int(getattr(getattr(self.archive, "_db", None), "generation", 0) or 0)

    def _follow_database(self) -> None:
        """The database was restored from a backup: indexes, placeholders and recall clocks describe the old one."""
        generation = self._database_generation()
        if generation == self._generation:
            return
        self._generation = generation
        self.indexes = IndexCache()
        self.placeholders.clear()
        self._steps.clear()
        self._recalled.clear()

    @staticmethod
    def _touch(mapping: OrderedDict, conversation_id: str) -> None:
        """Most recent chat last; beyond MAX_TRACKED_CHATS the least recent one is dropped."""
        mapping.move_to_end(conversation_id)
        while len(mapping) > MAX_TRACKED_CHATS:
            mapping.popitem(last=False)

    @property
    def config(self):
        """Read at every use: a change of the settings applies to the next step."""
        return config_of(getattr(self._services, "settings", None))

    # ------------------------------------------------------------------ #
    # Window side
    # ------------------------------------------------------------------ #

    def view(self, conversation_id: str, history: list[dict]) -> "SessionView":
        self._follow_database()
        return SessionView(self, conversation_id, history)

    def indicator(self, conversation_id: str) -> dict:
        """Archived items and tokens of a chat (compact UI indicator)."""
        try:
            items, tokens = self.archive.stats(conversation_id)
        except Exception:
            return {}
        return {"archived_items": items, "archived_tokens": tokens} if items else {}

    # ------------------------------------------------------------------ #
    # Search
    # ------------------------------------------------------------------ #

    async def search(self, conversation_id: str, query: str, top_k: int = 5, item_number: int | None = None,
                     must_contain: list[str] | None = None, min_words: int = 0, rare_only: bool = False) -> list[Hit]:
        """
        Best chunks for a query (hybrid BM25 + embeddings). item_number: only chunks of that item;
        must_contain: keep only chunks containing at least one of these strings (literal match);
        min_words: keep only chunks matching at least this many distinct query words (rare_only: only the words in
        few chunks count, and all of them are needed up to MAX_MATCHED_WORDS).
        """
        self._follow_database()
        index, meta = await asyncio.to_thread(self.indexes.get, conversation_id, self.archive)
        tokens = query_tokens(query)
        if rare_only:
            limit = max(2, int(RARE_WORD_SHARE * len(index.ids)))
            tokens = [t for t in tokens if 0 < index.df.get(t, 0) <= limit and len(t) > 3]
            min_words = max(min_words, min(MAX_MATCHED_WORDS, len(set(tokens)))) if min_words else 0
        ranked = index.search(tokens, top_k=max(top_k * 8, 40))
        if item_number is not None:
            ranked = [(cid, s) for cid, s in ranked if meta[cid]["number"] == item_number]
        if must_contain:
            ranked = [(cid, s) for cid, s in ranked if any(ref in meta[cid]["text"] for ref in must_contain)]
        if min_words:
            words = set(tokens)
            ranked = [(cid, s) for cid, s in ranked if len(words & index.terms_of(cid, meta[cid])) >= min_words]
        if not ranked:
            return []
        embedded, vector = {}, None
        if self.config.embeddings and not self._embedding_disabled:
            embedded = self.archive.embeddings([cid for cid, _ in ranked])
            if embedded:
                vector = await self._embed_query(query)
        hits = []
        for chunk_id, score in hybrid_rank(ranked, embedded, vector)[:top_k]:
            chunk = meta[chunk_id]
            hits.append(Hit(chunk_id=chunk_id, number=int(chunk["number"]), score=round(score, 4), text=chunk["text"],
                            label=chunk.get("label") or "", tool_name=chunk.get("tool_name"), path=chunk.get("path"),
                            turn=chunk.get("turn"), step=chunk.get("step"),
                            matched=[ref for ref in (must_contain or []) if ref in chunk["text"]]))
        return hits

    def mark_recalled(self, conversation_id: str, chunk_ids: list[int]) -> None:
        step = self._steps.get(conversation_id, 0)
        recalled = self._recalled.setdefault(conversation_id, {})
        cooldown = self.config.auto_recall_cooldown_steps
        for chunk_id in [c for c, last in recalled.items() if step - last >= cooldown]:
            del recalled[chunk_id]                          # cooled down: no longer needed
        for chunk_id in chunk_ids:
            recalled[chunk_id] = step
        self._touch(self._recalled, conversation_id)

    def _cooling(self, conversation_id: str, chunk_id: int) -> bool:
        last = self._recalled.get(conversation_id, {}).get(chunk_id)
        # 0 <= ...: a clock dropped (least recent chats) or reset starts again from 0, it never cools a chunk forever
        return last is not None and 0 <= self._steps.get(conversation_id, 0) - last < self.config.auto_recall_cooldown_steps

    async def auto_recall(self, conversation_id: str, recent_text: str, window_text: str, budget_tokens: int,
                          turn_start: bool = False) -> str | None:
        """
        Step boundary: chunks of the archive about what the latest content refers to and the window no longer
        shows, as the text of a step note (None = nothing worth recalling). Never raises.
        """
        if not (self.config.enabled and self.config.auto_recall) or budget_tokens < 60:
            return None
        self._follow_database()
        self._steps[conversation_id] = self._steps.get(conversation_id, 0) + 1
        self._touch(self._steps, conversation_id)
        try:
            return await self._auto_recall(conversation_id, recent_text, window_text, budget_tokens, turn_start)
        except Exception as exc:
            logger.warning("Virtual context: automatic recall failed: %s", exc)
            return None

    async def _auto_recall(self, conversation_id, recent_text, window_text, budget_tokens, turn_start):
        if not recent_text.strip():
            return None
        index, _ = await asyncio.to_thread(self.indexes.get, conversation_id, self.archive)
        if not index.ids:
            return None
        window = normalized(window_text)
        recent = normalized(recent_text)
        references = extract_references(recent_text)
        # No longer in the window: the reference appears only in the latest content, nowhere before it
        missing = [ref for ref in references if window.count(ref) <= recent.count(ref)]
        hits: list[Hit] = []
        if missing:
            hits = await self.search(conversation_id, " ".join(missing), top_k=12, must_contain=missing)
        elif turn_start and not references and len(recent_text.split()) <= FALLBACK_MAX_WORDS \
                and PAST_RE.search(recent_text):
            # A short request in plain words that points back ("what was the retry value we set?"): only chunks sharing
            # several words that are RARE in the archive (common words of long pasted texts match everything) and most
            # of what it asks. Without the pointer the items were noise and were answered (replay of 194 traced turns: a
            # greeting or a short everyday question brought back old answers)
            hits = await self.search(conversation_id, recent_text, top_k=8, min_words=MIN_MATCHED_WORDS, rare_only=True)
            hits = [hit for hit in hits if plain_relevance(recent_text, hit.text) >= PLAIN_MIN_COVERAGE]
        chosen, used = [], 0
        for hit in hits:
            if len(chosen) >= self.config.auto_recall_max_chunks:
                break
            if self._cooling(conversation_id, hit.chunk_id) or present_in(window, hit.text):
                continue
            item = self.archive.item(conversation_id, hit.number)
            if item is not None and item.kind in NOTE_KINDS:
                continue
            cost = estimate_tokens(hit.text) + 30
            if used + cost > budget_tokens:
                continue
            chosen.append(hit)
            used += cost
        if not chosen:
            return None
        self.mark_recalled(conversation_id, [hit.chunk_id for hit in chosen])
        return format_recall_note(self.archive, conversation_id, chosen)

    # ------------------------------------------------------------------ #
    # Embeddings (deferred, batched, never evicting the loaded model)
    # ------------------------------------------------------------------ #

    def _embedding_client(self):
        client = getattr(self._services, "ollama", None)
        return client if client is not None and hasattr(client, "embed") else None

    def _embedding_model(self) -> str:
        memory = getattr(getattr(self._services, "settings", None), "memory", None)
        return str(getattr(memory, "embedding_model", "") or "")

    async def _may_embed(self) -> bool:
        if not self.config.embeddings or self._embedding_disabled or os.environ.get("CARLEGID_VC_NO_EMBED"):
            return False
        if self._embedding_client() is None or not self._embedding_model():
            return False
        residency = getattr(self._services, "residency", None)
        if residency is None:
            return True
        try:
            return await residency.fits_alongside(self._embedding_model())
        except Exception:
            return False

    async def _embed_query(self, query: str) -> list[float] | None:
        if not await self._may_embed():
            return None
        try:
            vectors = await asyncio.wait_for(self._embedding_client().embed(self._embedding_model(), [query[:2000]]),
                                             QUERY_EMBED_TIMEOUT_S)
            return list(vectors[0]) if vectors else None
        except Exception as exc:
            logger.debug("Virtual context: query embedding failed: %s", exc)
            return None

    def schedule_embeddings(self, conversation_id: str) -> None:
        """Embeds the new chunks in the background (no-op when a run is active or embeddings are off)."""
        if not self.config.embeddings or self._embedding_disabled:
            return
        running = self._embedding_tasks.get(conversation_id)
        if running is not None and not running.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        for finished in [cid for cid, task in self._embedding_tasks.items() if task.done()]:
            del self._embedding_tasks[finished]               # only the running ones are kept
        self._embedding_tasks[conversation_id] = loop.create_task(self.embed_pending(conversation_id))

    async def embed_pending(self, conversation_id: str) -> int:
        """
        Embeds chunks without embedding, a few batches at a time. Returns how many were embedded. Its two database
        steps run in a thread (L2.2: the lookup of the chunks left, a scan of a long chat's archive, held the event
        loop 30-80 ms at a time while a turn ran).
        """
        done = 0
        try:
            for _ in range(MAX_EMBED_BATCHES_PER_RUN):
                chunks = await asyncio.to_thread(self.archive.chunks_without_embedding, conversation_id,
                                                 max(1, int(self.config.embed_batch)))
                if not chunks or not await self._may_embed():
                    break                                  # nothing to do, or it would evict: retried later
                texts = [f"{c['label']}\n{c['text']}"[:2000] for c in chunks]
                vectors = await asyncio.wait_for(self._embedding_client().embed(self._embedding_model(), texts),
                                                 EMBED_TIMEOUT_S)
                if not vectors or len(vectors) != len(chunks):
                    break
                await asyncio.to_thread(self.archive.save_embeddings,
                                        [(c["id"], array("f", v).tobytes()) for c, v in zip(chunks, vectors)])
                done += len(chunks)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Virtual context: embeddings deferred: %s", exc)
        return done


class SessionView:
    """
    WindowArchive of one chat for one build (engine/llm/context/context_builder/): placeholders with archive handles,
    file keys of the working set, archiving of what a compaction drops, the session index.
    Every decision is a pure function of the stored history and of the archive (same input, same text).
    """

    def __init__(self, vc: VirtualContext, conversation_id: str, history: list[dict]):
        self._vc = vc
        self._archive = vc.archive
        self._cid = conversation_id
        self._history = history
        self._positions: dict | None = None
        self._calls: dict | None = None
        self.added = False
        self.file_working_set = vc.config.file_working_set
        self.index_max_lines = max(2, int(vc.config.index_max_lines))

    def _scan(self) -> None:
        if self._positions is not None:
            return
        positions, calls = {}, {}
        turn = step = 0
        for stored in self._history:
            role = stored.get("role")
            if role == "user" and not stored.get("step_note"):
                turn, step = turn + 1, 0
            elif role == "assistant":
                step += 1
                for call in stored.get("tool_calls") or []:
                    if call.get("id"):
                        calls[call["id"]] = (call.get("name"), call.get("arguments") or {})
            positions[stored.get("seq")] = (turn or None, step or None)
        self._positions, self._calls = positions, calls

    def _call_of(self, stored: dict) -> tuple[str | None, dict]:
        self._scan()
        return self._calls.get(stored.get("tool_call_id"), (stored.get("tool_name"), {}))

    def _archive_message(self, stored: dict, reason: str) -> int | None:
        if not stored.get("id"):
            return None
        self._scan()
        turn, step = self._positions.get(stored.get("seq"), (None, None))
        role = stored.get("role")
        if stored.get("step_note"):
            if str(stored.get("content") or "").startswith(RECALL_NOTE_PREFIX):
                return None                                    # a copy of archived chunks
            kind, text = "step_note", stored.get("content") or ""
            # Tied to the message it follows, so deleting that message (edit/regenerate) deletes it too: with no
            # message the note outlived its branch and the recall brought it back (review 2026-10-29)
            return self._add(stored["id"], kind, reason, text, self._note_parent(stored), turn, step, stored.get("seq"))
        if role == "tool":
            name, arguments = self._call_of(stored)
            name = stored.get("tool_name") or name
            path = (arguments.get("path") or arguments.get("target") or arguments.get("file")) \
                if isinstance(arguments, dict) else None
            return self._add(stored["id"], "tool", reason, stored.get("content") or "", stored["id"], turn, step,
                             stored.get("seq"), tool_name=name, path=str(path) if path else None,
                             arguments=arguments if isinstance(arguments, dict) else None,
                             searchable=name != RECALL_TOOL)
        if role == "assistant":
            text = stored.get("content") or ""
            calls = stored.get("tool_calls") or []
            if calls:
                text = (text + "\n" + "\n".join(
                    f"[called {c.get('name')} {json.dumps(c.get('arguments') or {}, ensure_ascii=False)[:300]}]"
                    for c in calls)).strip()
            return self._add(stored["id"], "assistant", reason, text, stored["id"], turn, step, stored.get("seq"))
        if role == "user":
            return self._add(stored["id"], "user", reason, stored.get("content") or "", stored["id"], turn, step,
                             stored.get("seq"))
        return None

    def _note_parent(self, note: dict) -> str | None:
        """The id of the stored message a step note follows (the last non-note before it in the history)."""
        parent = None
        for stored in self._history:
            if stored is note or stored.get("id") == note.get("id"):
                return parent
            if not stored.get("step_note"):
                parent = stored.get("id")
        return None

    def _add(self, key, kind, reason, text, message_id, turn, step, seq, **extra) -> int | None:
        before = self._archive.number_of(self._cid, key)
        if before is not None:
            return before
        number = self._archive.add(self._cid, key, kind=kind, reason=reason, text=text,
                                   message_id=message_id if message_id and not str(message_id).startswith("step-note-") else None,
                                   turn=turn, step=step, seq=seq, **extra)
        if number is not None:
            self.added = True
        return number

    # --- WindowArchive protocol --------------------------------------------------------------------

    @_never_raises(None)
    def placeholder(self, stored: dict, reason: str) -> str | None:
        """Handle that replaces a long tool output in the window (None = the plain placeholder)."""
        cache_key = (self._cid, stored.get("id"), reason)
        cached = self._vc.placeholders.get(cache_key)
        if cached is not None:
            return cached
        number = self._archive_message(stored, reason)
        if number is None:
            return None
        item = self._archive.item(self._cid, number)
        if item is None:
            return None
        content = stored.get("content") or ""
        if reason == "superseded":
            text = (f"[Older copy of {item.path or 'the file'} ({item.tool_name}{_position(item)}, "
                    f"{_fmt_tokens(item.tokens)} tokens) omitted: the file was read again later. "
                    f"recall_context(id={number}) shows this copy.]")
        else:
            preview = " ".join(content[:PREVIEW_CHARS].split())
            what = f"{item.tool_name or 'tool'}{' ' + item.path if item.path else ''}"
            text = (f"[Output of {what}{_position(item)} already used and omitted ({_fmt_tokens(item.tokens)} tokens): "
                    f"recall_context(id={number}) shows it again. Start: {preview}...]")
        if stored.get("id"):
            self._vc.placeholders[cache_key] = text
            while len(self._vc.placeholders) > PLACEHOLDER_CACHE:
                self._vc.placeholders.popitem(last=False)
        return text

    @_never_raises(None)
    def file_key(self, stored: dict) -> str | None:
        """Same key = same file read the same way (a later read supersedes the earlier copies)."""
        if not self.file_working_set or stored.get("role") != "tool" or stored.get("tool_ok") is False:
            return None
        name, arguments = self._call_of(stored)
        if (stored.get("tool_name") or name) not in FILE_READ_TOOLS or not isinstance(arguments, dict):
            return None
        path = arguments.get("path")
        if not path:
            return None
        return "|".join([os.path.normpath(str(path)), str(arguments.get("start_line") or 1),
                         str(arguments.get("max_lines") or ""), str(arguments.get("byte_offset") or 0)])

    @_never_raises(None)
    def archive_notes(self, notes: list[dict]) -> None:
        """Step notes / turn notes dropped at a compaction (the messages they belong to stay)."""
        for stored in notes:
            if stored.get("step_note"):
                self._archive_message(stored, "note_dropped")
            elif stored.get("turn_note"):
                self._scan()
                turn, step = self._positions.get(stored.get("seq"), (None, None))
                self._add(f"turn-note-{stored['id']}", "turn_note", "note_dropped", stored["turn_note"],
                          stored.get("id"), turn, None, stored.get("seq"))

    @_never_raises(None)
    def archive_trimmed(self, dropped: list[dict]) -> None:
        """Messages a block trim moved out of the window: archived, and one line in the session index."""
        last_block = self._archive.last_block_seq(self._cid)
        fresh = [s for s in dropped if s.get("seq") is not None and s["seq"] > last_block]
        numbers = []
        for stored in fresh:
            number = self._archive_message(stored, "trimmed")
            if number is not None:
                numbers.append(number)
        if not fresh:
            return
        line = self._block_line(fresh, numbers)
        self._archive.add_block(self._cid, fresh[0]["seq"], fresh[-1]["seq"], min(numbers, default=None),
                                max(numbers, default=None), line)

    def _block_line(self, messages: list[dict], numbers: list[int]) -> str:
        self._scan()
        turns = [t for t, _ in (self._positions.get(m.get("seq"), (None, None)) for m in messages) if t]
        span = (f"turn {turns[0]}" if turns and turns[0] == turns[-1] else
                f"turns {turns[0]}-{turns[-1]}" if turns else "earlier messages")
        ids = (f"#{min(numbers)}" if numbers and min(numbers) == max(numbers) else
               f"#{min(numbers)}-#{max(numbers)}" if numbers else "")
        request = next((m for m in messages if m.get("role") == "user" and not m.get("step_note")), None)
        tools: dict[str, list[str]] = {}
        failed = 0
        for m in messages:
            if m.get("role") == "tool":
                name, arguments = self._call_of(m)
                name = m.get("tool_name") or name or "tool"
                target = arguments.get("path") if isinstance(arguments, dict) else None
                tools.setdefault(name, [])
                if target and target not in tools[name]:
                    tools[name].append(str(target))
                failed += m.get("tool_ok") is False
        pieces = []
        if request:
            text = " ".join(str(request.get("content") or "").split())
            pieces.append(f"user: \"{text[:70]}{'...' if len(text) > 70 else ''}\"")
        for name, targets in list(tools.items())[:4]:
            count = sum(1 for m in messages if m.get("role") == "tool" and (m.get("tool_name") or self._call_of(m)[0]) == name)
            shown = ", ".join(os.path.basename(t) or t for t in targets[:3]) + (", ..." if len(targets) > 3 else "")
            pieces.append(f"{name} x{count}" + (f" ({shown})" if shown else ""))
        if failed:
            pieces.append(f"{failed} failed")
        return f"- {span}{', ' + ids if ids else ''}: " + ("; ".join(pieces) or "conversation")

    @_never_raises("")
    def session_index(self, cut_seq: float, max_tokens: int) -> str:
        blocks = self._archive.blocks(self._cid, cut_seq)
        if not blocks:
            return ""
        lines = [b["line"] for b in blocks]
        older = []
        if len(lines) > self.index_max_lines:
            older, lines = blocks[:len(lines) - self.index_max_lines + 1], lines[len(lines) - self.index_max_lines + 1:]
        text = self._index_text(older, lines)
        while estimate_tokens(text) > max_tokens and len(lines) > 1:
            older, lines = blocks[:len(older) + 1], lines[1:]
            text = self._index_text(older, lines)
        if estimate_tokens(text) > max_tokens:
            text = text[:int(max_tokens * 3.5)]
        return text

    @staticmethod
    def _index_text(older: list[dict], lines: list[str]) -> str:
        head = []
        if older:
            numbers = [n for b in older for n in (b["first_number"], b["last_number"]) if n is not None]
            ids = f", #{min(numbers)}-#{max(numbers)}" if numbers else ""
            head = [f"- {len(older)} older blocks{ids}: search them with recall_context(query=...)"]
        return "\n".join([INDEX_HEADER, *head, *lines])
