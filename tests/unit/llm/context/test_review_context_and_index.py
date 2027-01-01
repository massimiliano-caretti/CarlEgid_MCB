"""
Review r10b: ContextBuilder converts only from the cut of the window (the left-out list unchanged) and caches the
character counts of the token estimate; the document search matrix is built off the event loop, once per user.
Each change is checked against the previous algorithm, kept here verbatim as the reference.
"""

from __future__ import annotations

import asyncio
import copy
import json
import random
import re
import threading
import zlib

import numpy as np
import pytest

from engine.core.settings import KnowledgeSettings
from engine.knowledge.knowledge_index import KnowledgeIndex
from engine.llm.context import context_builder as cb
from engine.llm.context.context_builder import ContextBuilder, ContextSplit, estimate_tokens
from engine.llm.catalogue.model_registry import ModelInfo
from engine.storage.database import Database

# --------------------------------------------------------------------------- #
# Token estimate: the cached, count-based estimate equals the previous formula
# --------------------------------------------------------------------------- #


def reference_text_tokens(text: str) -> float:
    if text.isascii():
        return len(text) / cb.CHARS_PER_TOKEN
    ascii_chars = len(text.encode("ascii", "ignore"))
    wide = len(text) - len(cb.WIDE_CHARS.sub("", text))
    return ascii_chars / cb.CHARS_PER_TOKEN + (len(text) - ascii_chars - wide) / cb.NON_ASCII_CHARS_PER_TOKEN + wide


def reference_estimate_tokens(message: dict) -> int:
    text = (message.get("content") or "") + json.dumps(message.get("tool_calls") or [])
    return int(reference_text_tokens(text)) + cb.TOKENS_PER_IMAGE * len(message.get("images") or []) + 4


ALPHABETS = ["abcdefghij ,.\n{}\"", "àèéìòù ÄÖÜß", "中文日本語한국어ｱｲｳ", "Привет мир Ελληνικά", "😀🚀"]


def random_text(rng: random.Random, length: int) -> str:
    pools = rng.sample(ALPHABETS, rng.randint(1, len(ALPHABETS)))
    return "".join(rng.choice(rng.choice(pools)) for _ in range(length))


def test_estimate_tokens_is_identical_to_the_previous_formula():
    rng = random.Random(7)
    for _ in range(600):
        message = {"role": rng.choice(["user", "assistant", "tool"]),
                   "content": random_text(rng, rng.choice([0, 3, 40, 255, 256, 900, 4000]))}
        if rng.random() < 0.3:
            message["tool_calls"] = [{"function": {"name": "write_file",
                                                   "arguments": {"text": random_text(rng, rng.randint(0, 600))}}}]
        if rng.random() < 0.1:
            message["tool_calls"] = []
        if rng.random() < 0.1:
            message["images"] = ["x"] * rng.randint(1, 3)
        expected = reference_estimate_tokens(message)
        assert estimate_tokens(message) == expected
        assert estimate_tokens(message) == expected                 # cached the second time, same value
        assert cb.estimate_text_tokens(message["content"]) == int(reference_text_tokens(message["content"]))


def test_long_texts_are_counted_once():
    cb._cached_char_counts.cache_clear()
    text = "è" * 5000
    for _ in range(5):
        estimate_tokens({"content": text})
    info = cb._cached_char_counts.cache_info()
    assert info.misses == 1 and info.hits == 4
    estimate_tokens({"content": "short è"})                         # short texts never enter the cache
    assert cb._cached_char_counts.cache_info().currsize == 1


# --------------------------------------------------------------------------- #
# convert_and_split: conversion from the cut only, same kept and left-out messages as a full conversion
# --------------------------------------------------------------------------- #


