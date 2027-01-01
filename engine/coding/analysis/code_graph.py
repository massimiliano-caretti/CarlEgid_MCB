"""
Multi-hop navigation of the code graph (the code_graph tool, engine/tools/code/graph.py).

One call walks up to MAX_HOPS hops of one relation from a symbol or a file, breadth first, over the repository index
(engine/coding/repo_index: the refs / imports tables), instead of one code_navigation call per hop:

  callers          who calls the seed, then who calls those callers, ...           (refs.target_id -> caller_id)
  callees          what the seed calls, then what those call, ...                  (refs.caller_id -> target_id)
  implementations  classes inheriting from the seed (subclasses, implementations   (refs of kind "inherit")
                   of an interface / trait), then their own subclasses
  imports          project files the seed's file imports, then theirs, ...         (imports.file_id -> target_file_id)
  importers        project files importing the seed's file, then their importers   (imports.target_file_id -> file_id)

References the index could not resolve to one symbol (two functions with the same name, dynamic calls) are listed
once per hop as "by name" candidates, marked as such: the model checks them instead of trusting them.

walk() is pure (a RepoIndex in, a GraphWalk out) and never raises on a well-formed index; the tool adds the language
server fallback (call hierarchy, implementation requests) for projects whose index is disabled or not built yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath

RELATIONS = ("callers", "callees", "implementations", "imports", "importers")
MAX_HOPS = 4
DEFAULT_HOPS = 2
MAX_NODES_PER_HOP = 40            # rows kept per hop (the frontier of the next hop is bounded by the same number)
MAX_SEEDS = 6
QUERY_ROWS = 400


@dataclass
class GraphEdge:
    hop: int
    path: str
    line: int
    name: str            # the node reached (symbol label, or a file path for imports / importers)
    via: str             # the node of the previous hop it was reached from
    unresolved: bool = False


@dataclass
class GraphWalk:
    relation: str
    seeds: list[str] = field(default_factory=list)       # "path:line label" of the seed symbols / files
    edges: list[GraphEdge] = field(default_factory=list)
    truncated: bool = False                              # a hop had more rows than MAX_NODES_PER_HOP
    source: str = "repository index"

    def format(self, max_chars: int = 6000) -> str:
        if not self.edges:
            return ""
        lines: list[str] = []
        for hop in sorted({edge.hop for edge in self.edges}):
            lines.append(f"hop {hop}:")
            for edge in (e for e in self.edges if e.hop == hop):
                where = f"{edge.path}:{edge.line}" if edge.line else edge.path
                mark = "  [by name: unresolved, check it]" if edge.unresolved else ""
                label = "" if edge.name == edge.path else f" {edge.name}"
                lines.append(f"  {where}{label}  <- via {edge.via}{mark}")
        if self.truncated:
            lines.append(f"(some hops had more than {MAX_NODES_PER_HOP} results: narrow the seed or lower hops)")
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars].rsplit("\n", 1)[0] + "\n... (cut: lower hops or pick a narrower seed)"
        return text


def _marks(values) -> str:
    return ",".join("?" * len(values))


def _label(name: str, container: str | None) -> str:
    return f"{container}.{name}" if container else name


def seed_symbols(index, symbol: str) -> list[dict]:
    """Symbols matching a name ("slugify", "Cart.total", "pkg.mod.func"): exact name, qualifier narrows the choice."""
    name = symbol.replace("::", ".").split(".")[-1]
    qualifier = symbol.replace("::", ".")[: -len(name)].rstrip(".")
    rows = index.query("SELECT s.id, s.name, s.container, s.line, s.kind, s.file_id, f.path, f.is_test FROM symbols s "
                       f"JOIN files f ON f.id = s.file_id WHERE s.name = ? LIMIT {QUERY_ROWS}", (name,))
    found = [dict(row) for row in rows]
    if qualifier and found:
        last = qualifier.split(".")[-1]
        narrowed = [row for row in found if (row["container"] or "").split(".")[-1] == last
                    or PurePosixPath(row["path"]).stem == last
                    or PurePosixPath(row["path"]).with_suffix("").as_posix().replace("/", ".").endswith(qualifier)]
        found = narrowed or found
    found.sort(key=lambda row: (row["is_test"], row["path"], row["line"] or 0))   # project code before tests
    return found[:MAX_SEEDS]


def seed_file(index, relative: str) -> dict | None:
    """The indexed file: the exact path first, else the shortest path ending with "/<relative>"."""
    from engine.coding.repo_index.retrieval import like_escape

    relative = relative.replace("\\", "/").removeprefix("./")
    rows = index.query("SELECT id, path FROM files WHERE path = ? OR path LIKE ? ESCAPE '\\' "
                       "ORDER BY path = ? DESC, length(path), path LIMIT 1", (relative, f"%/{like_escape(relative)}", relative))
    return dict(rows[0]) if rows else None


def walk(index, relation: str, symbol: str = "", file: str = "", hops: int = DEFAULT_HOPS) -> GraphWalk:
    """Breadth-first walk of one relation (see the module docstring). hops is clamped to 1..MAX_HOPS."""
    if relation not in RELATIONS:
        raise ValueError(f"unknown relation {relation!r}")
    hops = max(1, min(int(hops or DEFAULT_HOPS), MAX_HOPS))
    result = GraphWalk(relation)
    if relation in ("imports", "importers"):
        files: dict[int, str] = {}
        if file:
            row = seed_file(index, file)
            if row:
                files[row["id"]] = row["path"]
        if symbol and not files:
            for row in seed_symbols(index, symbol):
                files[row["file_id"]] = row["path"]
        result.seeds = list(files.values())
        _walk_files(index, relation, files, hops, result)
        return result
    seeds = seed_symbols(index, symbol) if symbol else []
    if not seeds and file:
        row = seed_file(index, file)
        if row:                                        # a file: its top-level symbols are the seeds
            seeds = [dict(r) for r in index.query(
                "SELECT s.id, s.name, s.container, s.line, s.kind, s.file_id, f.path, f.is_test FROM symbols s "
                "JOIN files f ON f.id = s.file_id WHERE s.file_id = ? AND (s.container IS NULL OR s.container = '') "
                f"ORDER BY s.line LIMIT {MAX_NODES_PER_HOP}", (row["id"],))]
    result.seeds = [f"{row['path']}:{row['line']} {_label(row['name'], row['container'])}" for row in seeds]
    _walk_symbols(index, relation, {row["id"]: _label(row["name"], row["container"]) for row in seeds}, hops, result)
    return result


def _walk_symbols(index, relation: str, frontier: dict[int, str], hops: int, result: GraphWalk) -> None:
    visited = set(frontier)
    names_seen: set[str] = set()
    for hop in range(1, hops + 1):
        if not frontier:
            return
        ids = list(frontier)
        following: dict[int, str] = {}
        rows_kept = 0
        if relation == "callees":
            rows = index.query(
                "SELECT r.caller_id AS origin, r.callee, r.line AS at_line, f.path AS at_path, t.id AS node, t.name, "
                "t.container, t.line, g.path FROM refs r JOIN files f ON f.id = r.file_id "
                "LEFT JOIN symbols t ON t.id = r.target_id LEFT JOIN files g ON g.id = t.file_id "
                f"WHERE r.caller_id IN ({_marks(ids)}) AND r.kind = 'call' ORDER BY r.line LIMIT {QUERY_ROWS}", ids)
        else:
            kind = "inherit" if relation == "implementations" else "call"
            rows = index.query(
                "SELECT r.target_id AS origin, r.callee, r.line, f.path, s.id AS node, s.name, s.container "
                "FROM refs r JOIN files f ON f.id = r.file_id LEFT JOIN symbols s ON s.id = r.caller_id "
                f"WHERE r.target_id IN ({_marks(ids)}) AND r.kind = ? ORDER BY f.path, r.line LIMIT {QUERY_ROWS}",
                [*ids, kind])
        seen_edges: set[tuple] = set()
        for row in rows:
            via = frontier.get(row["origin"], "?")
            if relation == "callees":
                if row["node"] is None:
                    continue                                       # library / builtin call: not in the project
                path, line, name = row["path"], row["line"] or 0, _label(row["name"], row["container"])
            else:
                path, line = row["path"], row["line"] or 0
                name = _label(row["name"], row["container"]) if row["node"] is not None else "<module>"
            key = (path, line, name)
            if key in seen_edges:
                continue
            seen_edges.add(key)
            if rows_kept >= MAX_NODES_PER_HOP:
                result.truncated = True
                break
            rows_kept += 1
            result.edges.append(GraphEdge(hop, path, line, name, via))
            if row["node"] is not None and row["node"] not in visited and len(following) < MAX_NODES_PER_HOP:
                visited.add(row["node"])
                following[row["node"]] = name
        if relation == "callers":
            _unresolved_callers(index, frontier, hop, result, names_seen)
        frontier = following


def _unresolved_callers(index, frontier: dict[int, str], hop: int, result: GraphWalk, names_seen: set[str]) -> None:
    """Calls of the frontier's names the index left unresolved (ambiguous): "by name" candidates, once per name."""
    names = sorted({label.split(".")[-1] for label in frontier.values()} - names_seen)
    if not names:
        return
    names_seen.update(names)
    rows = index.query(
        "SELECT r.callee, r.line, f.path, s.name, s.container FROM refs r JOIN files f ON f.id = r.file_id "
        f"LEFT JOIN symbols s ON s.id = r.caller_id WHERE r.target_id IS NULL AND r.kind = 'call' "
        f"AND r.callee IN ({_marks(names)}) ORDER BY f.path, r.line LIMIT {MAX_NODES_PER_HOP}", names)
    for row in rows:
        caller = _label(row["name"], row["container"]) if row["name"] else "<module>"
        result.edges.append(GraphEdge(hop, row["path"], row["line"] or 0, caller, row["callee"], unresolved=True))


