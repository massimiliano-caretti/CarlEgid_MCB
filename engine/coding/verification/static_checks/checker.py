"""StaticChecker: the checks of the files a turn changed, per language and project tool."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


from engine.coding.verification.static_parsers import (  # noqa: F401  (re-exported: import them from here)
    CARGO_SHORT, ERROR, GCC_STYLE, GO_COMPILE_ERROR, LINE_COLUMN, MYPY_LINE, RUFF_ERROR_CODES, TSC_LINE, WARNING, Problem,
    _relative_to, parse_bash_n, parse_cargo_check, parse_eslint, parse_go_vet, parse_gofmt, parse_mypy, parse_node_check,
    parse_pyflakes, parse_ruff, parse_shellcheck, parse_tsc)

from engine.coding.verification.static_checks.common import (
    FILE_TIMEOUT_S,
    MAX_FILES,
    MAX_FILE_BYTES,
    MIN_CHECK_S,
    NO_BUDGET,
    NO_COLOR_ENV,
    PROJECT_TIMEOUT_S,
    STANDARD,
    STDIN_RUNNER,
    StaticOutcome,
    THOROUGH,
    _sibling_or_path,
    eslint_configured,
    node_bin,
    ruff_executable,
)
from engine.coding.verification.static_checks.problems import (
    _skipped_path,
    builtin_problems,
    diff_problems,
    on_changed_lines,
)
from engine.coding.verification.static_checks.report import _verdict
from engine.coding.verification.check_status import FINDINGS, NOT_RUN, PASSED, record, status_of_reason
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.static_checks.common import Executor


# --------------------------------------------------------------------------- #
# The checker
# --------------------------------------------------------------------------- #

@dataclass
class _FileTool:
    name: str
    command: Callable[[str, Path], list[str]]          # (relative path, file with the content) -> command
    parse: Callable[[str, str], list[Problem]]
    stdin: bool = False                                  # content given on the standard input (config-aware tools)


@dataclass
class _ProjectTool:
    name: str
    command: list[str]
    parse: Callable[[str, Path, Path], list[Problem]]
    env: dict[str, str] = field(default_factory=dict)


class StaticChecker:
    def __init__(self, root: Path, *, level: str = STANDARD, python: str = "", executor: Executor | None = None,
                 work_dir: Path | None = None, local_tools: Callable[[], bool] | None = None):
        self.root = Path(root).resolve()
        self.level = level
        # May the linters installed INSIDE the project (node_modules/.bin eslint, tsc) run? None = yes; the agent
        # passes the project's trust (engine/coding/workspace/project_trust.py): a cloned / downloaded project not trusted by
        # the user keeps them out (never asked here: the verification runs without dialogs)
        self._local_tools = local_tools
        self._local_allowed: bool | None = None
        self.untrusted: set[str] = set()                 # project linters left out for that reason (reported)
        self.missing: set[str] = set()                   # tools due in the current check but not installed
        self.python = python or sys.executable
        self.executor = executor
        self.type_checks = STANDARD      # lowest level running mypy / pyright (type_checks.py; agent.type_checks)
        self.work_dir = Path(work_dir) if work_dir else self.root / ".carlegid-static"
        self._cache: dict[tuple[str, str, str], list[Problem]] = {}
        self._counter = 0
        self._modules = None             # symbol_check.ProjectModules: parsed modules shared by every check (mtime-keyed)

    # -------------------------------------------------------------- tools
    def local_tools_allowed(self) -> bool:
        """The project's own linters may run (decided once per checker; an error counts as not allowed)."""
        if self._local_tools is None:
            return True
        if self._local_allowed is None:
            try:
                self._local_allowed = bool(self._local_tools())
            except Exception:
                self._local_allowed = False
        return self._local_allowed

    def _project_bin(self, name: str) -> str | None:
        """A linter of the project's node_modules, only when the project's programs are trusted."""
        found = node_bin(self.root, name)
        if not found:
            self.missing.add(name)                       # configured by the project but not installed
        elif not self.local_tools_allowed():
            self.untrusted.add(name)
            return None
        return found

    def file_tools(self, relative: str) -> list[_FileTool]:
        suffix = Path(relative).suffix.lower()
        tools: list[_FileTool] = []
        standard = self.level in (STANDARD, THOROUGH)
        if suffix in (".sh", ".bash"):
            bash = shutil.which("bash")
            if bash:
                tools.append(_FileTool("bash -n", lambda rel, f: [bash, "-n", str(f)], parse_bash_n))
            shellcheck = shutil.which("shellcheck")
            if standard and shellcheck:
                tools.append(_FileTool("shellcheck", lambda rel, f: [shellcheck, "-f", "gcc", "-x", str(f)], parse_shellcheck))
            self._note_missing(("bash", bash), *((("shellcheck", shellcheck),) if standard else ()))
        elif suffix in (".js", ".mjs", ".cjs"):
            node = shutil.which("node")
            if node:
                tools.append(_FileTool("node --check", lambda rel, f: [node, "--check", str(f)], parse_node_check))
            self._note_missing(("node", node))
        elif suffix == ".go":
            gofmt = shutil.which("gofmt")
            if gofmt:
                tools.append(_FileTool("gofmt", lambda rel, f: [gofmt, "-e", "-l", str(f)], parse_gofmt))
            self._note_missing(("gofmt", gofmt))
        elif suffix in (".py", ".pyw") and standard:
            ruff = ruff_executable(self.python)
            if ruff:
                tools.append(_FileTool("ruff", lambda rel, f: [ruff, "check", "--no-cache", "--exit-zero", "--output-format",
                                                               "json", "--stdin-filename", rel, "-"], parse_ruff, stdin=True))
            else:
                pyflakes = _sibling_or_path("pyflakes", self.python)
                if pyflakes:
                    tools.append(_FileTool("pyflakes", lambda rel, f: [pyflakes, str(f)], parse_pyflakes))
                self._note_missing(("ruff or pyflakes", pyflakes))
        if standard and suffix in (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte") and eslint_configured(self.root):
            eslint = self._project_bin("eslint")
            if eslint:
                tools.append(_FileTool("eslint", lambda rel, f: [eslint, "--format", "json", "--stdin",
                                                                 "--stdin-filename", rel], parse_eslint, stdin=True))
        return tools

    def _note_missing(self, *programs: tuple[str, str | None]) -> None:
        self.missing.update(name for name, found in programs if not found)

    def project_tools(self, files: list[str]) -> list[tuple[_ProjectTool, list[str]]]:
        """(tool, the changed files it covers) for the project-scope checks of the level."""
        if self.level not in (STANDARD, THOROUGH):
            return []
        tools: list[tuple[_ProjectTool, list[str]]] = []
        suffixes = {f: Path(f).suffix.lower() for f in files}
        ts_files = [f for f, s in suffixes.items() if s in (".ts", ".tsx", ".mts", ".cts")]
        if ts_files and (self.root / "tsconfig.json").is_file():
            tsc = self._project_bin("tsc")
            if tsc:
                tools.append((_ProjectTool("tsc", [tsc, "--noEmit", "--pretty", "false", "-p", "tsconfig.json"], parse_tsc),
                              ts_files))
        go_files = [f for f, s in suffixes.items() if s == ".go"]
        go = shutil.which("go")
        if go_files and (self.root / "go.mod").is_file():
            self._note_missing(("go", go))
        if go_files and go and (self.root / "go.mod").is_file():
            packages = sorted({"./" + Path(f).parent.as_posix() if Path(f).parent.as_posix() != "." else "." for f in go_files})
            tools.append((_ProjectTool("go vet", [go, "vet", *packages], parse_go_vet), go_files))
        rust_files = [f for f, s in suffixes.items() if s == ".rs"]
        cargo = shutil.which("cargo")
        if rust_files and (self.root / "Cargo.toml").is_file():
            self._note_missing(("cargo", cargo))
        if rust_files and cargo and (self.root / "Cargo.toml").is_file():
            tools.append((_ProjectTool("cargo check", [cargo, "check", "--quiet", "--message-format", "short"],
                                       parse_cargo_check, {"CARGO_TERM_COLOR": "never"}), rust_files))
        py_files = [f for f, s in suffixes.items() if s == ".py"]
        if py_files:
            from engine.coding.verification.type_checks import type_check_tools     # mypy / pyright when configured
            tools += type_check_tools(self, py_files)
        return tools

    # -------------------------------------------------------------- running
    async def _execute(self, command: list[str], cwd: Path, timeout: float, env: dict[str, str]) -> tuple[int, str]:
        if self.executor is not None:
            return await self.executor(command, cwd, timeout, env)
        from engine.tools.code.execution import run_process
        return await run_process(command, cwd, timeout, extra_env=env)

    def _content_file(self, relative: str, text: str) -> Path:
        """A copy of one version of the file (same name: tools that look at the extension behave the same)."""
        self._counter += 1
        folder = self.work_dir / "static" / str(self._counter)
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / Path(relative).name
        target.write_text(text, encoding="utf-8")
        return target

    async def _run_file_tool(self, tool: _FileTool, relative: str, text: str, allowance: Callable[[], float],
                             charge: Callable[[float], None]) -> tuple[list[Problem] | None, str]:
        """(problems of `tool` on this content, "") or (None, why there is no verdict). Cached by content."""
        key = (tool.name, relative, hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest())
        if key in self._cache:
            return self._cache[key], ""
        timeout = min(FILE_TIMEOUT_S, allowance())
        if timeout < MIN_CHECK_S:
            return None, NO_BUDGET
        content = self._content_file(relative, text)
        command = tool.command(relative, content)
        if tool.stdin:
            command = [self.python, "-c", STDIN_RUNNER, str(content), *command]
        started = time.monotonic()
        try:
            code, output = await self._execute(command, self.root, timeout, dict(NO_COLOR_ENV))
        except OSError as exc:                           # the program vanished or cannot start: no verdict
            return None, f"could not start ({type(exc).__name__})"
        finally:
            charge(time.monotonic() - started)
            shutil.rmtree(content.parent, ignore_errors=True)
        problems, why = _verdict(code, output, timeout, lambda: tool.parse(output.replace(str(content), relative),
                                                                             relative))
        if problems is not None:
            self._cache[key] = problems
        return problems, why

    async def check(self, files: list[str], originals: dict[str, str | None], *, allowance: Callable[[], float],
                    charge: Callable[[float], None] = lambda seconds: None, project_scope: bool = True) -> StaticOutcome:
        """
        New problems of the changed `files` (relative paths) against their `originals` (None = new file).
        project_scope=False: per-file checks only (after a batch of edits: tsc / cargo check / go vet / mypy wait
        for the end of the turn).
        """
        started = time.monotonic()
        outcome = StaticOutcome()
        self.missing = set()
        selected = []
        for relative in files:
            path = self.root / relative
            if _skipped_path(relative) or not path.is_file():
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            selected.append(relative)
        if len(selected) > MAX_FILES:
            outcome.skipped.append(f"static checks limited to {MAX_FILES} of {len(selected)} changed files")
            selected = selected[:MAX_FILES]
        outcome.files = list(selected)
        for relative in selected:
            try:
                current = (self.root / relative).read_text(encoding="utf-8")
            except UnicodeDecodeError:                   # said, not silently skipped (review 2026-10-29)
                self._skip(outcome, f"{relative} not checked: not UTF-8 text")
                continue
            except OSError:
                continue
            original = originals.get(relative)
            # Built-in parsers: in process, always (no budget needed)
            builtin = builtin_problems(relative, current)
            if builtin is not None:
                name, problems = builtin
                before = (builtin_problems(relative, original) or (name, []))[1] if original is not None and problems else []
                self._add(outcome, name, problems, before)
            if self.level in (STANDARD, THOROUGH):
                await self._symbol_check(outcome, relative, current, original, originals)
            for tool in self.file_tools(relative):
                problems, why = await self._run_file_tool(tool, relative, current, allowance, charge)
                if problems is None:                     # no verdict: a skipped row ("not verified"), never clean
                    self._skip(outcome, f"{tool.name} not verified on {relative}: {why}", tool.name, why)
                    continue
                before: list[Problem] = []
                if problems and original is not None:
                    previous, _ = await self._run_file_tool(tool, relative, original, allowance, charge)
                    if previous is None:                 # original not checked: only problems on changed lines
                        self._skip(outcome, f"{tool.name}: the original {relative} could not be checked, only the "
                                            "problems on changed lines are reported")
                        problems = on_changed_lines(problems, {relative: original}, self.root)
                    before = previous or []
                self._add(outcome, tool.name, problems, before)
        for tool, covered in self.project_tools(selected) if project_scope else []:
            await self._run_project_tool(tool, covered, originals, outcome, allowance, charge)
        for name in sorted(self.untrusted):
            self._skip(outcome, f"{name} of the project's node_modules not run: the project looks cloned or downloaded "
                                "and its programs are not trusted", name)
        for name in sorted(self.missing - self.untrusted):   # card data only: never a pass, no note for the model
            outcome.missing.append(name)
            record(outcome.statuses, name, NOT_RUN)
        outcome.duration_s = time.monotonic() - started
        return outcome

    async def _run_project_tool(self, tool: _ProjectTool, covered: list[str], originals: dict[str, str | None],
                                outcome: StaticOutcome, allowance: Callable[[], float],
                                charge: Callable[[float], None]) -> None:
        digest = hashlib.sha1("\0".join(
            f"{f}\0{(self.root / f).read_text(encoding='utf-8', errors='replace') if (self.root / f).is_file() else ''}"
            for f in sorted(originals)).encode("utf-8", errors="replace")).hexdigest()
        key = (tool.name, "*", digest)
        current = self._cache.get(key)
        if current is None:
            current, why = await self._project_run(tool, self.root, allowance, charge)
            if current is None:                          # no verdict: a skipped row ("not verified"), never clean
                self._skip(outcome, f"{tool.name} not verified: {why}", tool.name, why)
                return
            self._cache[key] = current
        before: list[Problem] = []
        if current:
            original_key = (tool.name, "original", digest)
            before = self._cache.get(original_key)
            if before is None:
                before = await self._in_original_copy(tool, originals, allowance, charge)
                if before is None:
                    self._skip(outcome, f"{tool.name}: the original version could not be checked, only the problems "
                                        "on changed lines are reported")
                    before = []
                    current = on_changed_lines([p for p in current if p.file in covered], originals, self.root)
                else:
                    self._cache[original_key] = before
        self._add(outcome, tool.name, current, before)

    async def _project_run(self, tool: _ProjectTool, cwd: Path, allowance: Callable[[], float],
                           charge: Callable[[float], None]) -> tuple[list[Problem] | None, str]:
        timeout = min(PROJECT_TIMEOUT_S, allowance())
        if timeout < MIN_CHECK_S:
            return None, NO_BUDGET
        env = {**NO_COLOR_ENV, **tool.env}
        if tool.name == "cargo check":
            env["CARGO_TARGET_DIR"] = str(self.root / "target")            # the copy reuses the built dependencies
        started = time.monotonic()
        try:
            code, output = await self._execute(tool.command, cwd, timeout, env)
        except OSError as exc:
            return None, f"could not start ({type(exc).__name__})"
        finally:
            charge(time.monotonic() - started)
        return _verdict(code, output, timeout, lambda: tool.parse(output, cwd, self.root))

    async def _in_original_copy(self, tool: _ProjectTool, originals: dict[str, str | None],
                                allowance: Callable[[], float], charge: Callable[[float], None]) -> list[Problem] | None:
        from engine.coding.verification.redgreen import WorktreeError, build_original_copy

        destination = self.work_dir / "static-original"
        started = time.monotonic()
        try:
            await asyncio.to_thread(build_original_copy, self.root, destination, dict(originals))
        except (WorktreeError, OSError):
            shutil.rmtree(destination, ignore_errors=True)
            return None
        finally:
            charge(time.monotonic() - started)
        try:
            return (await self._project_run(tool, destination, allowance, charge))[0]
        finally:
            shutil.rmtree(destination, ignore_errors=True)

    async def _symbol_check(self, outcome: StaticOutcome, relative: str, current: str, original: str | None,
                            originals: dict[str, str | None] | None = None) -> None:
        """Verify assumptions (symbol_check.py): unknown imported / called symbols and arity mismatches."""
        from engine.coding.verification import symbol_check

        try:
            if Path(relative).suffix.lower() in (".py", ".pyw"):
                if self._modules is None:
                    self._modules = symbol_check.ProjectModules(self.root)
                modules = self._modules
                problems = await asyncio.to_thread(symbol_check.symbol_problems, self.root, relative, current, modules)
                # the original text against the original modules, not today's (review 2026-10-29)
                then = symbol_check.OriginalModules(self.root, originals) if originals else modules
                before = (await asyncio.to_thread(symbol_check.symbol_problems, self.root, relative, original, then)
                          if problems and original is not None else [])
                self._add(outcome, symbol_check.TOOL, problems, before)
                return
            found = await symbol_check.lsp_unknown_symbols(self.root, relative, original)
            if found is not None:
                self._add(outcome, found[0], found[1], [])
        except Exception as exc:                                 # a help: never breaks the static checks
            self._skip(outcome, f"symbol check not run on {relative}: {type(exc).__name__}")

    @staticmethod
    def _add(outcome: StaticOutcome, name: str, problems: list[Problem], before: list[Problem]) -> None:
        if name not in outcome.checked:
            outcome.checked.append(name)
        new, old = diff_problems(problems, before)
        outcome.new += new
        outcome.pre_existing += old
        record(outcome.statuses, name, FINDINGS if new else PASSED)

    @staticmethod
    def _skip(outcome: StaticOutcome, reason: str, tool: str = "", why: str = "") -> None:
        """A reason of the card; with `tool`, also that tool's status (timeout or not run, from `why`)."""
        if reason not in outcome.skipped:
            outcome.skipped.append(reason)
        if tool:
            record(outcome.statuses, tool, status_of_reason(why))
