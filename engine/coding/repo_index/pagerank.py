"""
Personalized PageRank over the symbol graph of the repository index (Aider-style repo map ranking).

Graph (files are the nodes; built from the index tables, cached per index version; the version is recomputed only
when the index connection's generation changed, see current_version):
  refs      file F references a symbol defined in file G (call / instantiation / inheritance, resolved by the index)
            -> edge F -> G, weight sqrt(number of references)
  imports   file F imports file G -> edge F -> G, weight IMPORT_WEIGHT
  reverse   every edge also exists backwards with REVERSE_FACTOR of its weight: the callers / importers of the files
            of the turn are relevant too (rank flows mostly towards what they use)

Personalization: the teleport vector concentrates on the files of the turn (named in the request, defining the
symbols it names, edited earlier in the chat, open in the editor, failing tests) with a FOCUS_SHARE of the mass; the
rest is uniform, so global centrality still counts. Without any focus it is plain PageRank (centrality).

Symbol scores: a symbol's score is the rank its referencing files pass to it (rank(F) * w(F -> symbol) / out(F)),
used to pick which members of a big file the map shows.

Pure numpy: edges as arrays, sparse power iteration with np.bincount (O(edges) per iteration), at most MAX_ITERATIONS
iterations or until the L1 change is below TOLERANCE. 50k files with a few hundred thousand edges: well under a second.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import weakref
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np

logger = logging.getLogger(__name__)

DAMPING = 0.85
MAX_ITERATIONS = 60
TOLERANCE = 1e-7
IMPORT_WEIGHT = 1.0
REVERSE_FACTOR = 0.3
FOCUS_SHARE = 0.85
MAX_CACHED_GRAPHS = 4
MAX_CACHED_RANKS = 32


@dataclass
class FileGraph:
    version: tuple
    ids: np.ndarray                         # file ids, position = node
    paths: list[str]
    position: dict[int, int]                # file id -> node
    sources: np.ndarray                     # edge arrays (node indices)
    targets: np.ndarray
    weights: np.ndarray                     # normalized: the weights of a node's out-edges sum to 1
    dangling: np.ndarray                    # bool per node: no out-edges
    symbol_refs: tuple[np.ndarray, np.ndarray, np.ndarray] = field(
        default_factory=lambda: (np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)))
    # (referencing node, symbol id, weight / out-weight of the node)

    @property
    def size(self) -> int:
        return len(self.paths)


_graphs: "OrderedDict[tuple, FileGraph]" = OrderedDict()
_ranks: "OrderedDict[tuple, tuple[np.ndarray, np.ndarray | None]]" = OrderedDict()
_lock = threading.Lock()
# index object -> (its connection's generation, graph_version at that generation): see current_version
_versions: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def graph_version(index) -> tuple:
    """Changes whenever files are added, removed or re-extracted (cheap aggregate queries)."""
    files = index.query("SELECT COUNT(*) AS n, COALESCE(MAX(indexed_at), 0) AS t, COALESCE(SUM(id), 0) AS s FROM files")[0]
    refs = index.query("SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS m FROM refs")[0]
    imports = index.query("SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS m, "
                          "COUNT(target_file_id) AS r FROM imports")[0]
    return (str(getattr(index, "db_path", id(index))), files["n"], files["t"], files["s"], refs["n"], refs["m"],
            imports["n"], imports["m"], imports["r"])


def connection_generation(index) -> tuple | None:
    """
    A cheap stamp that changes whenever the index's data can have changed: the connection itself, SQLite's
    data_version (bumped by every commit of ANOTHER connection or process) and the connection's total_changes (every
    row this connection inserted, updated or deleted, committed or not). None when the index has no SQLite connection
    of its own (then graph_version is computed every time, as before).
    """
    conn = getattr(index, "conn", None)
    lock = getattr(index, "lock", None)
    if not isinstance(conn, sqlite3.Connection) or lock is None:
        return None
    try:
        with lock:
            return (id(conn), conn.execute("PRAGMA data_version").fetchone()[0], conn.total_changes)
    except (sqlite3.Error, TypeError, IndexError):
        return None


def current_version(index) -> tuple:
    """
    graph_version(index), recomputed only when the connection's generation changed (PERF-11): the aggregate queries
    of graph_version cost tens of milliseconds on a large index, the generation microseconds. The generation is read
    BEFORE graph_version, so a write in between only makes the next call recompute.
    """
    generation = connection_generation(index)
    if generation is not None:
        try:
            with _lock:
                known = _versions.get(index)
        except TypeError:                                    # not weak-referenceable: no memo
            known, generation = None, None
        if known is not None and known[0] == generation:
            return known[1]
    version = graph_version(index)
    if generation is not None:
        with _lock:
            _versions[index] = (generation, version)
    return version


def build_graph(index, version: tuple | None = None) -> FileGraph:
    """The file graph of the index (see the module docstring)."""
    rows = index.query("SELECT id, path FROM files ORDER BY id")
    ids = np.array([row["id"] for row in rows], dtype=np.int64)
    paths = [row["path"] for row in rows]
    position = {int(file_id): node for node, file_id in enumerate(ids)}
    forward_sources: list[int] = []
    forward_targets: list[int] = []
    forward_weights: list[float] = []

    def add(source: int | None, target: int | None, weight: float) -> None:
        if source is not None and target is not None and source != target:
            forward_sources.append(source)
            forward_targets.append(target)
            forward_weights.append(weight)

    for row in index.query("SELECT r.file_id AS source, s.file_id AS target, COUNT(*) AS n FROM refs r "
                           "JOIN symbols s ON s.id = r.target_id WHERE r.target_id IS NOT NULL "
                           "GROUP BY r.file_id, s.file_id"):
        add(position.get(row["source"]), position.get(row["target"]), float(np.sqrt(row["n"])))
    for row in index.query("SELECT file_id AS source, target_file_id AS target FROM imports "
                           "WHERE target_file_id IS NOT NULL GROUP BY file_id, target_file_id"):
        add(position.get(row["source"]), position.get(row["target"]), IMPORT_WEIGHT)
    size = len(paths)
    if forward_sources:
        fs = np.array(forward_sources, dtype=np.int64)
        ft = np.array(forward_targets, dtype=np.int64)
        fw = np.array(forward_weights, dtype=np.float64)
        # forward edges + reverse edges (callers / importers), parallel edges merged
        all_sources = np.concatenate([fs, ft])
        all_targets = np.concatenate([ft, fs])
        all_weights = np.concatenate([fw, fw * REVERSE_FACTOR])
        keys, inverse = np.unique(all_sources * size + all_targets, return_inverse=True)
        raw = np.bincount(inverse.ravel(), weights=all_weights)
        sources, targets = keys // size, keys % size
    else:
        sources = targets = np.zeros(0, dtype=np.int64)
        raw = np.zeros(0, dtype=np.float64)
    out = np.bincount(sources, weights=raw, minlength=size) if size else np.zeros(0)
    weights = raw / out[sources] if len(raw) else raw
    dangling = out == 0
    # Symbol references, for the symbol scores (forward direction only)
    symbol_rows = index.query("SELECT file_id AS source, target_id AS symbol, COUNT(*) AS n FROM refs "
                              "WHERE target_id IS NOT NULL GROUP BY file_id, target_id")
    nodes, symbols, amounts = [], [], []
    for row in symbol_rows:
        node = position.get(row["source"])
        if node is not None:
            nodes.append(node)
            symbols.append(int(row["symbol"]))
            amounts.append(float(np.sqrt(row["n"])))
    if nodes:
        node_array = np.array(nodes, dtype=np.int64)
        amount_array = np.array(amounts)
        total = np.bincount(node_array, weights=amount_array, minlength=size)
        symbol_refs = (node_array, np.array(symbols, dtype=np.int64), amount_array / total[node_array])
    else:
        symbol_refs = (np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0))
    return FileGraph(version or (), ids, paths, position, sources, targets, weights, dangling, symbol_refs)


def personalized_pagerank(graph: FileGraph, personalization: dict[int, float] | None = None,
                          damping: float = DAMPING, max_iterations: int = MAX_ITERATIONS,
                          tolerance: float = TOLERANCE, focus_share: float = FOCUS_SHARE) -> np.ndarray:
    """Rank per node (sums to 1). personalization: node -> weight (None / empty = uniform teleport)."""
    size = graph.size
    if size == 0:
        return np.zeros(0)
    uniform = np.full(size, 1.0 / size)
    teleport = uniform
    if personalization:
        focus = np.zeros(size)
        for node, weight in personalization.items():
            if 0 <= node < size and weight > 0:
                focus[node] += weight
        if focus.sum() > 0:
            teleport = focus_share * focus / focus.sum() + (1.0 - focus_share) * uniform
    rank = teleport.copy()
    for _ in range(max(1, max_iterations)):
        flow = np.bincount(graph.targets, weights=rank[graph.sources] * graph.weights, minlength=size) \
            if len(graph.sources) else np.zeros(size)
        lost = rank[graph.dangling].sum()
        updated = damping * (flow + lost * teleport) + (1.0 - damping) * teleport
        change = np.abs(updated - rank).sum()
        rank = updated
        if change < tolerance:
            break
    return rank / rank.sum()


def symbol_scores(graph: FileGraph, rank: np.ndarray) -> dict[int, float]:
    """symbol id -> rank passed to it by the files referencing it."""
    nodes, symbols, shares = graph.symbol_refs
    if not len(nodes):
        return {}
    values = rank[nodes] * shares
    unique, inverse = np.unique(symbols, return_inverse=True)
    sums = np.bincount(inverse, weights=values)
    return {int(symbol): float(score) for symbol, score in zip(unique, sums)}


def graph_for(index) -> FileGraph:
    """The cached graph of the index at its current version (rebuilt when the index changed)."""
    version = current_version(index)
    with _lock:
        graph = _graphs.get(version)
        if graph is not None:
            _graphs.move_to_end(version)
            return graph
    graph = build_graph(index, version)
    with _lock:
        _graphs[version] = graph
        while len(_graphs) > MAX_CACHED_GRAPHS:
            _graphs.popitem(last=False)
    return graph


def focus_nodes(index, graph: FileGraph, request: str = "", focus_files: list[str] | None = None,
                focus_symbols: list[str] | None = None) -> dict[int, float]:
    """Personalization of a turn: node -> weight from the files / symbols of the request and of the turn."""
    weights: dict[int, float] = {}
    by_path = {path: node for node, path in enumerate(graph.paths)}

    def bump(path: str, weight: float) -> None:
        node = by_path.get(path)
        if node is not None:
            weights[node] = weights.get(node, 0.0) + weight

    for raw in focus_files or []:
        text = re.sub(r"^(?:\./)+", "", str(raw).replace("\\", "/"))
        if text in by_path:
            bump(text, 3.0)
            continue
        for path in by_path:                                  # absolute path or a suffix of an indexed path
            if text.endswith("/" + path) or path.endswith("/" + text):
                bump(path, 3.0)
                break
    if request or focus_symbols:
        from engine.coding.repo_index.retrieval import find_symbols, query_words
        for match in re.findall(r"[\w./-]+\.\w{1,5}", request or ""):
            for path in by_path:
                if path == match or path.endswith("/" + match):
                    bump(path, 4.0)
        words = query_words(request or "")
        if words:
            for row in index.query("SELECT path FROM files WHERE stem IN (%s) LIMIT 200" % ",".join("?" * len(words)),
                                   list(words)):
                bump(row["path"], 2.0)
        for weight, row in find_symbols(index, words, list(focus_symbols or []))[:24]:
            bump(row["path"], max(0.5, weight / 4.0))
    return weights


def file_ranks(index, request: str = "", focus_files: list[str] | None = None,
               focus_symbols: list[str] | None = None) -> tuple[dict[str, float], dict[int, float]]:
    """
    ({path: rank scaled so the top file is 1.0}, {symbol id: score scaled the same way}) personalized towards the
    turn; cached per (index version, personalization). Empty dicts when the index has no files.
    """
    graph = graph_for(index)
    if graph.size == 0:
        return {}, {}
    focus = focus_nodes(index, graph, request, focus_files, focus_symbols)
    key = (graph.version, tuple(sorted((node, round(weight, 3)) for node, weight in focus.items())))
    with _lock:
        cached = _ranks.get(key)
        if cached is not None:
            _ranks.move_to_end(key)
    if cached is None:
        rank = personalized_pagerank(graph, focus)
        symbols = symbol_scores(graph, rank)
        cached = (rank, symbols)
        with _lock:
            _ranks[key] = cached
            while len(_ranks) > MAX_CACHED_RANKS:
                _ranks.popitem(last=False)
    rank, symbols = cached
    top = float(rank.max()) or 1.0
    files = {path: float(rank[node]) / top for node, path in enumerate(graph.paths)}
    top_symbol = max(symbols.values(), default=0.0) or 1.0
    return files, {symbol: score / top_symbol for symbol, score in symbols.items()}


def clear_cache() -> None:
    with _lock:
        _graphs.clear()
        _ranks.clear()
        _versions.clear()
