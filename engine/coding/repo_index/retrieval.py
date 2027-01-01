"""
Retrieval by semantic impact over the repository index.

Given a request text, symbol names and/or files, `related()` returns a ranked context:

  definition   the symbols named (exactly, by normalized name, or partially) and the seed files
  caller       code calling the seed symbols (k hops, decaying)
  callee       what the seed symbols call (resolved to project symbols)
  test         tests linked to the seeds (they call the symbols, import the files, or are named after them)
  cochange     files frequently changed together with the seed files (git history)
  importer     files importing the seed files; imported: files the seeds import
  semantic     code similar in meaning to a question (embeddings, semantic.py; fused by find_related with RRF)

Scores add up per (kind, path, symbol); `file_scores()` folds them per file (used by the repo map).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.repo_index.index import RepoIndex, normalized_name
from engine.coding.repo_index.resolver import module_name

MAX_SEED_SYMBOLS = 12
MAX_ROWS = 200
STOPWORDS = {
    # English
    "the", "and", "for", "with", "that", "this", "from", "into", "when", "where", "what", "which", "how", "why", "not",
    "are", "was", "has", "have", "does", "can", "should", "would", "could", "will", "all", "any", "add", "make", "use",
    "fix", "bug", "code", "file", "files", "function", "method", "class", "please", "also", "need", "want", "work",
    "works", "working", "change", "update", "new", "test", "tests", "find", "show", "about", "there", "their", "then",
    "them", "they", "you", "your", "our", "its", "one", "two", "some", "more", "only", "just", "like", "but", "get",
    # Italian (user requests are often in Italian)
    "il", "lo", "la", "gli", "le", "di", "del", "della", "dei", "delle", "che", "non", "per", "con", "una", "uno",
    "nel", "nella", "sul", "sulla", "funziona", "metodo", "funzione", "classe", "aggiungi", "correggi", "come", "dove",
    "quando", "anche", "questo", "questa", "codice", "errore", "fai", "sono", "alla", "allo",
}
KIND_WEIGHT = {"definition": 1.0, "caller": 0.6, "callee": 0.45, "test": 0.5, "cochange": 0.3, "importer": 0.35,
               "imported": 0.25}
KIND_TITLES = (("definition", "Definitions"), ("semantic", "Similar code (by meaning)"), ("caller", "Callers"), ("callee", "Callees"), ("test", "Related tests"),
               ("importer", "Imported by"), ("imported", "Imports"), ("cochange", "Changed together (git history)"))


@dataclass
class RelatedItem:
    kind: str
    path: str
    line: int = 0
    name: str = ""
    detail: str = ""
    score: float = 0.0


@dataclass
class RelatedContext:
    seeds: list[str] = field(default_factory=list)
    items: list[RelatedItem] = field(default_factory=list)

    def of_kind(self, kind: str) -> list[RelatedItem]:
        return [item for item in self.items if item.kind == kind]

    def file_scores(self) -> dict[str, float]:
        scores: dict[str, float] = {}
        for item in self.items:
            scores[item.path] = scores.get(item.path, 0.0) + item.score
        return scores

    def format(self, max_per_kind: int = 8, max_chars: int = 4000) -> str:
        if not self.items:
            return ""
        blocks: list[str] = []
        for kind, title in KIND_TITLES:
            items = sorted(self.of_kind(kind), key=lambda i: -i.score)[:max_per_kind]
            if not items:
                continue
            lines = []
            for item in items:
                where = f"{item.path}:{item.line}" if item.line else item.path
                text = f"  {where}"
                if item.name:
                    text += f"  {item.name}"
                if item.detail:
                    text += f"  — {item.detail}"
                lines.append(text[:220])
            blocks.append(f"{title}:\n" + "\n".join(lines))
        text = "\n".join(blocks)
        return text if len(text) <= max_chars else text[:max_chars].rsplit("\n", 1)[0] + "\n  ..."


def query_words(text: str) -> list[str]:
    """Identifiers and meaningful words of a request (code-ish tokens first)."""
    words: list[str] = []
    for token in re.findall(r"[A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)*", text or ""):
        for part in token.split("."):
            if len(part) >= 3 and part.lower() not in STOPWORDS and part not in words:
                words.append(part)
    return words[:40]


class _Collector:
    def __init__(self):
        self.items: dict[tuple, RelatedItem] = {}

    def add(self, kind: str, path: str, line: int, name: str, detail: str, score: float) -> None:
        key = (kind, path, name if name else line)
        current = self.items.get(key)
        if current is None:
            self.items[key] = RelatedItem(kind, path, line, name, detail, score)
        else:
            current.score += score * 0.5
            if not current.line and line:
                current.line = line


def _marks(values) -> str:
    return ",".join("?" * len(values))


def like_escape(text: str) -> str:
    """`text` matched literally by LIKE ... ESCAPE '\\' ("_" and "%" are wildcards otherwise: my_mod.py ~ myXmod.py)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _symbol_label(row) -> str:
    container = row["container"] or ""
    return f"{container}.{row['name']}" if container else row["name"]