def _walk_files(index, relation: str, frontier: dict[int, str], hops: int, result: GraphWalk) -> None:
    visited = set(frontier)
    for hop in range(1, hops + 1):
        if not frontier:
            return
        ids = list(frontier)
        if relation == "imports":
            sql = ("SELECT DISTINCT i.file_id AS origin, g.id AS node, g.path, MIN(i.line) AS line FROM imports i "
                   "JOIN files g ON g.id = i.target_file_id "
                   f"WHERE i.file_id IN ({_marks(ids)}) AND i.target_file_id != i.file_id GROUP BY i.file_id, g.id "
                   f"ORDER BY g.path LIMIT {QUERY_ROWS}")
        else:
            sql = ("SELECT DISTINCT i.target_file_id AS origin, f.id AS node, f.path, MIN(i.line) AS line FROM imports i "
                   "JOIN files f ON f.id = i.file_id "
                   f"WHERE i.target_file_id IN ({_marks(ids)}) AND i.target_file_id != i.file_id GROUP BY i.target_file_id, f.id "
                   f"ORDER BY f.path LIMIT {QUERY_ROWS}")
        following: dict[int, str] = {}
        kept = 0
        for row in index.query(sql, ids):
            if row["node"] in visited:
                continue
            if kept >= MAX_NODES_PER_HOP:
                result.truncated = True
                break
            kept += 1
            visited.add(row["node"])
            following[row["node"]] = row["path"]
            # the line is where the import statement is: in the seed's file (imports) or in the importer (importers)
            line = (row["line"] or 0) if relation == "importers" else 0
            result.edges.append(GraphEdge(hop, row["path"], line, row["path"], frontier.get(row["origin"], "?")))
        frontier = following
