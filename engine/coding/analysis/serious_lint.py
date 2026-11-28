"""
Serious lint findings: the lint results that are real bugs, not style, and the mandatory selection criterion built on
them (owner decision 2026-10-29, I220 "lint as a criterion").

An attempt (arena, best-of-N, tree search, agentless sample, try_candidates version) that INTRODUCES a serious finding
compared with the baseline (the same files before the attempts) is not eligible for the pick. Style findings stay in the
score only (arena.score_attempt, lint 10 points). Pre-existing serious findings never exclude. When lint could not run
on a file on either side (no checker for that file type, a checker that timed out) that file is not compared, and when
no file could be compared the rule does not apply (no exclusion, NOT_COMPARED is shown in the attempt's description).

Serious codes (checked 2026-10-29 against the rule docs):

  Python, ruff (https://docs.astral.sh/ruff/rules/):
    F632 is-literal                         https://docs.astral.sh/ruff/rules/is-literal/
    F7xx syntax-level errors: F701 break-outside-loop, F702 continue-outside-loop, F704 yield-outside-function,
         F706 return-outside-function, F707 default-except-not-last, F722 forward-annotation-syntax-error
    F811 redefined-while-unused             https://docs.astral.sh/ruff/rules/redefined-while-unused/
    F821 undefined-name                     https://docs.astral.sh/ruff/rules/undefined-name/
    F822 undefined-export                   https://docs.astral.sh/ruff/rules/undefined-export/
    F823 undefined-local                    https://docs.astral.sh/ruff/rules/undefined-local/
    E9   E902 io-error, E999 syntax-error   https://docs.astral.sh/ruff/rules/syntax-error/ (E999 removed in ruff 0.8:
         syntax errors are always reported, labelled "invalid-syntax", which is serious too)
    without ruff: py_compile's SyntaxError / IndentationError ("syntax")
  JavaScript / TypeScript, eslint (https://eslint.org/docs/latest/rules/, all in @eslint/js recommended):
    no-undef, no-unreachable, no-dupe-keys, no-redeclare, constructor-super, no-const-assign, getter-return
    (https://eslint.org/docs/latest/rules/<rule>), and a parse error (eslint fatal message without a rule id,
    node --check's SyntaxError: "parse")
  Configuration and shell files: a parse error of JSON / YAML / TOML (the edit guard's parsers) or bash -n ("parse").
  TypeScript tsc errors are not run here (out of scope).

The critical diagnostics (diagnostics.diagnose_file: ruff E9,F63,F7,F82,F811) also report F631 / F633 / F634 / F824:
they count in the score's lint part, they do not exclude.

Identity of a finding: (file relative to the project, code, message with the line / column numbers removed): code added
above a pre-existing finding moves its line, not its identity. Counted as a multiset: the same message twice in the
attempt and once in the baseline is one introduced finding.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import shutil
import tempfile
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

SERIOUS_RUFF_CODES = frozenset({"F632", "F811", "F821", "F822", "F823", "invalid-syntax", "syntax"})
SERIOUS_RUFF_PREFIXES = ("F7", "E9")
SERIOUS_ESLINT_RULES = frozenset({"no-undef", "no-unreachable", "no-dupe-keys", "no-redeclare", "constructor-super",
                                  "no-const-assign", "getter-return", "parse"})
PARSE = "parse"
PYTHON_SUFFIXES = (".py",)
NODE_CHECK_SUFFIXES = (".js", ".mjs", ".cjs")
CONFIG_SUFFIXES = (".json", ".yaml", ".yml", ".toml", ".sh", ".bash")
ESLINT_SUFFIXES = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte")
MAX_SHOWN = 5
MAX_REASON_CHARS = 400
NOT_COMPARED = "serious lint not compared (lint did not run on the changed files)"
RUFF_LINE = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+):\s+(?P<code>[A-Z]+[0-9]+|invalid-syntax|SyntaxError)"
                       r"(?:\s+\[\*\])?:?\s*(?P<message>.*)$")
ERROR_LINE = re.compile(r"^\s*(?P<kind>SyntaxError|IndentationError|TabError|ReferenceError)\b:?\s*(?P<message>.*)$")
POSITION = re.compile(r"\b(line|row|col(umn)?)\s+\d+\b", re.IGNORECASE)
CACHE_SIZE = 256

Finding = tuple[str, str, str]                     # (file, code, message without positions)


@dataclass
class FileScan:
    checked: bool                                  # a checker for this file type ran to the end
    findings: list[Finding] = field(default_factory=list)       # serious only


def is_serious(code: str) -> bool:
    """A code of the serious list (see the module docstring)."""
    return code in SERIOUS_RUFF_CODES or code in SERIOUS_ESLINT_RULES or code.startswith(SERIOUS_RUFF_PREFIXES)


def normalized(message: str) -> str:
    """The message without line / column numbers and ruff's fix marker (F811 says "from line 3")."""
    return " ".join(POSITION.sub("line", message.replace("[*]", "")).split())