def find_symbols(index: RepoIndex, words: list[str], exact_names: list[str]) -> list[tuple[float, object]]:
    """(weight, symbol row) for the names given exactly and the words of a request."""
    found: dict[int, tuple[float, object]] = {}
    columns = ("SELECT s.id, s.name, s.kind, s.line, s.end_line, s.container, s.signature, s.doc, s.exported, "
               "s.file_id, f.path, f.is_test FROM symbols s JOIN files f ON f.id = s.file_id")

    def keep(weight: float, row) -> None:
        if row["id"] not in found or found[row["id"]][0] < weight:
            found[row["id"]] = (weight, row)

    for raw in exact_names:
        name = raw.split(".")[-1].split("::")[-1]
        qualifier = raw[: -len(name)].rstrip(".:") if raw != name else ""
        rows = index.query(f"{columns} WHERE s.name = ? LIMIT {MAX_ROWS}", (name,))
        if not rows:
            rows = index.query(f"{columns} WHERE s.name_norm = ? LIMIT {MAX_ROWS}", (normalized_name(name),))
        for row in rows:
            weight = 10.0
            if qualifier:
                container = (row["container"] or "").split(".")[-1]
                in_module = module_name(row["path"]).endswith(qualifier) or Path(row["path"]).stem == qualifier.split(".")[-1]
                weight = 12.0 if container == qualifier.split(".")[-1] or in_module else 6.0
            keep(weight - (2.0 if row["is_test"] else 0.0), row)
    for word in words:
        norm = normalized_name(word)
        if len(norm) < 3:
            continue
        rows = index.query(f"{columns} WHERE s.name_norm = ? LIMIT {MAX_ROWS}", (norm,))
        for row in rows:
            keep((8.0 if row["name"] == word else 7.0) - (2.0 if row["is_test"] else 0.0), row)
        if not rows and len(norm) >= 4 and len(found) < MAX_SEED_SYMBOLS * 3:
            for row in index.query(f"{columns} WHERE s.name_norm LIKE ? AND s.kind != 'const' LIMIT 60", (f"%{norm}%",)):
                keep(2.5 - (1.0 if row["is_test"] else 0.0), row)
    ranked = sorted(found.values(), key=lambda item: (-item[0], item[1]["path"], item[1]["line"]))
    return ranked


