"""
The map of a user's memories (P33): the entities of rules.py over ALL their memories, joined into nodes, the memories
of each node and the nodes two memories share (an edge). Built on demand in a thread, bounded, and cached by the
signature of the memory set, so an unchanged set is never read twice.

  build_index(rows)              the index of a list of memories (pure: the checkup exam builds it from a file)
  view(index, types, kinds, q)   what one answer shows: the memories of those types (and matching q), their nodes
                                 of those kinds, the most connected first, at most MAX_NODES / MAX_EDGES
  index_for(database, user_id)   the cached index of one user of one database (rebuilt when the signature changes)
  memory_map(...)                the whole thing off the event loop (asyncio.to_thread)

Per user: the rows are only ever the user's own (`user_id IS ?`), and the cache is keyed by database and user.
"""

from __future__ import annotations

import asyncio
import itertools
import threading
import time
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from typing import Any

from engine.assistant.memory_map.rules import fold, inner_names, kind_of, memory_text, mentions, slug_words
from engine.memory.long_term_memory.helpers import MEMORY_TYPES
from engine.memory.name_corrections import corrections_in

MAX_MEMORIES = 5000            # memories read per build (the newest); more: the answer says it is truncated
MAX_NODES = 150                # nodes in one answer: the ones with the most memories
MAX_EDGES = 400                # edges in one answer: the strongest (most memories shared)
MAX_MEMORIES_PER_NODE = 30     # memories listed under a node (the newest); its count says how many it has
MAX_ENTITIES_PER_MEMORY = 12   # nodes one memory joins (a long memory naming everything is cut)
CONCEPT_MIN_MEMORIES = 2       # a word of the memories' names is a concept when this many memories share it
MAX_CACHED = 8                 # (database, user) indexes kept
MAX_QUERY_CHARS = 100
DESCRIPTION_CHARS = 120
NODE_KINDS = ("person", "place", "event", "concept")

_COLUMNS = ("id, name, type, description, content, source_conversation_id, created_at, updated_at, confirmed, "
            "user_id")


@dataclass
class MapIndex:
    """Every node of a user's memories, the memories of each, the text a search reads."""
    signature: tuple = ()
    order: list[str] = field(default_factory=list)                  # memory ids, newest first
    memories: dict[str, dict] = field(default_factory=dict)          # id -> summary shown under a node
    texts: dict[str, str] = field(default_factory=dict)              # id -> folded text a search reads
    nodes: dict[str, dict] = field(default_factory=dict)             # node id -> {id, kind, label, role, word}
    of_memory: dict[str, list[str]] = field(default_factory=dict)    # memory id -> its node ids
    names: dict[str, str] = field(default_factory=dict)              # the spellings corrected {wrong: right}
    truncated: bool = False
    build_ms: float = 0.0


def _summary(row: dict) -> dict:
    description = str(row.get("description") or "")
    return {"id": row["id"], "name": row.get("name") or "", "type": row.get("type") or "user",
            "description": description[:DESCRIPTION_CHARS], "updated_at": row.get("updated_at") or "",
            "source_conversation_id": row.get("source_conversation_id")}


def _node_id(mention, kinds: dict[str, str]) -> str:
    if mention.source == "name":
        return f"{kinds[mention.key]}:{mention.key}"
    if mention.source == "role":
        return f"person:{mention.key}"
    return f"event:{mention.key}"


def _merge_parts(found: dict[str, list]) -> None:
    """
    A one-word name that is a word of exactly ONE longer name of the memories is that name ("Sanfilippo" and
    "Salvatore Sanfilippo" are one person); a word of two longer names ("Rossi" of Anna and Marco Rossi) stays apart.
    """
    keys = {mention.key for items in found.values() for mention in items if mention.source == "name"}
    owners: dict[str, set[str]] = defaultdict(set)
    for key in keys:
        if " " in key:
            for word in key.split():
                owners[word].add(key)
    alias = {word: next(iter(longer)) for word, longer in owners.items() if word in keys and len(longer) == 1}
    if not alias:
        return
    for memory_id, items in found.items():
        merged: dict[str, Any] = {}
        for mention in items:
            if mention.source == "name" and mention.key in alias:
                mention.key = alias[mention.key]
            kept = merged.setdefault(mention.key, mention)
            if kept is not mention:
                for kind, value in mention.scores.items():
                    kept.scores[kind] = kept.scores.get(kind, 0) + value
                kept.role = kept.role or mention.role
        found[memory_id] = list(merged.values())