def serious_from_diagnostics(relative: str, lines: list[str]) -> FileScan:
    """
    The serious findings of diagnose_file's lines for `relative` (its full list: limit=None). A file type it does not
    check, or a checker that timed out, is not checked.
    """
    from engine.coding.analysis.diagnostics import NOT_CHECKED

    suffix = Path(relative).suffix.lower()
    if suffix not in PYTHON_SUFFIXES + NODE_CHECK_SUFFIXES + CONFIG_SUFFIXES:
        return FileScan(False)
    if any(NOT_CHECKED in line for line in lines):
        return FileScan(False)
    found: list[Finding] = []
    if suffix in PYTHON_SUFFIXES:
        for line in lines:
            match = RUFF_LINE.match(line.strip())
            if match:
                code = "invalid-syntax" if match["code"] == "SyntaxError" else match["code"]
                if is_serious(code):
                    found.append((relative, code, normalized(match["message"])))
            elif (error := ERROR_LINE.match(line)) is not None:          # py_compile without ruff
                found.append((relative, "syntax", normalized(f"{error['kind']}: {error['message']}")))
        return FileScan(True, found)
    if lines:                                       # node --check / config parsers / bash -n: one parse error
        error = next((ERROR_LINE.match(line) for line in lines if ERROR_LINE.match(line)), None)
        message = f"{error['kind']}: {error['message']}" if error else lines[-1].split(": ", 1)[-1]
        found.append((relative, PARSE, normalized(message)))
    return FileScan(True, found)


_cache: OrderedDict[tuple[str, str], FileScan] = OrderedDict()
_eslint_cache: OrderedDict[tuple[str, str, str], FileScan] = OrderedDict()


async def scan_text(relative: str, text: str) -> FileScan:
    """The serious findings of `text` as the file `relative`, checked in a scratch folder (cached by content)."""
    from engine.coding.analysis.diagnostics import diagnose_file

    key = (relative, hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest())
    cached = _cache.get(key)
    if cached is not None:
        _cache.move_to_end(key)
        return cached
    if Path(relative).suffix.lower() not in PYTHON_SUFFIXES + NODE_CHECK_SUFFIXES + CONFIG_SUFFIXES:
        return FileScan(False)
    folder = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="carlegid-lint-base-"))
    try:
        target = folder / Path(relative).name
        await asyncio.to_thread(target.write_text, text, encoding="utf-8")
        result = serious_from_diagnostics(relative, await diagnose_file(target, limit=None))
    finally:
        await asyncio.to_thread(shutil.rmtree, folder, True)
    _cache[key] = result
    while len(_cache) > CACHE_SIZE:
        _cache.popitem(last=False)
    return result


async def scan_path(path: Path, relative: str) -> FileScan:
    """The serious findings of the file on disk, named `relative`."""
    from engine.coding.analysis.diagnostics import diagnose_file

    if Path(relative).suffix.lower() not in PYTHON_SUFFIXES + NODE_CHECK_SUFFIXES + CONFIG_SUFFIXES:
        return FileScan(False)
    return serious_from_diagnostics(relative, await diagnose_file(path, limit=None))


async def eslint_scan(project_root: Path | None, relative: str, text: str, settings=None) -> FileScan:
    """
    The serious eslint findings of `text` with the PROJECT's eslint configuration (stdin, cwd = project root), when the
    project configures eslint and may run its own programs (project_trust); otherwise not checked.
    """
    if project_root is None or Path(relative).suffix.lower() not in ESLINT_SUFFIXES:
        return FileScan(False)
    # the same content is checked once (the baseline of every attempt; the owner, 2026-10-29: eslint kept, cached)
    key = (str(project_root), relative, hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest())
    cached = _eslint_cache.get(key)
    if cached is not None:
        _eslint_cache.move_to_end(key)
        return cached
    result = await _eslint_run(Path(project_root), relative, text, settings)
    if result.checked:                               # a run that did not happen is tried again next time
        _eslint_cache[key] = result
        while len(_eslint_cache) > CACHE_SIZE:
            _eslint_cache.popitem(last=False)
    return result


