"""
Reading of documents longer than the context window ("map-reduce").

  1. the document is split into blocks (respecting pages/sections) that the
     fast model can read in full
  2. MAP: for each block the model writes faithful notes (facts, numbers, names,
     conclusions), oriented to the user's question when there is one
  3. REDUCE: the notes are condensed in groups until they fit in a single
     context, from which the final summary is written (with the page references)

The notes of each block are saved in data/cache/summaries/: if the work
is interrupted it resumes from where it had arrived, and a second question about the same
document reuses the reading already done when the question is the same.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from engine.core.i18n import msg
from engine.knowledge.loaders.documents import load_document

logger = logging.getLogger(__name__)

BLOCK_CHARS = 9000                 # about 2,600 tokens: fits with a margin in the context of the fast model
REDUCE_CHARS = 9000
MAX_BLOCKS = 400
NOTHING = "NO INFORMATION"
LEGACY_NOTHING = "NESSUNA INFORMAZIONE"      # marker in the notes cached before the conversion to English

MAP_PROMPT = """You are reading a long document in blocks. This is block {index} of {total} ({location}).
{focus}
Write faithful NOTES on this block (at most 180 words, bullet list): facts, numbers, names, dates, definitions,
conclusions. Do not add anything that is not in the text. If the block contains nothing useful write only: {nothing}

TEXT OF THE BLOCK:
{text}"""

REDUCE_PROMPT = """These are notes taken while reading consecutive parts of a document.
{focus}
Condense them into a single text of notes (at most 350 words), without losing important numbers, names, dates and conclusions
and keeping the position references in brackets (e.g. "pages 12-18").

NOTES:
{notes}"""

FINAL_PROMPT = """You have read the whole document "{name}" ({size}). These are the notes of the entire reading.
{focus}
Write the final result in {language}, {detail}:
- if there is a question: first answer the question directly, then give the supporting details
- otherwise: what it is about in one sentence, the key points in order of importance, the conclusions, any limitations
Report precise numbers, names and dates and give in brackets the position (pages/sections) of the main points.
Do not invent anything that is not in the notes.