def build_index(rows: list[dict], signature: tuple = (), truncated: bool = False) -> MapIndex:
    """The index of these memories (rows of `memories` as dicts, newest first)."""
    started = time.perf_counter()
    rows = [dict(row) for row in rows]
    names = corrections_in(rows)
    texts = {row["id"]: memory_text(row, names) for row in rows}
    known: set[str] = set()
    for text in texts.values():
        known |= inner_names(text)
    found = {row["id"]: mentions(row, texts[row["id"]], known) for row in rows}
    _merge_parts(found)
    # A capitalised name's kind from its cues in every memory; its label as written most often
    scores: dict[str, Counter] = defaultdict(Counter)
    labels: dict[str, Counter] = defaultdict(Counter)
    roles: dict[str, Counter] = defaultdict(Counter)
    words: dict[str, Counter] = defaultdict(Counter)
    for items in found.values():
        for mention in items:
            labels[mention.key][mention.label] += 1
            if mention.source == "name":
                scores[mention.key].update(mention.scores)
            if mention.role:
                roles[mention.key][mention.role] += 1
            if mention.word:
                words[mention.key][mention.word] += 1
    kinds = {key: kind_of(score) for key, score in scores.items()}
    taken = {word for key in kinds for word in key.split()} | {key.split(":", 1)[1] for key in labels if ":" in key}
    shared = Counter(word for row in rows for word in slug_words(row) if word not in taken)
    index = MapIndex(signature=signature, names=names, truncated=truncated)
    for row in rows:
        memory_id = row["id"]
        ids = [_node_id(mention, kinds) for mention in found[memory_id]]
        ids += [f"concept:{word}" for word in slug_words(row) if shared[word] >= CONCEPT_MIN_MEMORIES]
        ids = list(dict.fromkeys(ids))[:MAX_ENTITIES_PER_MEMORY]
        index.order.append(memory_id)
        index.memories[memory_id] = _summary(row)
        index.texts[memory_id] = fold(f"{row.get('name')} {row.get('description')} {row.get('content')}")
        index.of_memory[memory_id] = ids
        for node_id in ids:
            if node_id not in index.nodes:
                kind, key = node_id.split(":", 1)
                label = labels[key].most_common(1)[0][0] if labels.get(key) else key
                index.nodes[node_id] = {"id": node_id, "kind": kind, "label": label,
                                        "role": roles[key].most_common(1)[0][0] if roles.get(key) else "",
                                        "word": words[key].most_common(1)[0][0] if words.get(key) else ""}
    index.build_ms = round((time.perf_counter() - started) * 1000, 1)
    return index


# --------------------------------------------------------------------------- #
# One answer
# --------------------------------------------------------------------------- #

def _selected(index: MapIndex, types: tuple[str, ...], query: str) -> tuple[list[str], set[str]]:
    """The memories shown (of those types, matching the query) and the nodes whose name matches it."""
    chosen = [memory_id for memory_id in index.order if not types or index.memories[memory_id]["type"] in types]
    if not query:
        return chosen, set()
    hits = {node_id for node_id, node in index.nodes.items() if query in fold(node["label"])}
    return [memory_id for memory_id in chosen if query in index.texts[memory_id]
            or any(node_id in hits for node_id in index.of_memory[memory_id])], hits


