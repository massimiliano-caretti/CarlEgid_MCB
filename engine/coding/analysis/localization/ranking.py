"""Which files are most likely at fault: the project facts and the weighted ranking."""

from __future__ import annotations

import time
from pathlib import Path, PurePosixPath


from engine.coding.analysis.localization.model import (
    FileCandidate,
    Localization,
    MAX_FILES,
    SCAN_MAX_BYTES,
    SCAN_MAX_FILES,
    SCAN_MAX_S,
    SymbolInfo,
    logger,
)
from engine.coding.analysis.localization.frames import (
    _by_name,
    failing_test_ids,
    is_test_path,
    map_to_repo,
    mentioned_files,
    mentioned_symbols,
    parse_stack_frames,
)

# Weights of the signals (a file's score is the sum of its signals)
W_FRAME = 14.0                      # innermost project frame; outer frames decay
W_PATH_MENTION = 10.0
W_DEFINITION = 8.0                  # defines a symbol named in the request / a frame function
W_CALLEE = 6.5                      # defines a function called by a named symbol
W_FAILING_TEST_TARGET = 6.0         # code called by a failing test
W_CALLER = 2.5
W_IMPORTED = 2.0
W_COCHANGE = 1.5
W_SPECTRUM = 12.0                   # top Ochiai score of a file (lines run by the failing tests, not by the passing ones)
W_ARCHIVE = 0.6                     # factor of signals found only in the session archive / older messages
INDEX_KIND_WEIGHTS = {"definition": W_DEFINITION / 10.0, "callee": W_CALLEE / 4.5, "caller": W_CALLER / 6.0,
                      "imported": W_IMPORTED / 2.0, "importer": 0.25, "cochange": W_COCHANGE / 2.0}
TEST_KINDS = {"test"}


# --------------------------------------------------------------------------- #
# Project facts (repository index, or a bounded scan with the same extractors)
# --------------------------------------------------------------------------- #

