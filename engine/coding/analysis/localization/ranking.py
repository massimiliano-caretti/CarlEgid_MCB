"""Which files are most likely at fault: the project facts and the weighted ranking."""

from __future__ import annotations

import math
import re
import time
from pathlib import Path, PurePosixPath


from engine.coding.analysis.localization.model import (
    CODE_SUFFIXES,
    FileCandidate,
    Localization,
    MAX_FILES,
    POOL_FILES,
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
# CA-1 (scripts/bench/localization_bench.py): what a request in plain words carries (a package named as a word,
# the readers of a CONSTANT it names, a file named by its words, the words without the index, a file not to change)
W_FOLDER = 3.0                      # the files of a package / folder named in the request, spread over them
FOLDER_MAX_FILES = 40               # a folder with more code files says too little
GENERIC_FOLDERS = {"src", "lib", "libs", "app", "apps", "pkg", "packages", "internal", "cmd", "test", "tests", "docs",
                   "bin", "scripts", "source", "main", "java", "python", "code", "core", "common", "modules", "module"}
W_WORD = 3.2                        # scan only: defines a symbol whose name is a word of the request (the index's
                                    # related() weighs the same match 8 x 0.8 x 0.5)
W_READER = 4.0                      # reads a constant the request names ("PRICE_CACHE_TTL_MINUTES is ignored")
READER_MAX_FILES, READER_MAX_S, READER_MAX_BYTES, READER_GIT_S = 1500, 0.3, 300_000, 2.0
W_PATH_WORDS = 5.0                  # a file named with two words of the request or more ("ldap client")
CONSTANT = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
# Files reached through a link, not named: their links add up with less and less weight. A file everything uses
# (sklearn/base.py) collected 24 points of helpers called by `LogisticRegression`, whose own file had 7
NEAR_KINDS = frozenset({"callee", "caller", "index_callee", "index_caller", "index_imported", "index_importer",
                        "index_cochange", "index_other"})
NEAR_FULL = W_CALLEE                # the links of one file count in full up to here (one direct call)...
NEAR_SCALE = 4.0                    # ... and add this much more at most, however many they are
W_ERROR_CLASS = 0.3                 # factor of the definition of a named exception: who raises it is the place
ERROR_CLASS = re.compile(r"(?:Error|Exception|Warning)$")
PROTECTED_FACTOR = 0.2              # a file the request says not to change: context for the edit, not its place
PROTECTED_REASON = "the request says not to change it"
_CODE = frozenset(CODE_SUFFIXES.split("|"))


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
        self._rows: dict[tuple[str, str], list] = {}           # answers of the index, asked again and again by the searches
        self._parsed: dict[str, tuple[tuple[int, int], list[SymbolInfo]]] = {}     # path -> (mtime and size, symbols)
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
            if (known := self._rows.get(("define", bare))) is not None:
                return list(known)
            try:
                rows = self.index.query(
                    "SELECT s.name, s.kind, s.line, s.end_line, s.container, s.signature, s.doc, f.path FROM symbols s "
                    "JOIN files f ON f.id = s.file_id WHERE s.name = ? AND s.kind NOT IN ('const', 'module', 'impl') "
                    "LIMIT 40", (bare,))
            except Exception:
                return []
            found = [SymbolInfo(r["path"], f"{r['container']}.{r['name']}" if r["container"] else r["name"], r["kind"],
                                r["line"], r["end_line"], r["signature"] or "", r["doc"] or "") for r in rows]
            self._rows["define", bare] = found
            return list(found)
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

    def member_calls(self, symbol: SymbolInfo) -> list[str]:
        """What the methods of a class call, in the order of the file."""
        if self.index is not None:
            try:
                rows = self.index.query(
                    "SELECT r.callee FROM refs r JOIN symbols s ON s.id = r.caller_id JOIN files f ON f.id = s.file_id "
                    "WHERE f.path = ? AND s.container = ? ORDER BY s.line LIMIT 400", (symbol.path, symbol.name))
                return list(dict.fromkeys(row["callee"] for row in rows))
            except Exception:
                return []
        return [name for member in self.symbols_of(symbol.path) if member.name.startswith(symbol.name + ".")
                for name in self.callees(member)]

    def callers_of(self, name: str) -> list[tuple[str, str]]:
        """(path, caller) pairs calling a bare name."""
        bare = name.split(".")[-1]
        if self.index is not None:
            if (known := self._rows.get(("callers", bare))) is not None:
                return list(known)
            try:
                rows = self.index.query(
                    "SELECT DISTINCT f.path, s.name, s.container FROM refs r JOIN symbols s ON s.id = r.caller_id "
                    "JOIN files f ON f.id = s.file_id WHERE r.callee = ? LIMIT 40", (bare,))
            except Exception:
                return []
            pairs = [(r["path"], f"{r['container']}.{r['name']}" if r["container"] else r["name"]) for r in rows]
            self._rows["callers", bare] = pairs
            return list(pairs)
        return [(path, caller) for (path, caller), callees in self.calls.items() if bare in callees][:40]

    def symbols_of(self, path: str) -> list[SymbolInfo]:
        """Symbols of one file, read fresh from the file (the index may lag behind the edits of the turn)."""
        from engine.coding.repo_index import extractors

        try:
            state = (self.root / path).stat()
            stamp = (state.st_mtime_ns, state.st_size)
            if (known := self._parsed.get(path)) is not None and known[0] == stamp:
                return list(known[1])                  # the same file, asked up to seven times in one localization
            text = (self.root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        facts = extractors.extract(path, text, use_tree_sitter=False)
        symbols = [SymbolInfo(path, s.qualname, s.kind, s.line, max(s.end_line, s.line), s.signature, s.doc)
                   for s in facts.symbols if s.kind not in ("const", "module")]
        self._parsed[path] = (stamp, symbols)
        return list(symbols)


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
    signals: dict[str, dict[str, float]] = {}           # LAB-4: each file's score per signal (recorded, never shown)
    by_name = _by_name(facts.files)

    def candidate(path: str) -> FileCandidate:
        return candidates.setdefault(path, FileCandidate(path))

    def add(path: str, score: float, reason: str, line: int = 0, kind: str = "other") -> None:
        if not path:
            return
        if is_test_path(path):
            tests[path] = tests.get(path, 0.0) + score
            return
        candidate(path).add(score, reason, line)
        bucket = signals.setdefault(path, {})
        bucket[kind] = bucket.get(kind, 0.0) + score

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
                add(frame.path, W_FRAME * decay * factor, f"stack frame ({where})", frame.line, "frame")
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
                    add(target.path, W_FAILING_TEST_TARGET, f"called by the failing test {name}", kind="failing_test")
        if "tests" not in result.sources:
            result.sources.append("tests")
    # Files and symbols named in the request
    named_files = []
    for raw in mentioned_files(request):
        path = map_to_repo(raw, root, facts.files, by_name)
        if path:
            named_files.append(path)
            add(path, W_PATH_MENTION, "named in the request", kind="path_mention")
    named_symbols = mentioned_symbols(request)
    mentioned = bool(named_files or named_symbols)    # before the frame functions join the seeds
    for path, weight, folder in _folder_files(request, facts):
        add(path, weight, f"in {folder}/, named in the request", kind="folder")
        mentioned = True
    for path, weight, name in _constant_readers(root, facts, request):
        add(path, weight, f"reads {name}, named in the request", kind="reader")
    for path, weight, words in _path_words(request, facts):
        add(path, weight, f"its name: {words}", kind="path_words")
        mentioned = True
    by_word: list[SymbolInfo] = []                      # defined under a word of the request, not under a name it gives
    if facts.index is None:
        for symbol, weight in _word_definitions(request, facts, named_symbols):
            by_word.append(symbol)
            add(symbol.path, weight, f"defines {symbol.name} (a word of the request)", kind="word")
            mentioned = True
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
            if ERROR_CLASS.search(symbol.name):
                weight *= W_ERROR_CLASS
            add(symbol.path, weight, f"defines {symbol.name}", kind="definition")
            seeds.append(symbol)
    if mentioned:
        result.sources.append("mentions")
    # One call below the named symbols (the bug often lives in a callee), one above (callers)
    for seed in seeds[:10]:
        for callee in facts.callees(seed)[:20]:
            definitions = facts.define(callee)
            if not definitions or len(definitions) > 4:
                continue
            specific = _specific(facts, callee)
            for target in definitions:
                if (target.path, target.name) == (seed.path, seed.name):
                    continue
                add(target.path, W_CALLEE * specific / len(definitions), f"{target.name} is called by {seed.name}",
                    kind="callee")
        if facts.index is None:
            for path, caller in facts.callers_of(seed.name)[:8]:
                add(path, W_CALLER, f"{caller or '<module>'} calls {seed.name}", kind="caller")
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
                if item.kind == "definition" and item.name and len(by_word) < 10:
                    by_word += [s for s in facts.define(item.name) if s.path == item.path][:1]
                if item.kind == "definition" and item.name and any(item.path == s.path for s in seeds):
                    weight *= W_ERROR_CLASS if ERROR_CLASS.search(item.name) else 0.3        # already counted above
                reason = {"caller": f"{item.name or 'code'} {item.detail}".strip(),
                          "callee": f"{item.name} is called by a named symbol", "cochange": item.detail,
                          "imported": "imported by a named file", "importer": "imports a named file",
                          "definition": f"defines {item.name}" if item.name else "named in the request"}.get(item.kind, item.kind)
                add(item.path, min(item.score, 12.0) * weight * 0.5, reason,
                    kind=f"index_{item.kind}" if item.kind in INDEX_KIND_WEIGHTS else "index_other")
            result.sources.append("index")
        except Exception as exc:
            logger.debug("Index retrieval for localization failed: %s", exc)
    elif facts.scanned:
        result.sources.append("scan")
    from engine.coding.analysis.localization import reach
    result.reached = reach.reached(facts, request, seeds or by_word)       # farther than one call, only what the request speaks of
    counted: set[str] = set()
    for item in result.reached:                                 # from a mere word of the request: half as sure
        if item.symbol.path in counted:                         # many helpers in one file are not more evidence
            continue
        counted.add(item.symbol.path)
        add(item.symbol.path, item.score * (1.0 if seeds else 0.5), item.reason, kind="reached")
    _saturate_links(candidates, signals)
    for path in _protected(request, root, facts.files, by_name):
        if path in candidates:
            candidates[path].score *= PROTECTED_FACTOR
            candidates[path].reasons.insert(0, PROTECTED_REASON)
            result.factors[path] = PROTECTED_FACTOR
    ranked = sorted(candidates.values(), key=lambda c: (-c.score, c.path))
    result.files = [c for c in ranked if c.score > 0][:MAX_FILES]
    result.pool = [c for c in ranked if c.score > 0][:POOL_FILES]
    result.signals = {c.path: signals.get(c.path, {}) for c in result.pool}
    result.tests = [path for path, _ in sorted(tests.items(), key=lambda item: (-item[1], item[0]))][:6]
    return result


def _specific(facts: ProjectFacts, name: str) -> float:
    """1 for a function one or two files call, less and less for one that everything calls (callers_of stops at 40)."""
    files = len({path for path, _ in facts.callers_of(name)})
    return 1.0 / (1.0 + 0.5 * math.log2(files / 2)) if files > 2 else 1.0


def _saturate_links(candidates: dict[str, FileCandidate], signals: dict[str, dict[str, float]]) -> None:
    """The links of each file (NEAR_KINDS) beyond NEAR_FULL add NEAR_SCALE at most; the recorded signals still sum to the
    score."""
    for path, bucket in signals.items():
        near = sum(value for kind, value in bucket.items() if kind in NEAR_KINDS)
        if near <= NEAR_FULL:
            continue
        factor = (NEAR_FULL + NEAR_SCALE * (1.0 - math.exp((NEAR_FULL - near) / NEAR_SCALE))) / near
        candidates[path].score -= near * (1.0 - factor)
        for kind in NEAR_KINDS & bucket.keys():
            bucket[kind] *= factor


def _protected(request: str, root: Path, files: list[str], by_name: dict[str, list[str]]) -> set[str]:
    """Project files a sentence of the request says not to change ("Non modificare notesapi/storage.py")."""
    from engine.agents.modes.requirements import protected_files, split_sentences

    found = set()
    for sentence in split_sentences(request):
        for raw in protected_files(sentence):
            path = map_to_repo(raw, root, files, by_name)
            if path:
                found.add(path)
    return found


def _code_files(facts: ProjectFacts) -> list[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    """(path, its folders lower-cased, the words of its name) of the project's non-test code files, once per facts."""
    cached = getattr(facts, "_code_files", None)
    if cached is None:
        from engine.coding.repo_index.resolver import split_identifier

        cached = []
        for path in facts.files:
            folders, _, name = path.rpartition("/")
            stem, dot, suffix = name.rpartition(".")
            if not dot or suffix.lower() not in _CODE or is_test_path(path):
                continue
            cached.append((path, tuple(folders.lower().split("/")) if folders else (),
                           tuple(dict.fromkeys(word for word in split_identifier(stem) if len(word) >= 3))))
        facts._code_files = cached
    return cached


def _folder_files(request: str, facts: ProjectFacts) -> list[tuple[str, float, str]]:
    """(code file, weight, folder) for the folders the request names as words ("the warehouse package")."""
    words = {word.lower() for word in re.findall(r"[A-Za-z_][\w-]{2,}", request or "")} - GENERIC_FOLDERS
    if not words:
        return []
    members: dict[str, list[str]] = {}
    for path, folders, _ in _code_files(facts):
        depth = max((index for index, part in enumerate(folders) if part in words), default=-1)
        if depth >= 0:                                          # the deepest folder named
            members.setdefault("/".join(path.split("/")[:depth + 1]), []).append(path)
    return [(path, W_FOLDER / len(paths) ** 0.5, folder) for folder, paths in sorted(members.items())
            if len(paths) <= FOLDER_MAX_FILES for path in paths]


def _grep_lines(root: Path, names: list[str]) -> list[tuple[str, str]] | None:
    """(path, line) of the git work tree's tracked text files holding one of the names as a word (git grep), None
    when git cannot answer in time (not a repository, git missing, too slow)."""
    import subprocess

    if not (root / ".git").exists():
        return None
    command = ["git", "-C", str(root), "grep", "-I", "-w", "-F", "--no-color", "-z", "--full-name"]
    for name in names:
        command += ["-e", name]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=READER_GIT_S, errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode not in (0, 1):
        return None
    found = []
    for row in done.stdout.splitlines():
        path, _, line = row.partition("\0")
        found.append((path, line))
    return found


def _constant_readers(root: Path, facts: ProjectFacts, request: str) -> list[tuple[str, float, str]]:
    """(file, weight, constant) for the code files that use a CONSTANT_NAME of the request; a file where the name
    occurs once, as its definition, only defines it. Complete or nothing: git grep's lines, or a bounded read of the
    project without git; a search cut short adds no signal (a partial list would point at the wrong files)."""
    constants = list(dict.fromkeys(CONSTANT.findall(request or "")))[:4]
    if not constants:
        return []
    names = "|".join(map(re.escape, constants))
    use = re.compile(rf"(?<![\w$])({names})(?![\w$])")
    definition = re.compile(rf"^[^\S\n]*(?:#define\s+|[\w<>\[\],.\s]*?\s)?({names})\b\s*(?::[^=\n]*)?(?:=|\s|$)",
                            re.MULTILINE)
    code = {path for path, _, _ in _code_files(facts)}
    lines = _grep_lines(root, constants)
    if lines is None:
        if len(code) > READER_MAX_FILES:
            return []
        lines, started = [], time.monotonic()
        for path in sorted(code):
            if time.monotonic() - started > READER_MAX_S:
                return []
            try:
                file = root / path
                if file.stat().st_size <= READER_MAX_BYTES:
                    lines += [(path, line) for line in file.read_text(encoding="utf-8", errors="replace").splitlines()
                              if use.search(line)]
            except OSError:
                continue
    counts: dict[tuple[str, str], int] = {}
    defined: set[tuple[str, str]] = set()
    for path, line in lines:
        if path not in code:
            continue
        for match in use.finditer(line):
            counts[(path, match.group(1))] = counts.get((path, match.group(1)), 0) + 1
        defined |= {(path, match.group(1)) for match in definition.finditer(line)}
    readers: dict[str, list[str]] = {}
    for (path, name), count in sorted(counts.items()):
        if not (count == 1 and (path, name) in defined):
            readers.setdefault(name, []).append(path)
    return [(path, W_READER / len(paths) ** 0.5, name) for name, paths in readers.items() if len(paths) <= 8
            for path in paths]


def _path_words(request: str, facts: ProjectFacts) -> list[tuple[str, float, str]]:
    """(code file, weight, words) for files whose name is made of words of the request ("the ldap client" ->
    ldap_client.py): two words of a name at least, so a one-word name ("report.py") is not taken for the place."""
    from engine.coding.repo_index.retrieval import STOPWORDS

    words = {word.lower() for word in re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", request or "")} - STOPWORDS
    found = []
    for path, _, parts in _code_files(facts):
        matched = [part for part in parts if part in words]
        if len(matched) >= 2:
            found.append((path, W_PATH_WORDS * len(matched) / len(parts), " ".join(matched)))
    return found if len(found) <= 8 else []


def _word_definitions(request: str, facts: ProjectFacts, named: list[str]) -> list[tuple[SymbolInfo, float]]:
    """Without the index: the definitions whose name is a word of the request, as the index's word match finds."""
    from engine.coding.repo_index.index_common import normalized_name
    from engine.coding.repo_index.retrieval import query_words

    by_norm = getattr(facts, "_by_norm", None)
    if by_norm is None:
        by_norm = {}
        for name, symbols in facts.definitions.items():
            by_norm.setdefault(normalized_name(name), []).extend(symbols)
        facts._by_norm = by_norm
    found = []
    for word in query_words(request):
        norm = normalized_name(word)
        exact = word in named and bool(facts.definitions.get(word.split(".")[-1]))    # already counted by name
        symbols = by_norm.get(norm, []) if len(norm) >= 3 and not exact else []
        if 0 < len(symbols) <= 8:
            found += [(symbol, W_WORD / len(symbols) ** 0.5) for symbol in symbols]
    return found


def _file_reason(result: Localization, path: str) -> str:
    candidate = next((c for c in result.files if c.path == path), None)
    return ", ".join(candidate.reasons[:2]) if candidate else ""
