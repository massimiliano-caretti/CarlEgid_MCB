"""
Code that does not start: the compiler's or the parser's error in the output of a test run, with its own place.

Probe of 2026-12-26 on real runners: a syntax error in a.py or a.js was reported under the test file ("the first failing
test is a.test.js: read_file a.test.js"), a crate that does not compile as "the first failing test is Compiling c v0.1.0
(/home/...)", and in a CMake project eleven lines of configuration left no room for the error. The file to open is the
one the error names.

  find(output)            the first error of this kind: StartError(path, line, message), None when the code did start
  report(output)          the text of a run that broke before its tests: "path: does not build", then from the error on
  own_lines(lines)        a traceback without the frames of the libraries, when it has frames of the project
  short_paths(text, ...)  the project's absolute paths made relative
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from engine.coding.analysis.output_digest import smart_truncate

REPORT_CHARS = 3000
STOPPED = "the test command stopped with an error"
MESSAGE_CHARS = 90
SOURCE = r"[^\s:()\"'<>|]+\.(?:py|pyi|[cm]?[jt]sx?|go|rs|c|cc|cpp|cxx|h|hpp|hh|java|kt|swift|cs)"
LIBRARY = re.compile(r"site-packages|dist-packages|/lib/python3\.\d+/|<frozen |node_modules/|\bnode:|/go/src/(?:testing|runtime)/|"
                     r"/rustc/|/\.cargo/registry/|^/usr/")
# gcc, clang, javac, tsc --pretty false/true, and go vet / go build (which writes no "error")
COMPILER = re.compile(rf"^[ \t]*(?P<path>{SOURCE})(?::(?P<line>\d+)(?::\d+)?|\((?P<line2>\d+),\d+\))(?::| -)[ \t]*"
                      r"(?:fatal )?error(?:[ \t]+TS\d+)?:[ \t]*(?P<message>\S.*)$", re.MULTILINE)
GO_BUILD = re.compile(r"^(?:# \S.*|\[\d+\] \S*::\[package\])\n(?:vet: )?(?P<path>[^\s:]+\.go):(?P<line>\d+)(?::\d+)?: (?P<message>\S.*)$", re.MULTILINE)
RUST = re.compile(r"^error(?:\[E\d+\])?: (?P<message>\S.*)\n(?:[^\n]*\n){0,2}?\s*--> (?P<path>[^\s:]+):(?P<line>\d+):\d+", re.MULTILINE)
PYTHON = re.compile(r"^[^\n\"]*File \"(?P<path>[^\"\n<>]+)\", line (?P<line>\d+)[^\n]*\n(?:[^\n]*\n){0,3}?"
                    r"(?:E?[ \t]+)?(?P<message>(?:SyntaxError|IndentationError|TabError)\b[^\n]*)$", re.MULTILINE)
NODE = re.compile(rf"^(?:# )?(?:file://)?(?P<path>/?{SOURCE}|/[^\n:]+\.[cm]?[jt]sx?):(?P<line>\d+)[ \t]*\n(?:[^\n]*\n){{0,7}}?"
                  r"(?:# )?(?P<message>SyntaxError\b[^\n]*)$", re.MULTILINE)
# pytest --tb=short: the module that breaks while it is imported is the last frame before the "E" line
IMPORTING = re.compile(rf"^(?P<path>{SOURCE}|[^\n:]+\.py):(?P<line>\d+): in (?P<where>\S+)[ \t]*$", re.MULTILINE)
RAISED = re.compile(r"^E[ \t]+(?P<message>[A-Za-z_][\w.]*(?:Error|Exception|Warning|Exit)?\b.*)$", re.MULTILINE)
PROGRESS = re.compile(r"^(?:-- |\[ *\d+%\] |\s*(?:Compiling|Finished|Download(?:ing|ed)|Updating|Locking|Running|Blocking|Adding|"
                      r"Fresh|Checking|Scanning) |Node\.js v\d|warning: build failed, waiting)")
NODE_FRAME = re.compile(r"^\s*at .*\(?node:")
FOLLOWED = re.compile(r"^(?:ok|PASS|FAIL|\?)\b.*$|^=== |^--- ")


@dataclass(frozen=True)
class StartError:
    path: str
    line: int
    message: str
    start: int = 0


def find(output: str) -> StartError | None:
    """The first error that keeps the code from starting, in a file of the project."""
    output = output or ""
    found = []
    for pattern in (COMPILER, GO_BUILD, RUST, PYTHON, NODE):
        for match in pattern.finditer(output):
            path = match["path"].removeprefix("./")
            if LIBRARY.search(path):
                continue
            groups = match.groupdict()
            found.append(StartError(path, int(groups.get("line") or groups.get("line2") or 1),
                                    match["message"].strip()[:MESSAGE_CHARS], match.start()))
            break
    return min(found, key=lambda error: error.start) if found else _importing(output)


def _importing(output: str) -> StartError | None:
    """A module of the project that raises while a test file imports it (pytest's first failure only)."""
    raised = RAISED.search(output)
    if raised is None:
        return None
    frames = [m for m in IMPORTING.finditer(output, 0, raised.start()) if not LIBRARY.search(m["path"])]
    if not frames or frames[0]["where"] != "<module>":
        return None                                         # a test that ran
    last = frames[-1]
    return StartError(last["path"], int(last["line"]), raised["message"].strip()[:MESSAGE_CHARS], last.start())


def report(output: str) -> str:
    """The failure entry of a run that broke before its tests: its first line names the file, not a log line."""
    lines = [line for line in (output or "").splitlines() if not PROGRESS.match(line) and not NODE_FRAME.match(line)]
    text = "\n".join(lines).strip()
    error = find(text)
    if error is None:
        return f"{STOPPED}\n{smart_truncate(text, REPORT_CHARS)}"
    return f"{error.path}: does not build\n{smart_truncate(text[error.start:].strip(), REPORT_CHARS)}"


def own_lines(lines: list[str]) -> list[str]:
    """The lines without the frames of installed libraries (all of them when no frame is the project's)."""
    frame = re.compile(r"^\S.*\.py:\d+: in ")
    if not any(frame.match(line) and not LIBRARY.search(line) for line in lines):
        return lines
    kept, skipping = [], False
    for line in lines:
        if frame.match(line):
            skipping = bool(LIBRARY.search(line))
        elif line.startswith("E") or not line.startswith(" "):
            skipping = False
        if not skipping:
            kept.append(line)
    return kept


def short_paths(text: str, *folders: Path | None) -> str:
    """The absolute paths under the folders made relative (the first folder that contains a path wins)."""
    for folder in dict.fromkeys(str(f).rstrip("/") for given in folders if given for f in (given, Path(given).resolve())):
        if folder.count("/") >= 2:                          # never "/" or "/home"
            text = re.sub(rf"(?<![\w./-])(?:file://)?{re.escape(folder)}/(?=[^\s/])", "", text)
    return text


__all__ = ["StartError", "find", "own_lines", "report", "short_paths"]
