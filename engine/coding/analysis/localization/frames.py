"""Stack frames and failing tests in error output, mapped to the project's files."""

from __future__ import annotations

import re
from bisect import bisect_right
from pathlib import Path, PurePosixPath
from typing import Callable


from engine.coding.analysis.localization.model import CODE_SUFFIXES, Frame


PY_FRAME = re.compile(r'File "(?P<file>[^"\n]+)", line (?P<line>\d+)(?:, in (?P<func>[^\s\n]+))?')
JAVA_FRAME = re.compile(r"^\s*at (?P<qual>[\w$.]+)\.(?P<func>[\w$<>]+)\((?P<file>[\w$-]+\.(?:java|kt|scala|groovy)):"
                        r"(?P<line>\d+)\)", re.MULTILINE)
JS_FRAME = re.compile(r"^\s*at (?:async )?(?:(?P<func>[^\s()][^()]*?) \()?(?P<file>(?:file://)?[^\s()]+?\.(?:"
                      + CODE_SUFFIXES + r")):(?P<line>\d+)(?::\d+)?\)?\s*$", re.MULTILINE)
GO_FUNC = re.compile(r"^(?P<func>[\w./*()-]+?)\((?:[^()]*)\)\s*$")
GO_FRAME = re.compile(r"^[ \t]+(?P<file>[^\s:]+\.go):(?P<line>\d+)(?: \+0x[0-9a-f]+)?[ \t]*\r?$", re.MULTILINE)
GENERIC_FRAME = re.compile(r"(?<![\w/.-])(?:--> )?(?P<file>(?:[\w.-]+/)*[\w.-]+\.(?:" + CODE_SUFFIXES
                           + r")):(?P<line>\d+)(?::\d+)?(?=[:\s),]|$)", re.MULTILINE)
WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:/")      # "C:/..." (backslashes already turned into slashes)
VENDORED_MARKERS = ("site-packages", "dist-packages", "node_modules", "/lib/python", "<frozen", "/usr/lib/", "/usr/local/lib/",
                    "/go/src/runtime", "/rustc/", "internal/", "node:internal", "/.cargo/registry", "<string>", "<stdin>")

