"""Writing the extracted facts and resolving the references between files (a mixin of RepoIndex, index.py)."""

from __future__ import annotations

import sqlite3
import time
from pathlib import PurePosixPath

from engine.coding.repo_index import extractors
from engine.coding.repo_index.resolver import PathTable, classify_test_file
from engine.storage.sql_transaction import atomic
from engine.coding.repo_index.index_common import (  # noqa: F401
    logger, SCHEMA_VERSION, MAX_FILE_BYTES, MINIFIED_LINE_CHARS, BATCH_FILES, SWEEP_MIN_INTERVAL_S, SWEEP_COST_FACTOR, GIT_CHECK_INTERVAL_S, SCHEMA, content_hash, normalized_name, _Extracted, Progress,
)


class ResolveMixin:
    def _delete_files(self, ids: list[int]) -> set[str]:
        names: set[str] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            marks = ",".join("?" * len(chunk))
            names |= {r[0] for r in self.conn.execute(f"SELECT DISTINCT name FROM symbols WHERE file_id IN ({marks})", chunk)}
            self.conn.execute(f"UPDATE refs SET target_id = NULL WHERE target_id IN "
                              f"(SELECT id FROM symbols WHERE file_id IN ({marks}))", chunk)
            self.conn.execute(f"UPDATE imports SET target_file_id = NULL WHERE target_file_id IN ({marks})", chunk)
            for table in ("symbols", "imports", "refs", "chunks"):
                self.conn.execute(f"DELETE FROM {table} WHERE file_id IN ({marks})", chunk)
            self.conn.execute(f"DELETE FROM files WHERE id IN ({marks})", chunk)
        return names

    def _write_batch(self, batch: list[_Extracted]) -> tuple[list[int], set[str]]:
        changed: list[int] = []
        names: set[str] = set()
        now = time.time()
        with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
            for item in batch:
                row = self.conn.execute("SELECT id FROM files WHERE path = ?", (item.path,)).fetchone()
                if item.facts is None:                        # same content: only the stat changed
                    if row:
                        self.conn.execute("UPDATE files SET mtime = ?, size = ? WHERE id = ?", (item.mtime, item.size, row[0]))
                    continue
                is_test, tested = classify_test_file(item.path)
                pure = PurePosixPath(item.path)
                stem = pure.name[: -len(pure.suffix)] if pure.suffix else pure.name
                values = (extractors.language_of(item.path), item.size, item.mtime, item.digest, int(is_test), tested, stem,
                          item.facts.source, item.skipped or item.facts.error[:200], now)
                if row:
                    file_id = row[0]
                    names |= {r[0] for r in self.conn.execute("SELECT DISTINCT name FROM symbols WHERE file_id = ?", (file_id,))}
                    self.conn.execute("UPDATE refs SET target_id = NULL WHERE target_id IN "
                                      "(SELECT id FROM symbols WHERE file_id = ?)", (file_id,))
                    for table in ("symbols", "imports", "refs", "chunks"):     # chunks: embedded again (semantic.py)
                        self.conn.execute(f"DELETE FROM {table} WHERE file_id = ?", (file_id,))
                    self.conn.execute("UPDATE files SET language=?, size=?, mtime=?, hash=?, is_test=?, tested_stem=?, stem=?, "
                                      "source=?, error=?, indexed_at=? WHERE id=?", (*values, file_id))
                else:
                    file_id = self.conn.execute(
                        "INSERT INTO files(path, language, size, mtime, hash, is_test, tested_stem, stem, source, error, "
                        "indexed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)", (item.path, *values)).lastrowid
                changed.append(file_id)
                qualnames: dict[str, int] = {}
                for symbol in item.facts.symbols:
                    symbol_id = self.conn.execute(
                        "INSERT INTO symbols(file_id, name, name_norm, kind, line, end_line, container, signature, doc, "
                        "exported) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (file_id, symbol.name, normalized_name(symbol.name), symbol.kind, symbol.line, symbol.end_line,
                         symbol.container, symbol.signature, symbol.doc, int(symbol.exported))).lastrowid
                    qualnames.setdefault(symbol.qualname, symbol_id)
                    names.add(symbol.name)
                import_rows = []
                for fact in item.facts.imports:
                    for name in (fact.names or [""]):
                        import_rows.append((file_id, fact.module, name, fact.level, fact.line, int(fact.system)))
                self.conn.executemany("INSERT INTO imports(file_id, module, name, level, line, system) VALUES (?,?,?,?,?,?)",
                                      import_rows)
                self.conn.executemany(
                    "INSERT INTO refs(file_id, caller_id, callee, qualifier, line, kind) VALUES (?,?,?,?,?,?)",
                    [(file_id, qualnames.get(ref.caller), ref.callee, ref.qualifier, ref.line, ref.kind)
                     for ref in item.facts.refs])
        return changed, names

    # ------------------------------------------------------------------ resolution

    def _resolve(self, changed_ids: list[int], affected_names: set[str], table: PathTable, all_imports: bool) -> None:
        with self.lock, atomic(self.conn):          # rolled back on any interruption (CRIT-4)
            files = {r["id"]: (r["path"], r["language"], r["is_test"]) for r in
                     self.conn.execute("SELECT id, path, language, is_test FROM files")}
            path_ids = {path: file_id for file_id, (path, _, _) in files.items()}
            # Imports: of the changed files, or all of them when the set of files changed (new targets may exist)
            if all_imports:
                rows = self.conn.execute("SELECT id, file_id, module, name, level, system FROM imports").fetchall()
            elif changed_ids:
                rows = []
                for start in range(0, len(changed_ids), 500):
                    chunk = changed_ids[start:start + 500]
                    rows += self.conn.execute("SELECT id, file_id, module, name, level, system FROM imports WHERE file_id IN "
                                              f"({','.join('?' * len(chunk))})", chunk).fetchall()
            else:
                rows = []
            updates = []
            cache: dict[tuple, int | None] = {}
            for row in rows:
                info = files.get(row["file_id"])
                if info is None or row["system"]:
                    continue
                # the importer is part of the key except for Go: absolute Python / Java imports pick the closest
                # match to the importer and never the importer itself (review 2026-10-29)
                key = (info[1], "" if info[1] == "go" else info[0], row["module"], row["name"], row["level"])
                if key not in cache:
                    targets = table.resolve(info[1], info[0], row["module"], row["name"] or "", row["level"])
                    cache[key] = path_ids.get(targets[0]) if targets else None      # Go: first file of the package
                updates.append((cache[key], row["id"]))
            self.conn.executemany("UPDATE imports SET target_file_id = ? WHERE id = ?", updates)
            # References: of the changed files + those naming a symbol defined / removed by the change
            ref_rows: list[sqlite3.Row] = []
            if all_imports and (len(changed_ids) > 2000 or not self.complete):
                ref_rows = self.conn.execute("SELECT id, file_id, caller_id, callee, qualifier FROM refs").fetchall()
            else:
                seen: set[int] = set()
                for start in range(0, len(changed_ids), 500):
                    chunk = changed_ids[start:start + 500]
                    for row in self.conn.execute("SELECT id, file_id, caller_id, callee, qualifier FROM refs WHERE file_id IN "
                                                 f"({','.join('?' * len(chunk))})", chunk):
                        seen.add(row["id"])
                        ref_rows.append(row)
                names = sorted(affected_names)
                for start in range(0, len(names), 500):
                    chunk = names[start:start + 500]
                    for row in self.conn.execute("SELECT id, file_id, caller_id, callee, qualifier FROM refs WHERE callee IN "
                                                 f"({','.join('?' * len(chunk))})", chunk):
                        if row["id"] not in seen:
                            ref_rows.append(row)
            self._resolve_refs(ref_rows, files)

    def _resolve_refs(self, rows: list[sqlite3.Row], files: dict[int, tuple]) -> None:
        if not rows:
            return
        candidates: dict[str, list[tuple]] = {}

        def by_name(name: str) -> list[tuple]:
            if name not in candidates:
                candidates[name] = [(r[0], r[1], r[2] or "", r[3]) for r in self.conn.execute(
                    "SELECT id, file_id, container, kind FROM symbols WHERE name = ?", (name,))]
            return candidates[name]

        imports_of: dict[int, tuple[dict[str, set[int]], set[int]]] = {}

        def import_maps(file_id: int) -> tuple[dict[str, set[int]], set[int]]:
            if file_id not in imports_of:
                names: dict[str, set[int]] = {}
                targets: set[int] = set()
                for module, name, target in self.conn.execute(
                        "SELECT module, name, target_file_id FROM imports WHERE file_id = ? AND target_file_id IS NOT NULL",
                        (file_id,)):
                    targets.add(target)
                    if name:
                        names.setdefault(name, set()).add(target)
                    tail = module.replace("::", "/").replace("\\", "/").replace(".", "/").rstrip("/").split("/")[-1]
                    if tail:
                        names.setdefault(tail, set()).add(target)
                imports_of[file_id] = (names, targets)
            return imports_of[file_id]

        containers: dict[int, str] = {}

        def caller_container(caller_id: int | None) -> str:
            if not caller_id:
                return ""
            if caller_id not in containers:
                row = self.conn.execute("SELECT container FROM symbols WHERE id = ?", (caller_id,)).fetchone()
                containers[caller_id] = (row[0] or "") if row else ""
            return containers[caller_id]

        updates = []
        for row in rows:
            options = by_name(row["callee"])
            target = None
            if options:
                target = self._pick(row, options, files, import_maps, caller_container)
            updates.append((target, row["id"]))
        self.conn.executemany("UPDATE refs SET target_id = ? WHERE id = ?", updates)

    @staticmethod
    def _pick(row, options: list[tuple], files: dict[int, tuple], import_maps, caller_container) -> int | None:
        file_id, qualifier = row["file_id"], row["qualifier"] or ""
        names, imported_files = import_maps(file_id)

        def unique(items: list[tuple]) -> int | None:
            return items[0][0] if len(items) == 1 else None

        if qualifier in ("self", "this", "cls", "super", "Self", "static"):
            container = caller_container(row["caller_id"])
            same = [o for o in options if o[1] == file_id and (not container or o[2] == container)]
            return unique(same) or unique([o for o in options if o[1] == file_id])
        if qualifier:
            if qualifier in names:
                return unique([o for o in options if o[1] in names[qualifier]])
            by_class = [o for o in options if o[2] and o[2].split(".")[-1] == qualifier]
            if by_class:
                return unique(by_class)
            code = [o for o in options if not files.get(o[1], ("", "", 0))[2] and o[3] in ("method", "function")]
            return unique(code) if len(options) == 1 or len(code) == 1 else None
        if row["callee"] in names:
            found = unique([o for o in options if o[1] in names[row["callee"]]])
            if found:
                return found
        local = [o for o in options if o[1] == file_id]
        if local:
            top = [o for o in local if not o[2] or o[3] == "class"]
            return unique(local) or unique(top)
        code = [o for o in options if not files.get(o[1], ("", "", 0))[2]]
        if len(code) == 1:
            return code[0][0]
        if len(options) == 1:
            return options[0][0]
        imported = [o for o in options if o[1] in imported_files]
        return unique(imported)

    # ------------------------------------------------------------------ git