class ProjectFacts:
    """Definitions and calls of the project: from the repository index when ready, else from a bounded scan."""

    def __init__(self, root: Path, index=None, scan_max_files: int = SCAN_MAX_FILES, scan_max_s: float = SCAN_MAX_S):
        self.root = Path(root).resolve()
        self.index = index
        self.files: list[str] = []
        self.definitions: dict[str, list[SymbolInfo]] = {}     # bare name -> definitions
        self.calls: dict[tuple[str, str], list[str]] = {}       # (path, qualified caller) -> callee names
        self.scanned = False
        self.truncated = False
        if index is not None:
            try:
                self.files = [row["path"] for row in index.query("SELECT path FROM files")]
            except Exception:
                self.index = None
        if self.index is None:
            self._scan(scan_max_files, scan_max_s)

    def _scan(self, max_files: int, max_s: float) -> None:
        from engine.coding.repo_index import extractors
        from engine.coding.repo_index.walker import list_source_files

        started = time.monotonic()
        try:
            files, self.truncated = list_source_files(self.root, max_files)
        except Exception as exc:
            logger.debug("Source files not listed: %s", exc)
            files = []
        self.files = list(files)
        self.scanned = True
        for relative in files:
            if time.monotonic() - started > max_s:
                self.truncated = True
                break
            path = self.root / relative
            try:
                if path.stat().st_size > SCAN_MAX_BYTES:
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            facts = extractors.extract(relative, text, use_tree_sitter=False)
            for symbol in facts.symbols:
                if symbol.kind in ("const", "module", "impl"):
                    continue
                self.definitions.setdefault(symbol.name, []).append(SymbolInfo(
                    relative, symbol.qualname, symbol.kind, symbol.line, symbol.end_line, symbol.signature, symbol.doc))
            for ref in facts.refs:
                self.calls.setdefault((relative, ref.caller), []).append(ref.callee)

    def define(self, name: str) -> list[SymbolInfo]:
        bare = name.split(".")[-1].split("::")[-1]
        if self.index is not None:
            try:
                rows = self.index.query(
                    "SELECT s.name, s.kind, s.line, s.end_line, s.container, s.signature, s.doc, f.path FROM symbols s "
                    "JOIN files f ON f.id = s.file_id WHERE s.name = ? AND s.kind NOT IN ('const', 'module', 'impl') "
                    "LIMIT 40", (bare,))
            except Exception:
                rows = []
            return [SymbolInfo(r["path"], f"{r['container']}.{r['name']}" if r["container"] else r["name"], r["kind"],
                               r["line"], r["end_line"], r["signature"] or "", r["doc"] or "") for r in rows]
        found = self.definitions.get(bare, [])
        qualifier = name[: -len(bare)].rstrip(".:") if name != bare else ""
        if qualifier:
            exact = [s for s in found if s.name.endswith(f"{qualifier.split('.')[-1]}.{bare}")]
            return exact or found
        return found

    def callees(self, symbol: SymbolInfo) -> list[str]:
        """Names called inside a symbol (resolved later with define())."""
        if self.index is not None:
            try:
                rows = self.index.query(
                    "SELECT DISTINCT r.callee FROM refs r JOIN symbols s ON s.id = r.caller_id JOIN files f ON f.id = s.file_id "
                    "WHERE f.path = ? AND s.line = ? AND s.name = ? LIMIT 80",
                    (symbol.path, symbol.start, symbol.name.split(".")[-1]))
                return [r["callee"] for r in rows]
            except Exception:
                return []
        return list(dict.fromkeys(self.calls.get((symbol.path, symbol.name), [])))

    def callers_of(self, name: str) -> list[tuple[str, str]]:
        """(path, caller) pairs calling a bare name (scan only; the index path uses related())."""
        bare = name.split(".")[-1]
        return [(path, caller) for (path, caller), callees in self.calls.items() if bare in callees][:40]

    def symbols_of(self, path: str) -> list[SymbolInfo]:
        """Symbols of one file, read fresh from the file (the index may lag behind the edits of the turn)."""
        from engine.coding.repo_index import extractors

        try:
            text = (self.root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        facts = extractors.extract(path, text, use_tree_sitter=False)
        return [SymbolInfo(path, s.qualname, s.kind, s.line, max(s.end_line, s.line), s.signature, s.doc)
                for s in facts.symbols if s.kind not in ("const", "module")]


def project_facts(root: Path, wait_s: float = 1.0) -> ProjectFacts:
    """Facts from the repository index when it is ready within wait_s, else from a bounded scan."""
    index = None
    try:
        from engine.coding import repo_index
        index = repo_index.ready_index(root, wait_s=wait_s) if repo_index.enabled() else None
    except Exception as exc:
        logger.debug("Repository index not available for localization: %s", exc)
    return ProjectFacts(root, index)


# --------------------------------------------------------------------------- #
# Step 1: files
# --------------------------------------------------------------------------- #

def rank_files(root: Path, request: str, facts: ProjectFacts, context_texts: list[str] | None = None,
               archive_texts: list[str] | None = None) -> Localization:
    """Deterministic ranking of the candidate files (and the related tests) for a request."""
    result = Localization(request=request[:2000])
    candidates: dict[str, FileCandidate] = {}
    tests: dict[str, float] = {}
    by_name = _by_name(facts.files)

    def candidate(path: str) -> FileCandidate:
        return candidates.setdefault(path, FileCandidate(path))

    def add(path: str, score: float, reason: str, line: int = 0) -> None:
        if not path:
            return
        if is_test_path(path):
            tests[path] = tests.get(path, 0.0) + score
            return
        candidate(path).add(score, reason, line)

    # Stack traces: the request first, then the recent messages / tool outputs, then the session archive
    frame_functions: list[tuple[str, str, float]] = []
    for texts, factor, source in (([request], 1.0, "frames"), (context_texts or [], 0.8, "messages"),
                                  (archive_texts or [], W_ARCHIVE, "archive")):
        found = 0
        for text in texts:
            for frame in parse_stack_frames(text):
                frame.path = map_to_repo(frame.file, root, facts.files, by_name)
                if not frame.path or len(result.frames) >= 60:
                    continue
                found += 1
                result.frames.append(frame)
                decay = 1.0 / (1.0 + 0.6 * frame.rank)
                where = f"line {frame.line}" + (f" in {frame.function}" if frame.function else "")
                add(frame.path, W_FRAME * decay * factor, f"stack frame ({where})", frame.line)
                if frame.function:
                    frame_functions.append((frame.path, frame.function, decay * factor))
        if found:
            result.sources.append(source)
    # Failing tests: the test file and the code its test calls
    failing = failing_test_ids("\n".join([request, *(context_texts or [])]))
    result.failing_tests = failing[:10]
    for test_id in failing[:10]:
        file = test_id.split("::")[0]
        path = map_to_repo(file, root, facts.files, by_name) if "." in PurePosixPath(file).name else ""
        # A bare test file ("FAILED tests/test_a.py", a jest file) names no test function: its suffix is not one
        name = "" if path and "::" not in test_id else test_id.split("::")[-1].split("[")[0].split(".")[-1]
        if path:
            tests[path] = tests.get(path, 0.0) + 10.0
        for symbol in [s for s in (facts.define(name) if name else []) if not path or s.path == path][:2]:
            tests.setdefault(symbol.path, 10.0)
            for callee in facts.callees(symbol)[:12]:
                for target in facts.define(callee)[:3]:
                    add(target.path, W_FAILING_TEST_TARGET, f"called by the failing test {name}")
        if "tests" not in result.sources:
            result.sources.append("tests")
    # Files and symbols named in the request
    named_files = []
    for raw in mentioned_files(request):
        path = map_to_repo(raw, root, facts.files, by_name)
        if path:
            named_files.append(path)
            add(path, W_PATH_MENTION, "named in the request")
    named_symbols = mentioned_symbols(request)
    mentioned = bool(named_files or named_symbols)    # before the frame functions join the seeds
    for path, function, factor in frame_functions:
        if function not in named_symbols and not function.startswith("<") and function not in ("main", "main.main"):
            named_symbols.append(function)
    seeds: list[SymbolInfo] = []
    for name in named_symbols[:16]:
        definitions = facts.define(name)
        if not definitions or len(definitions) > 8:
            continue                                   # unknown or too common a name
        for symbol in definitions:
            weight = W_DEFINITION / max(1, len(definitions)) ** 0.5
            add(symbol.path, weight, f"defines {symbol.name}")
            seeds.append(symbol)
    if mentioned:
        result.sources.append("mentions")
    # One call below the named symbols (the bug often lives in a callee), one above (callers)
    for seed in seeds[:10]:
        for callee in facts.callees(seed)[:20]:
            definitions = facts.define(callee)
            if not definitions or len(definitions) > 4:
                continue
            for target in definitions:
                if (target.path, target.name) == (seed.path, seed.name):
                    continue
                add(target.path, W_CALLEE / len(definitions), f"{target.name} is called by {seed.name}")
        if facts.index is None:
            for path, caller in facts.callers_of(seed.name)[:8]:
                add(path, W_CALLER, f"{caller or '<module>'} calls {seed.name}")
    # Repository index: callers, imports, tests and co-change around the seeds (RepoGraph-style k-hop context)
    if facts.index is not None:
        try:
            from engine.coding.repo_index.retrieval import related
            context = related(facts.index, query=request[:1500], symbols=named_symbols[:10],
                              files=named_files + [f.path for f in result.frames[:4]], hops=2, limit=60)
            for item in context.items:
                if item.kind in TEST_KINDS:
                    tests[item.path] = tests.get(item.path, 0.0) + item.score * 0.2
                    continue
                weight = INDEX_KIND_WEIGHTS.get(item.kind, 0.3)
                if item.kind == "definition" and item.name and any(item.path == s.path for s in seeds):
                    weight *= 0.3                       # already counted above
                reason = {"caller": f"{item.name or 'code'} {item.detail}".strip(),
                          "callee": f"{item.name} is called by a named symbol", "cochange": item.detail,
                          "imported": "imported by a named file", "importer": "imports a named file",
                          "definition": f"defines {item.name}" if item.name else "named in the request"}.get(item.kind, item.kind)
                add(item.path, min(item.score, 12.0) * weight * 0.5, reason)
            result.sources.append("index")
        except Exception as exc:
            logger.debug("Index retrieval for localization failed: %s", exc)
    elif facts.scanned:
        result.sources.append("scan")
    ranked = sorted(candidates.values(), key=lambda c: (-c.score, c.path))
    result.files = [c for c in ranked if c.score > 0][:MAX_FILES]
    result.tests = [path for path, _ in sorted(tests.items(), key=lambda item: (-item[1], item[0]))][:6]
    return result


def _file_reason(result: Localization, path: str) -> str:
    candidate = next((c for c in result.files if c.path == path), None)
    return ", ".join(candidate.reasons[:2]) if candidate else ""