NOTES:
{notes}"""

DETAIL_LEVELS = {"short": "briefly (about 150 words)", "normal": "completely but concisely (300-500 words)",
                 "detailed": "in detail (up to 900 words, with subheadings)"}


@dataclass
class Block:
    text: str
    location: str


def split_into_blocks(sections: list, limit: int | None = MAX_BLOCKS) -> list[Block]:
    """Joins the sections of the document into blocks of about BLOCK_CHARS, remembering where each one starts and ends."""
    blocks: list[Block] = []
    current, first, last = "", "", ""
    for section in sections:
        text = section.text.strip()
        while text:
            room = BLOCK_CHARS - len(current)
            piece, text = text[:room], text[room:]
            if not current:
                first = section.location
            current += ("\n" if current else "") + piece
            last = section.location
            if len(current) >= BLOCK_CHARS:
                blocks.append(Block(current, first if first == last else f"from {first} to {last}"))
                current = ""
    if current.strip():
        blocks.append(Block(current, first if first == last else f"from {first} to {last}"))
    return blocks[:limit] if limit is not None else blocks


class LongDocumentReader:
    def __init__(self, client, model: str, cache_dir: Path):
        self._client = client
        self._model = model
        from engine.core.temporary_scope import current
        layout = current()                     # a temporary chat's notes stay in its own tmp/ (gone with it)
        self._cache_dir = cache_dir if layout is None else Path(layout.tmp_dir) / "cache" / "summaries"

    async def _ask(self, prompt: str, max_tokens: int) -> str:
        reply = await self._client.chat(self._model, [{"role": "user", "content": prompt}], think=False,
                                        options={"temperature": 0.2, "num_predict": max_tokens})
        return (reply.get("content") or "").strip()

    def _cache_file(self, path: Path, question: str) -> Path:
        stat = path.stat()
        key = hashlib.sha1(f"{path}|{stat.st_mtime}|{stat.st_size}|{question.strip().lower()}".encode()).hexdigest()
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        return self._cache_dir / f"{key}.json"

    async def read(self, path: Path, question: str, detail: str, language: str,
                   progress: Callable[[str], Awaitable[None]]) -> tuple[str, dict]:
        """Reads the whole document and returns (summary or answer, statistics of the reading)."""
        sections = await asyncio.to_thread(load_document, path)
        every_block = split_into_blocks(sections, limit=None)
        blocks = every_block[:MAX_BLOCKS]
        if not blocks:
            raise ValueError("no readable text in the document (if it is a scan use ocr_document first)")
        focus = f"QUESTION OF THE USER (focus on what is needed to answer it): {question.strip()}\n" if question.strip() else ""
        cache_file = self._cache_file(path, question)
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = {}
        # A damaged cache (another shape, a note that is not text) only costs a new reading of those blocks
        notes: dict[str, str] = {key: value for key, value in cached.items()
                                 if isinstance(value, str)} if isinstance(cached, dict) else {}

        # MAP: notes of each block (those already in the cache are not redone)
        for index, block in enumerate(blocks, 1):
            if str(index) in notes:
                continue
            await progress(msg("Reading {name}: block {index} of {total} ({location})",
                               name=path.name, index=index, total=len(blocks), location=block.location))
            notes[str(index)] = await self._ask(MAP_PROMPT.format(
                index=index, total=len(blocks), location=block.location, focus=focus, nothing=NOTHING, text=block.text), 420)
            cache_file.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")

        useful = [f"[{blocks[i - 1].location}]\n{notes[str(i)]}" for i in range(1, len(blocks) + 1)
                  if not any(marker in notes[str(i)].upper()[:60] for marker in (NOTHING, LEGACY_NOTHING))]
        if not useful:
            return "I found no information relevant to the question in the document.", {"blocks": len(blocks), "useful": 0}

        # REDUCE: the notes are condensed in groups until everything fits in a single context
        level = useful
        round_number = 0
        while sum(len(n) for n in level) > REDUCE_CHARS and len(level) > 1:
            round_number += 1
            groups, current = [], []
            for note in level:
                if current and sum(len(n) for n in current) + len(note) > REDUCE_CHARS:
                    groups.append(current)
                    current = []
                current.append(note)
            groups.append(current)
            condensed = []
            for number, group in enumerate(groups, 1):
                await progress(msg("Reorganising the notes: pass {round}, group {number} of {total}",
                                   round=round_number, number=number, total=len(groups)))
                condensed.append(await self._ask(REDUCE_PROMPT.format(focus=focus, notes="\n\n".join(group)), 700))
            if len(condensed) >= len(level):          # no reduction: avoids infinite loops
                level = condensed[: max(1, REDUCE_CHARS // max(len(condensed[0]), 1))]
                break
            level = condensed

        await progress(msg("Writing the final summary"))
        total_chars = sum(len(block.text) for block in blocks)
        size = f"{total_chars:,} characters, {len(blocks)} blocks"
        if len(every_block) > len(blocks):
            # Beyond MAX_BLOCKS the rest was cut silently while the prompt said "the whole document": the answer
            # now says what was not read (review 2026-10-29)
            size += (f"; ONLY THE FIRST {len(blocks)} OF {len(every_block)} BLOCKS were read, up to "
                     f"{blocks[-1].location}: say clearly that the rest of the document was not read")
            logger.info("Long document %s: %d of %d blocks read", path.name, len(blocks), len(every_block))
        final = await self._ask(FINAL_PROMPT.format(
            name=path.name, size=size, focus=focus,
            language=language, detail=DETAIL_LEVELS.get(detail, DETAIL_LEVELS["normal"]), notes="\n\n".join(level)), 1500)
        stats = {"blocks": len(blocks), "useful": len(useful), "chars": total_chars}
        if len(every_block) > len(blocks):
            stats["blocks_not_read"] = len(every_block) - len(blocks)
        return final, stats