class ReferenceBuilder(ContextBuilder):
    """The previous convert_and_split: every message of the history converted at every call."""

    async def convert_and_split(self, history, model, budget_tokens, state_key=None, turn_start=False,
                                archive=None, cut_floor=0):
        image_ids_to_send = self._recent_image_ids(history) if model.has_vision else set()
        pairs = []
        for stored in history:
            message = await self._convert(stored, model, image_ids_to_send)
            if message:
                pairs.append((stored, message))
        state = self.window_state(state_key, model.name)
        if archive is None:
            cb._apply_cut_floor(state, cut_floor)
            kept = cb.plan_window(pairs, budget_tokens, state, turn_start=turn_start)
        else:
            kept = self._plan_with_archive(pairs, budget_tokens, state, turn_start, archive, cut_floor)
        first_kept_seq = kept[0][0]["seq"] if kept else None
        dropped = [s for s, _ in pairs if (first_kept_seq is None or s["seq"] < first_kept_seq) and not s.get("step_note")]
        if archive is not None:
            kept = cb._with_session_index(kept, state)
        return ContextSplit(kept=[m for _, m in kept], dropped_stored=dropped)


class RecordingArchive:
    def __init__(self):
        self.trimmed, self.notes = [], []

    def placeholder(self, stored, reason):
        return f"[{reason} {stored['seq']}]"

    def file_key(self, stored):
        return stored.get("path")

    def archive_trimmed(self, dropped):
        self.trimmed.append([s["seq"] for s in dropped])

    def archive_notes(self, notes):
        self.notes.append([s["seq"] for s in notes])

    def session_index(self, cut_seq, max_tokens):
        return f"[index before {cut_seq}]"


def grow_history(rng: random.Random, history: list[dict], steps: int) -> None:
    seq = history[-1]["seq"] if history else 0
    for _ in range(steps):
        seq = int(seq) + 1
        kind = rng.random()
        if kind < 0.25:
            message = {"seq": seq, "role": "user", "content": random_text(rng, rng.randint(5, 300)),
                       "created_at": "2026-10-11T10:00:00+00:00"}
            if rng.random() < 0.4:
                message["turn_note"] = random_text(rng, rng.randint(50, 600))
            if rng.random() < 0.2:
                message["attachments"] = [{"id": f"img{seq}", "kind": "image", "name": "p.png", "path": f"/nope/{seq}.png"}]
        elif kind < 0.55:
            calls = [{"name": "read_file", "arguments": {"path": f"f{seq % 4}.py"}}] if rng.random() < 0.7 else []
            message = {"seq": seq, "role": "assistant", "tool_calls": calls,
                       "content": random_text(rng, rng.randint(0, 200)) if rng.random() < 0.6 else ""}
        elif kind < 0.9:
            message = {"seq": seq, "role": "tool", "tool_name": "read_file", "path": f"f{seq % 4}.py",
                       "content": random_text(rng, rng.choice([50, 700, 2500]))}
        else:
            message = {"seq": seq + 0.5, "role": "user", "step_note": True, "content": random_text(rng, 80)}
        history.append(message)


async def describe(att: dict) -> str:
    return f"description of {att['id']}"


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("with_archive", [False, True])
@pytest.mark.parametrize("capabilities", [["tools"], [], ["tools", "vision"]])
def test_conversion_from_the_cut_is_identical_to_a_full_conversion(seed, with_archive, capabilities):
    rng = random.Random(seed)
    model = ModelInfo(name="m", capabilities=capabilities, context_length=8192)
    new, old = ContextBuilder(8192, describe), ReferenceBuilder(8192, describe)
    new_archive, old_archive = (RecordingArchive(), RecordingArchive()) if with_archive else (None, None)
    history: list[dict] = []
    floor = 0
    for step in range(40):
        grow_history(rng, history, rng.randint(1, 6))
        if step == 25:
            floor = history[-3]["seq"]                       # an on-demand compaction ("/compact")
        budget = rng.choice([1500, 2500, 4000])
        turn_start = rng.random() < 0.3
        new_history, old_history = copy.deepcopy(history), copy.deepcopy(history)
        got = asyncio.run(new.convert_and_split(new_history, model, budget, state_key="c", turn_start=turn_start,
                                                archive=new_archive, cut_floor=floor))
        expected = asyncio.run(old.convert_and_split(old_history, model, budget, state_key="c", turn_start=turn_start,
                                                     archive=old_archive, cut_floor=floor))
        assert json.dumps(got.kept, sort_keys=True) == json.dumps(expected.kept, sort_keys=True)
        assert got.dropped_stored == expected.dropped_stored
        assert new_history == old_history                     # same image descriptions made on the stored messages
        assert new.window_state("c", "m") == old.window_state("c", "m")
        if with_archive:
            assert new_archive.trimmed == old_archive.trimmed and new_archive.notes == old_archive.notes
    assert new.window_state("c", "m").cut_seq > 0             # the cut moved: the shortcut was exercised