PYTEST_FAILED = re.compile(r"^(?:FAILED|ERROR) (?P<id>[\w./-]+\.py(?:::[\w.\[\]-]+)*)", re.MULTILINE)
PYTEST_INLINE = re.compile(r"^(?P<id>[\w./-]+\.py::[\w:.\[\]-]+) (?:FAILED|ERROR)\b", re.MULTILINE)
# A bare test id the user names as failing ("tests/test_x.py::test_y fails", "... fallisce"): the failure word must
# follow on the same line, so a test merely mentioned (or one to write) is not taken for a failing one
PYTEST_NAMED = re.compile(r"(?<![\w/.-])(?P<id>[\w./-]+\.py::[\w:.\[\]-]+)(?=[^\n]{0,60}?\b(?:fail|fall|broke|break|red\b|rott))", re.IGNORECASE)
UNITTEST_FAILED = re.compile(r"^(?:FAIL|ERROR): (?P<func>test\w*) \((?P<qual>[\w.]+)\)", re.MULTILINE)
GO_FAILED = re.compile(r"--- FAIL: (?P<func>Test\w+)")
JEST_FAILED = re.compile(r"^\s*FAIL\s+(?P<file>[\w./-]+\.(?:test|spec)\.[cm]?[jt]sx?)", re.MULTILINE)
CARGO_FAILED = re.compile(r"^test (?P<id>[\w:]+) \.\.\. FAILED", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Stack traces and failing tests
# --------------------------------------------------------------------------- #

def parse_stack_frames(text: str) -> list[Frame]:
    """Frames of the stack traces of a text (Python, Java/Kotlin, JS/TS, Go, generic path:line), innermost rank 0."""
    frames: list[Frame] = []
    if not text:
        return frames
    taken: set[tuple[int, int]] = set()               # spans already used by a more specific pattern

    def free(match: re.Match) -> bool:
        return not any(a <= match.start() < b for a, b in taken)

    python = list(PY_FRAME.finditer(text))
    for index, match in enumerate(python):           # Python: most recent call LAST
        taken.add(match.span())
        frames.append(Frame(match.group("file"), int(match.group("line")), match.group("func") or "", "python",
                            rank=len(python) - 1 - index))
    java = [m for m in JAVA_FRAME.finditer(text) if free(m)]
    for index, match in enumerate(java):              # Java / Kotlin: innermost FIRST
        taken.add(match.span())
        qualifier = match.group("qual")
        directory = "/".join(qualifier.split(".")[:-1])
        file = f"{directory}/{match.group('file')}" if directory else match.group("file")
        frames.append(Frame(file, int(match.group("line")), f"{qualifier.split('.')[-1]}.{match.group('func')}", "java",
                            rank=index))
    js = [m for m in JS_FRAME.finditer(text) if free(m)]
    for index, match in enumerate(js):                # JS / TS: innermost FIRST
        taken.add(match.span())
        file = match.group("file")
        file = file[len("file://"):] if file.startswith("file://") else file
        function = (match.group("func") or "").strip()
        function = "" if function.startswith(("Object.<anonymous>", "<anonymous>")) else function.split(" ")[-1]
        frames.append(Frame(file, int(match.group("line")), function, "javascript", rank=index))
    go = [m for m in GO_FRAME.finditer(text) if free(m)]
    if go:
        lines = text.split("\n")                      # split on "\n" only: the offsets below count one byte per break
        offsets = []
        position = 0
        for line in lines:
            offsets.append(position)
            position += len(line) + 1
        for index, match in enumerate(go):            # Go panics: innermost FIRST, function on the line above
            taken.add(match.span())
            line_number = bisect_right(offsets, match.start()) - 1
            function = ""
            if line_number > 0:
                above = GO_FUNC.match(lines[line_number - 1].strip())
                if above:
                    function = above.group("func").split("/")[-1]
            frames.append(Frame(match.group("file"), int(match.group("line")), function, "go", rank=index))
    generic = [m for m in GENERIC_FRAME.finditer(text) if free(m)]
    for index, match in enumerate(generic):           # pytest "tests/x.py:12: AssertionError", rustc "--> src/a.rs:3:5"
        frames.append(Frame(match.group("file"), int(match.group("line")), "", "generic", rank=index + 1))
    return frames


# Failing-test id patterns per language, in the order their matches are reported: (language, pattern, the id of a
# match). A language added later registers its own with register_failing_test_pattern() (no new if-chain here)
FAILING_TEST_PATTERNS: list[tuple[str, re.Pattern, Callable[[re.Match], str]]] = [
    ("python", PYTEST_FAILED, lambda m: m.group("id")),
    ("python", PYTEST_INLINE, lambda m: m.group("id")),
    ("python", PYTEST_NAMED, lambda m: m.group("id")),
    ("rust", CARGO_FAILED, lambda m: m.group("id")),
    ("python", UNITTEST_FAILED, lambda m: f"{m.group('qual')}.{m.group('func')}"),
    ("go", GO_FAILED, lambda m: m.group("func")),
    ("javascript", JEST_FAILED, lambda m: m.group("file")),
]


def register_failing_test_pattern(language: str, pattern: re.Pattern, extract: Callable[[re.Match], str]) -> None:
    """Adds a language's failing-test pattern (reported after the existing ones; the same pattern only once)."""
    if not any(existing is pattern for _, existing, _ in FAILING_TEST_PATTERNS):
        FAILING_TEST_PATTERNS.append((language, pattern, extract))


def failing_test_ids(text: str) -> list[str]:
    """Failing test ids named in a text (pytest, unittest, go, jest, cargo...), in order, without duplicates."""
    found: list[str] = []
    for _, pattern, extract in FAILING_TEST_PATTERNS:
        found += [extract(m) for m in pattern.finditer(text or "")]
    return list(dict.fromkeys(found))


def _vendored(raw: str) -> bool:
    normalized = raw.replace("\\", "/")
    return any(marker in normalized for marker in VENDORED_MARKERS)


def _project_file(root: Path, relative: str) -> bool:
    """True when `relative` is an existing file that resolves inside the project root (no "../" escapes)."""
    try:
        resolved = (Path(root) / relative).resolve()
        resolved.relative_to(Path(root).resolve())
    except (ValueError, OSError):
        return False
    return resolved.is_file()


def map_to_repo(raw: str, root: Path, repo_files: list[str], by_name: dict[str, list[str]] | None = None) -> str:
    """Project-relative path of a file named in a trace ("" when it is not a file of the project)."""
    if not raw:
        return ""
    text = raw.replace("\\", "/").strip()
    if text.startswith("file://"):
        text = text[len("file://"):]
    root_text = str(Path(root).resolve()).replace("\\", "/").rstrip("/")
    known = set(repo_files)
    if text.startswith(root_text + "/"):
        relative = text[len(root_text) + 1:]
        if relative in known or _project_file(root, relative):
            return relative
    if _vendored(text):
        return ""
    relative = re.sub(r"^(?:\./)+", "", text) if not (text.startswith("/") or WINDOWS_DRIVE.match(text)) else ""
    if relative and (relative in known or _project_file(root, relative)):
        return relative
    parts = [p for p in PurePosixPath(text).parts if p not in ("/", ".", "..")]
    if not parts:
        return ""
    by_name = by_name if by_name is not None else _by_name(repo_files)
    candidates = by_name.get(parts[-1], [])
    best, best_length, ties = "", 0, 0
    for candidate in candidates:
        candidate_parts = PurePosixPath(candidate).parts
        length = 0
        while (length < min(len(parts), len(candidate_parts))
               and parts[-1 - length] == candidate_parts[-1 - length]):
            length += 1
        if length > best_length:
            best, best_length, ties = candidate, length, 1
        elif length == best_length:
            ties += 1
    if not best:
        return ""
    absolute = text.startswith("/") or bool(WINDOWS_DRIVE.match(text))
    if ties > 1 and best_length < 2:
        return ""                                     # only the file name matches several files: ambiguous
    if absolute and best_length < min(2, len(PurePosixPath(best).parts)):
        return ""                                     # an absolute path outside the project: a namesake elsewhere
    return best


def _by_name(repo_files: list[str]) -> dict[str, list[str]]:
    table: dict[str, list[str]] = {}
    for path in repo_files:
        table.setdefault(PurePosixPath(path).name, []).append(path)
    return table


def is_test_path(path: str) -> bool:
    try:
        from engine.coding.repo_index.resolver import classify_test_file
        return classify_test_file(path)[0]
    except Exception:
        name = PurePosixPath(path).name
        return name.startswith("test_") or "/tests/" in f"/{path}" or bool(re.search(r"(_test\.\w+|\.(test|spec)\.\w+)$", name))


# --------------------------------------------------------------------------- #
# Mentions
# --------------------------------------------------------------------------- #

def mentioned_symbols(text: str) -> list[str]:
    from engine.agents.strategy.difficulty import _symbols_mentioned

    found = sorted(_symbols_mentioned(text or ""), key=lambda s: (text or "").find(s))
    return [s.removesuffix("()") for s in found][:20]


def mentioned_files(text: str) -> list[str]:
    from engine.agents.modes.requirements import files_in
    return files_in(text or "")[:12]