def related(index: RepoIndex, query: str = "", symbols: list[str] | None = None, files: list[str] | None = None,
            hops: int = 2, limit: int = 40) -> RelatedContext:
    """Ranked context around the seeds (see the module docstring)."""
    symbols = [s for s in (symbols or []) if s]
    words = query_words(query)
    collector = _Collector()
    context = RelatedContext(seeds=[*symbols, *(files or []), *words[:8]])
    # Seed symbols
    seed_rows = find_symbols(index, words, symbols)[:MAX_SEED_SYMBOLS]
    seed_ids: dict[int, float] = {}
    seed_files: dict[int, float] = {}
    for weight, row in seed_rows:
        seed_ids[row["id"]] = weight
        seed_files[row["file_id"]] = max(seed_files.get(row["file_id"], 0.0), weight * 0.5)
        doc = f" — {row['doc']}" if row["doc"] else ""
        collector.add("definition", row["path"], row["line"], _symbol_label(row), f"{row['signature'] or ''}{doc}"[:160],
                      weight * KIND_WEIGHT["definition"])
    # Seed files (given, or named in the request)
    named = list(files or [])
    lowered = (query or "").lower()
    if lowered:
        for word in words[:20]:
            for row in index.query("SELECT path FROM files WHERE stem = ? LIMIT 5", (word,)):
                if row["path"] not in named:
                    named.append(row["path"])
        for match in re.findall(r"[\w./-]+\.\w{1,5}", query or ""):
            for row in index.query("SELECT path FROM files WHERE path = ? OR path LIKE ? ESCAPE '\\' "
                                   "ORDER BY path = ? DESC, length(path) LIMIT 3", (match, f"%/{like_escape(match)}", match)):
                if row["path"] not in named:
                    named.append(row["path"])
    for path in named:
        row = index.query("SELECT id, path FROM files WHERE path = ?", (path,))
        if row:
            seed_files[row[0]["id"]] = max(seed_files.get(row[0]["id"], 0.0), 8.0)
            collector.add("definition", path, 0, "", "file", 8.0)
    # Callers (k hops) and callees
    frontier = dict(seed_ids)
    hop_tests: list[tuple[str, int, str, float]] = []
    decay = 1.0
    visited = set(frontier)
    for hop in range(max(1, hops)):
        if not frontier:
            break
        ids = list(frontier)[:100]
        rows = index.query(
            "SELECT r.file_id, r.line, r.caller_id, r.target_id, f.path, f.is_test, s.name AS caller, s.container AS caller_container, "
            "t.name AS target FROM refs r JOIN files f ON f.id = r.file_id LEFT JOIN symbols s ON s.id = r.caller_id "
            f"JOIN symbols t ON t.id = r.target_id WHERE r.target_id IN ({_marks(ids)}) LIMIT {MAX_ROWS}", ids)
        following: dict[int, float] = {}
        for row in rows:
            base = frontier.get(row["target_id"], 1.0)
            caller = (f"{row['caller_container']}.{row['caller']}" if row["caller_container"] else row["caller"]) or "<module>"
            collector.add("caller", row["path"], row["line"], caller, f"calls {row['target']}",
                          base * KIND_WEIGHT["caller"] * decay)
            if row["is_test"] and hop:
                hop_tests.append((row["path"], row["line"], f"calls {row['target']} (indirectly)", decay))
            if row["caller_id"] and row["caller_id"] not in visited:
                visited.add(row["caller_id"])
                following[row["caller_id"]] = max(following.get(row["caller_id"], 0.0), base * 0.5)
        if hop == 0:
            callees = index.query(
                "SELECT DISTINCT r.caller_id, t.id, t.name, t.container, t.line, t.signature, f.path FROM refs r "
                "JOIN symbols t ON t.id = r.target_id JOIN files f ON f.id = t.file_id "
                f"WHERE r.caller_id IN ({_marks(ids)}) AND t.id NOT IN ({_marks(ids)}) LIMIT {MAX_ROWS}", ids + ids)
            for row in callees:
                base = frontier.get(row["caller_id"], 1.0)
                collector.add("callee", row["path"], row["line"], _symbol_label(row), (row["signature"] or "")[:120],
                              base * KIND_WEIGHT["callee"])
        frontier = following
        decay *= 0.4
    # Tests linked to the seeds
    symbol_ids = list(seed_ids)[:100]
    file_ids = list(seed_files)[:100]
    tests: dict[str, tuple[float, str, int]] = {}

    def add_test(path: str, score: float, reason: str, line: int = 0) -> None:
        current = tests.get(path)
        if current is None or current[0] < score:
            tests[path] = (score, reason, line)

    if symbol_ids:
        for row in index.query(
                "SELECT f.path, MIN(r.line) AS line, t.name FROM refs r JOIN files f ON f.id = r.file_id "
                "JOIN symbols t ON t.id = r.target_id "
                f"WHERE f.is_test = 1 AND r.target_id IN ({_marks(symbol_ids)}) GROUP BY f.path, t.name LIMIT {MAX_ROWS}",
                symbol_ids):
            add_test(row["path"], 6.0, f"calls {row['name']}", row["line"])
    if file_ids:
        for row in index.query(
                "SELECT DISTINCT f.path, i.line, g.path AS target FROM imports i JOIN files f ON f.id = i.file_id "
                f"JOIN files g ON g.id = i.target_file_id WHERE f.is_test = 1 AND i.target_file_id IN ({_marks(file_ids)}) "
                f"LIMIT {MAX_ROWS}", file_ids):
            add_test(row["path"], 4.0, f"imports {row['target']}", row["line"])
        for row in index.query(
                "SELECT t.path, f.path AS target FROM files f JOIN files t ON t.tested_stem = f.stem AND t.is_test = 1 "
                f"WHERE f.id IN ({_marks(file_ids)}) LIMIT {MAX_ROWS}", file_ids):
            add_test(row["path"], 3.0, f"named after {row['target']}")
    for path, line, reason, factor in hop_tests:
        add_test(path, 6.0 * max(factor, 0.4), reason, line)
    for path, (score, reason, line) in tests.items():
        collector.add("test", path, line, "", reason, score * KIND_WEIGHT["test"] * 2)
    # Imports around the seed files and co-change
    if file_ids:
        paths = [r["path"] for r in index.query(f"SELECT path FROM files WHERE id IN ({_marks(file_ids)})", file_ids)]
        for row in index.query(
                "SELECT DISTINCT f.path, g.path AS target FROM imports i JOIN files f ON f.id = i.file_id "
                f"JOIN files g ON g.id = i.target_file_id WHERE i.target_file_id IN ({_marks(file_ids)}) AND f.is_test = 0 "
                f"AND i.file_id != i.target_file_id LIMIT {MAX_ROWS}", file_ids):
            collector.add("importer", row["path"], 0, "", f"imports {row['target']}", 3.0 * KIND_WEIGHT["importer"] * 2)
        for row in index.query(
                "SELECT DISTINCT g.path, f.path AS source FROM imports i JOIN files f ON f.id = i.file_id "
                f"JOIN files g ON g.id = i.target_file_id WHERE i.file_id IN ({_marks(file_ids)}) AND g.is_test = 0 "
                f"AND i.file_id != i.target_file_id LIMIT {MAX_ROWS}", file_ids):
            collector.add("imported", row["path"], 0, "", f"imported by {row['source']}", 2.0 * KIND_WEIGHT["imported"] * 2)
        if paths:
            rows = index.query(
                f"SELECT a, b, count FROM cochange WHERE a IN ({_marks(paths)}) OR b IN ({_marks(paths)}) "
                f"ORDER BY count DESC LIMIT {MAX_ROWS}", paths + paths)
            for row in rows:
                other, source = (row["b"], row["a"]) if row["a"] in paths else (row["a"], row["b"])
                if other in paths:
                    continue
                collector.add("cochange", other, 0, "", f"changed together with {source} in {row['count']} commits",
                              (2.0 + min(row["count"], 6) * 0.5) * KIND_WEIGHT["cochange"] * 2)
    items = sorted(collector.items.values(), key=lambda i: -i.score)
    context.items = items[:limit] if limit else items
    return context