def test_messages_before_the_cut_are_not_converted_again():
    model = ModelInfo(name="m", capabilities=["tools"], context_length=8192)
    builder = ContextBuilder(8192)
    history = [{"seq": i, "role": "user" if i % 2 else "assistant", "content": "word " * 200} for i in range(1, 61)]
    asyncio.run(builder.convert_and_split(history, model, 2000, state_key="c"))
    cut = builder.window_state("c", "m").cut_seq
    assert cut > 1
    converted: list[int] = []
    original = builder._convert

    async def counting(stored, model_, ids):
        converted.append(stored["seq"])
        return await original(stored, model_, ids)

    builder._convert = counting
    split = asyncio.run(builder.convert_and_split(history, model, 2000, state_key="c"))
    assert min(converted) == cut
    assert [s["seq"] for s in split.dropped_stored] == list(range(1, cut))


# --------------------------------------------------------------------------- #
# Knowledge index: the search matrix is built in a worker thread, once per user, never cached when outdated
# --------------------------------------------------------------------------- #


def fake_vector(text: str) -> list[float]:
    vector = np.zeros(32, dtype=np.float32)
    for word in re.findall(r"[a-z]+", text.lower()):
        vector[zlib.crc32(word.encode()) % 32] += 1.0
    vector[0] += 0.05
    return vector.tolist()


class FakeClient:
    async def embed(self, model, texts):
        return [fake_vector(text) for text in texts]


def make_index(tmp_path) -> KnowledgeIndex:
    docs = tmp_path / "docs"
    docs.mkdir()
    for name, text in {"a.txt": "apples and pears in the orchard", "b.txt": "the invoice of the supplier",
                       "c.txt": "tomatoes need water in summer"}.items():
        (docs / name).write_text(text * 5, encoding="utf-8")
    index = KnowledgeIndex(Database(tmp_path / "db.sqlite"), FakeClient(), "fake-embed", [],
                           options=KnowledgeSettings(reranker="off", ocr="off"))
    source = index.add_source(str(docs), None)
    asyncio.run(index.index_source(source["id"]))
    return index


def test_async_matrix_is_the_synchronous_one_built_off_the_loop(tmp_path):
    index = make_index(tmp_path)
    reference = index._build_matrix(None)
    threads: list[int] = []
    build = index._build_matrix

    def recording(user_id):
        threads.append(threading.get_ident())
        return build(user_id)

    index._build_matrix = recording

    async def go():
        results = await asyncio.gather(*(index._matrix_async(None) for _ in range(4)))
        return results, threading.get_ident()

    results, loop_thread = asyncio.run(go())
    assert len(threads) == 1 and threads[0] != loop_thread         # one build, in a worker thread
    for matrix, ids, sources in results:
        assert matrix.tobytes() == reference[0].tobytes() and ids == reference[1]
        assert sources.tolist() == reference[2].tolist()
    assert results[0][1] is results[3][1]                            # shared, and cached
    assert index._matrix(None) is index._matrix_cache[None]


def test_search_results_are_unchanged(tmp_path):
    index = make_index(tmp_path)
    hits = asyncio.run(index.search("water for the tomatoes", None, top_k=2))
    assert hits and hits[0].path.endswith("c.txt")
    index.invalidate_cache()
    again = asyncio.run(index.search("water for the tomatoes", None, top_k=2))
    assert [(h.chunk_id, h.score) for h in again] == [(h.chunk_id, h.score) for h in hits]


def test_a_build_overtaken_by_an_invalidation_is_not_cached(tmp_path):
    index = make_index(tmp_path)
    build = index._build_matrix

    def racing(user_id):
        result = build(user_id)
        index._drop_matrix(user_id)                 # an index of the user finished while the matrix was being read
        return result

    index._build_matrix = racing
    matrix, ids, _ = asyncio.run(index._matrix_async(None))
    assert ids and None not in index._matrix_cache