def view(index: MapIndex, types: tuple[str, ...] = (), kinds: tuple[str, ...] = (), query: str = "") -> dict[str, Any]:
    """The nodes, edges and memories of one answer (bounded: MAX_NODES, MAX_EDGES, MAX_MEMORIES_PER_NODE)."""
    query = fold(query)[:MAX_QUERY_CHARS]
    chosen, hits = _selected(index, types, query)
    members: dict[str, list[str]] = defaultdict(list)
    for memory_id in chosen:
        for node_id in index.of_memory[memory_id]:
            if not kinds or index.nodes[node_id]["kind"] in kinds:
                members[node_id].append(memory_id)
    ranked = sorted(members, key=lambda node_id: (node_id not in hits, -len(members[node_id]),
                                                  fold(index.nodes[node_id]["label"])))
    kept = set(ranked[:MAX_NODES])
    weights: Counter = Counter()
    for memory_id in chosen:
        ids = sorted(node_id for node_id in index.of_memory[memory_id] if node_id in kept)
        weights.update(itertools.combinations(ids, 2))
    edges = sorted(weights.items(), key=lambda item: (-item[1], item[0]))
    nodes, listed = [], {}
    for node_id in ranked[:MAX_NODES]:
        ids = members[node_id][:MAX_MEMORIES_PER_NODE]
        nodes.append({**index.nodes[node_id], "count": len(members[node_id]), "memory_ids": ids,
                      "match": node_id in hits})
        listed.update((memory_id, index.memories[memory_id]) for memory_id in ids)
    unlinked = sum(1 for memory_id in chosen if not any(node_id in kept for node_id in index.of_memory[memory_id]))
    return {"signature": "-".join(str(part) for part in index.signature),
            "nodes": nodes, "edges": [{"source": a, "target": b, "weight": w} for (a, b), w in edges[:MAX_EDGES]],
            "memories": list(listed.values()),
            "totals": {"memories": len(chosen), "nodes": len(members), "edges": len(edges), "unlinked": unlinked},
            "truncated": index.truncated or len(members) > MAX_NODES or len(edges) > MAX_EDGES,
            "memories_truncated": index.truncated, "build_ms": index.build_ms,
            "limits": {"nodes": MAX_NODES, "edges": MAX_EDGES, "memories_per_node": MAX_MEMORIES_PER_NODE,
                       "memories": MAX_MEMORIES}}


# --------------------------------------------------------------------------- #
# The cache (one index per database and user)
# --------------------------------------------------------------------------- #

_CACHE: OrderedDict[tuple, MapIndex] = OrderedDict()
_LOCK = threading.Lock()


def signature(database, user_id: str | None) -> tuple:
    """What changes whenever a memory of the user is written, edited, confirmed or deleted."""
    row = database.query("""SELECT count(*), max(updated_at), max(rowid), total(confirmed),
                                   total(length(name) + length(type) + length(description) + length(content))
                            FROM memories WHERE user_id IS ?""", (user_id,))[0]
    return tuple(row[i] for i in range(5))


def index_for(database, user_id: str | None) -> MapIndex:
    """The user's index, built again only when their memories changed (call it in a thread)."""
    key = (id(database), str(getattr(database, "person_file", "") or ""), user_id)
    current = signature(database, user_id)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached is not None and cached.signature == current:
            _CACHE.move_to_end(key)
            return cached
    rows = database.query(f"SELECT {_COLUMNS} FROM memories WHERE user_id IS ? ORDER BY updated_at DESC, rowid DESC "
                          "LIMIT ?", (user_id, MAX_MEMORIES + 1))
    index = build_index([dict(row) for row in rows[:MAX_MEMORIES]], current, truncated=len(rows) > MAX_MEMORIES)
    with _LOCK:
        _CACHE[key] = index
        _CACHE.move_to_end(key)
        while len(_CACHE) > MAX_CACHED:
            _CACHE.popitem(last=False)
    return index


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def parse_filter(value: str | None, allowed: tuple[str, ...]) -> tuple[str, ...]:
    """A comma-separated filter of the query string, only its known values ("" or unknown only: no filter)."""
    return tuple(part for part in dict.fromkeys(str(value or "").split(",")) if part in allowed)


async def memory_map(database, user_id: str | None, types: str | None = None, kinds: str | None = None,
                     query: str | None = None) -> dict[str, Any]:
    """The map of the user's memories, built (or taken from the cache) and cut off the event loop."""
    chosen_types, chosen_kinds = parse_filter(types, MEMORY_TYPES), parse_filter(kinds, NODE_KINDS)
    return await asyncio.to_thread(lambda: view(index_for(database, user_id), chosen_types, chosen_kinds,
                                                str(query or "")))


__all__ = ["MAX_EDGES", "MAX_NODES", "MapIndex", "NODE_KINDS", "build_index", "clear_cache", "index_for",
           "memory_map", "parse_filter", "signature", "view"]