async def _eslint_run(project_root: Path, relative: str, text: str, settings) -> FileScan:
    try:
        from engine.coding.analysis.edit_lint import LINT_TIMEOUT_S, _run_stdin, project_tools
        from engine.coding.verification.static_checks import parse_eslint
        from engine.coding.workspace.project_trust import local_tools_allowed

        root = Path(project_root)
        local = local_tools_allowed(root, settings)
        python = str(getattr(getattr(settings, "agent", None), "python_executable", "") or "")
        tools = await asyncio.to_thread(project_tools, root, python, local)
        if not tools.eslint:
            return FileScan(False)
        output = await _run_stdin([*tools.eslint, relative], text, root, LINT_TIMEOUT_S)
    except Exception as exc:
        logger.warning("Serious lint: eslint not run on %s: %s", relative, exc)
        return FileScan(False)
    if output is None or "[" not in output:
        return FileScan(False)
    return FileScan(True, [(relative, p.code, normalized(p.message)) for p in parse_eslint(output, relative)
                           if is_serious(p.code)])


def merged(*scans: FileScan) -> FileScan:
    """Several checkers on one file: checked when one of them ran; a parse error reported by two is kept once."""
    findings: list[Finding] = []
    parse_seen = False
    for scan in scans:
        for finding in scan.findings:
            if finding[1] == PARSE:
                if parse_seen:
                    continue
                parse_seen = True
            findings.append(finding)
    return FileScan(any(scan.checked for scan in scans), findings)


async def compare_change(relative: str, before: str | None, after_scan: FileScan, project_root: Path | None = None,
                         after_text: str | None = None, settings=None) -> tuple[FileScan, FileScan]:
    """
    (baseline scan, attempt scan) of one changed file; `before` None = a new file (baseline: checked, nothing found).
    eslint runs on both sides when the project configures it (after_text needed).
    """
    base = FileScan(after_scan.checked) if before is None else await scan_text(relative, before)
    if after_text is not None and Path(relative).suffix.lower() in ESLINT_SUFFIXES and project_root is not None:
        after_lint = await eslint_scan(project_root, relative, after_text, settings)
        if after_lint.checked:
            base_lint = FileScan(True) if before is None else await eslint_scan(project_root, relative, before, settings)
            if base_lint.checked:
                after_scan, base = merged(after_scan, after_lint), merged(base, base_lint)
    return base, after_scan


def to_json(findings: list[Finding]) -> list[list[str]]:
    return [list(finding) for finding in findings]


def introduced(before: list | None, after: list | None) -> list[Finding] | None:
    """The serious findings of `after` not in `before` by identity (multiset); None = lint did not run on a side."""
    if before is None or after is None:
        return None
    known = Counter(tuple(item) for item in before)
    new: list[Finding] = []
    for item in after:
        finding = tuple(item)
        if known[finding] > 0:
            known[finding] -= 1
        else:
            new.append(finding)       # type: ignore[arg-type]
    return new


def introduced_reason(new: list[Finding]) -> str:
    """"N serious lint errors introduced: F821 Undefined name `x` in a.py, ..." (capped)."""
    if not new:
        return ""
    shown = ", ".join(f"{code} {message} in {file}".replace("  ", " ") for file, code, message in new[:MAX_SHOWN])
    more = f" (+{len(new) - MAX_SHOWN} more)" if len(new) > MAX_SHOWN else ""
    return f"{len(new)} serious lint errors introduced: {shown}{more}"[:MAX_REASON_CHARS]


def lint_problem(before: list | None, after: list | None) -> str:
    """The eligibility reason of the serious-lint criterion ("" = none introduced, or not comparable)."""
    return introduced_reason(introduced(before, after) or [])


def forget_cache() -> None:
    """Tests: the next scan_text / eslint_scan runs the checker again."""
    _cache.clear()
    _eslint_cache.clear()


__all__ = ["FileScan", "Finding", "NOT_COMPARED", "SERIOUS_ESLINT_RULES", "SERIOUS_RUFF_CODES", "SERIOUS_RUFF_PREFIXES",
           "compare_change", "eslint_scan", "forget_cache", "introduced", "introduced_reason", "is_serious",
           "lint_problem", "merged", "normalized", "scan_path", "scan_text", "serious_from_diagnostics", "to_json"]
