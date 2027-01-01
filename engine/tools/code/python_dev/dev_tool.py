"""python_dev: environments, packages, linters, type checks and profiling of a Python project."""

from __future__ import annotations

import asyncio
import difflib
import json
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.coding.python_pack import analysis, project, runners
from engine.tools.code.python_dev_schemas import (  # noqa: F401  (ACTIONS / WHERE: also this module's import path)
    ACTIONS, DEFAULT_DEBUG_COMMANDS, PYTHON_DEV_ANNOTATIONS, PYTHON_DEV_DESCRIPTION, PYTHON_DEV_OPERATIONS,
    PYTHON_DEV_SCHEMA, SOLUTION_SEARCH_ANNOTATIONS, SOLUTION_SEARCH_DESCRIPTION, SOLUTION_SEARCH_OPERATIONS,
    SOLUTION_SEARCH_SCHEMA, WHERE)
from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult, truncate

from engine.tools.code.python_dev.common import (
    LIST_LIMIT,
    MAX_OUTPUT_CHARS,
    STATIC_ACTIONS,
    _agent_python,
    _inside,
    _lines,
    _paths,
    _root,
    _setting,
)


class PythonDevTool(Tool):
    name = "python_dev"
    group = "code"
    keyword_only = True                        # offered only by the Python pack when the request asks for it
    description = PYTHON_DEV_DESCRIPTION
    input_schema = PYTHON_DEV_SCHEMA
    operations = PYTHON_DEV_OPERATIONS
    operation_key = "action"
    annotations = PYTHON_DEV_ANNOTATIONS
    path_scope = "shell"
    path_arguments = ("path", "paths", "output")
    default_path = "."

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        """Environment changes: the user's explicit OK even when the tool is "auto" (downloads, changed packages)."""
        return arguments.get("action") == "env" and str(arguments.get("operation") or "status") in runners.ENV_CHANGES

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        action = str(arguments.get("action") or "")
        operation = str(arguments.get("operation") or "")
        if action in STATIC_ACTIONS or (action == "env" and operation in ("", "status")) or \
                (action == "package" and operation in ("", "check", "inspect")) or \
                (action == "docs" and operation in ("", "coverage")):
            return PermissionPlan(skip=True)
        return None

    def permission_summary(self, arguments: dict) -> str:
        what = " ".join(filter(None, [str(arguments.get("operation") or ""), str(arguments.get("target") or ""),
                                      ", ".join(str(p) for p in arguments.get("packages") or [])]))
        return msg("Python {action}: {what}", action=arguments.get("action", ""), what=what or "-")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = str(arguments.get("action") or "")
        handler = getattr(self, f"_{action}", None) if action in ACTIONS else None
        if handler is None:
            return ToolResult.failure(f"unknown action {action!r}: one of {', '.join(ACTIONS)}")
        root = _root(context)
        python = project.project_python(root, _agent_python(context))
        try:
            result = await handler(arguments, context, root, python)
        except (ValueError, OSError) as exc:
            return ToolResult.failure(str(exc))
        result.output = truncate(result.output, MAX_OUTPUT_CHARS)
        return result

    # ------------------------------------------------------------------ #
    # Running programs
    # ------------------------------------------------------------------ #

    def _program(self, key: str, python: str, context: ToolContext) -> str | None:
        target = project.DEV_PROGRAMS[key].target if key in project.DEV_PROGRAMS else key
        return project.find_program(target, python, _agent_python(context))

    async def _execute(self, arguments: dict, context: ToolContext, argv: list[str], cwd: Path, *,
                       host: bool = False, network: bool = False, label: str = "",
                       network_reason: str = "") -> tuple[Any, ToolResult | None]:
        """One run under the sandbox plan with the deletion snapshot: (SandboxRun, None) or (None, the refusal)."""
        from engine.security.guards.deletion_runtime import net_guard, open_net
        from engine.sandbox.core import PURPOSE_INSTALL, PURPOSE_SCRIPT, plan_for, run_sandboxed

        timeout = float(_setting(context, "timeout_s", 600) or 600)
        if host:
            plan = plan_for(context, purpose=PURPOSE_INSTALL, network=True, isolate=False, timeout_s=timeout,
                            network_reason=network_reason or "Python environment change (approved)")
        else:
            plan = plan_for(context, purpose=PURPOSE_SCRIPT, cwd=cwd, timeout_s=timeout,
                            **({"network": True, "network_reason": network_reason} if network else {}))
        net, refusal = await open_net(self, arguments, context, plan)
        if refusal:
            return None, refusal
        async with net_guard(net):                      # settled also when the run fails or is stopped
            run = await run_sandboxed(plan, argv, cwd, timeout, workspace=context.workspace, label=label or self.name)
        if net is not None:
            run.deletion_note = await net.settle()
        return run, None

    @staticmethod
    def _tail(run: Any, lines: int = 40) -> str:
        kept = (run.output or "").strip().splitlines()[-lines:]
        note = f"\n{run.note()}" if run.note() else ""
        return "\n".join(kept) + note

    def _outputs(self, context: ToolContext) -> Path:
        folder = context.workspace / "outputs"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    # ------------------------------------------------------------------ #
    # env
    # ------------------------------------------------------------------ #

    async def _env(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        operation = str(arguments.get("operation") or "status")
        manager = project.manager(root)
        key = {"conda": "conda"}.get(manager, manager)
        program = self._program(key, python, context) if manager in ("uv", "poetry", "pdm", "pipenv", "conda") else ""
        if operation == "status":
            lines = [f"Project: {root}", f"Manager: {manager or 'none recognised'}"
                     + (f" ({program})" if program else (" (NOT installed here)" if manager not in ("", "pip") else "")),
                     f"Interpreter: {python}" + ("" if python != _agent_python(context) else
                                                 " (no project environment: the agent's interpreter)")]
            if manager not in ("", "pip") and not program:
                lines.append(project.missing(key))
            run, refusal = await self._execute(arguments, context, [python, "-m", "pip", "check"], root,
                                               label="pip check")
            if refusal:
                return refusal
            text = (run.output or "").strip()
            lines.append("Dependency conflicts (pip check): " + ("none" if run.code == 0 else "\n" + text[-3000:]))
            return ToolResult("\n".join(lines))
        if operation not in runners.ENV_CHANGES:
            return ToolResult.failure(f"unknown env operation {operation!r}: status, {', '.join(runners.ENV_CHANGES)}")
        packages = runners.valid_requirements([str(p) for p in arguments.get("packages") or []])
        if manager not in ("", "pip") and not program:
            return ToolResult.failure(project.missing(key))
        if manager == "pip" or not manager:
            program = python if operation != "create" else (shutil.which("python3") or _agent_python(context))
        argv = runners.env_command(manager or "pip", operation, packages, str(arguments.get("python_version") or ""),
                                   python, program or "", root)
        if isinstance(argv, str):
            return ToolResult.failure(argv)
        await context.status(msg("Python environment: {command}", command=" ".join(argv[:6])))
        run, refusal = await self._execute(arguments, context, argv, root, host=True, label=" ".join(argv[:4]),
                                           network_reason="Python packages (approved)")
        if refusal:
            return refusal
        return ToolResult(f"$ {' '.join(argv)}\nExit code: {run.code}\n{self._tail(run)}", ok=run.code == 0)

    # ------------------------------------------------------------------ #
    # types
    # ------------------------------------------------------------------ #

    async def _types(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        from engine.coding.verification.static_checks import parse_mypy

        strict = bool(arguments.get("strict"))
        paths = _paths(arguments)
        wanted = str(arguments.get("operation") or "")
        checker = wanted if wanted in ("mypy", "pyright") else ""
        mypy = self._program("mypy", python, context) if checker in ("", "mypy") else None
        pyright = self._program("pyright", python, context) if checker in ("", "pyright") and not mypy else None
        files = analysis.python_files(root, paths)
        checked, unannotated = analysis.annotations(root, files)
        annotation_text = _lines(f"Public functions missing annotations (of {checked} checked)",
                                 [f.text() for f in unannotated])
        if mypy:
            argv = runners.mypy_command([mypy, "--python-executable", python], paths, strict)
            run, refusal = await self._execute(arguments, context, argv, root, label="mypy")
            if refusal:
                return refusal
            problems = parse_mypy(run.output, root, root)
            stubs = runners.stub_hints(run.output)
            lines = [f"mypy{' --strict' if strict else ''}: {len(problems)} problems (exit {run.code})"]
            lines += [f"  {p.text()}" for p in problems[:LIST_LIMIT]]
            if not problems and run.code not in (0, 1):
                lines.append(self._tail(run, 15))
            if stubs:
                lines.append("Missing stubs, install (after the user's OK): " + " ".join(stubs))
            return ToolResult("\n".join(lines) + "\n\n" + annotation_text)
        if pyright:
            config = Path(tempfile.mkdtemp(prefix="pyright-", dir=context.workspace)) / "pyrightconfig.json"
            try:
                config.write_text(json.dumps(runners.pyright_config([root / p for p in paths] or [root], strict,
                                                                    python)))
                run, refusal = await self._execute(arguments, context, [pyright, "--outputjson", "-p", str(config)],
                                                   root, label="pyright")
            finally:
                shutil.rmtree(config.parent, ignore_errors=True)          # CarlEgid's own temporary folder
            if refusal:
                return refusal
            problems, summary = runners.parse_pyright(run.output, root)
            if not summary and run.code not in (0, 1):
                return ToolResult.failure("pyright did not run: " + self._tail(run, 15))
            head = (f"pyright{' (strict)' if strict else ''}: {summary.get('errorCount', 0)} errors, "
                    f"{summary.get('warningCount', 0)} warnings in {summary.get('filesAnalyzed', 0)} files")
            return ToolResult("\n".join([head, *[f"  {p}" for p in problems[:LIST_LIMIT]]]) + "\n\n" + annotation_text)
        return ToolResult(f"No type checker installed here. {project.missing('mypy', python)}\n"
                          f"Or: {project.missing('pyright', python)}\n\n{annotation_text}")

    # ------------------------------------------------------------------ #
    # profile / memory / debug
    # ------------------------------------------------------------------ #

    async def _profile(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        kind, target, argv = runners.target_of(str(arguments.get("target") or ""))
        engine = str(arguments.get("operation") or "cprofile")
        outputs = self._outputs(context)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if engine in ("py-spy", "scalene"):
            program = self._program(engine, python, context)
            if not program:
                return ToolResult.failure(project.missing(engine, python) + " cProfile (built in) works now: "
                                          "operation=cprofile.")
            command = [python, "-m", target, *argv] if kind == "module" else [python, target, *argv]
            if engine == "py-spy":
                out = outputs / f"profile-{stamp}.speedscope.json"
                full = [program, "record", "--format", "speedscope", "-o", str(out), "--", *command]
            else:
                out = outputs / f"profile-{stamp}.scalene.json"
                full = [program, "--cli", "--json", "--outfile", str(out), *(["-m"] if kind == "module" else []),
                        target, *(["---"] + argv if argv else [])]
            run, refusal = await self._execute(arguments, context, full, root, label=engine)
            if refusal:
                return refusal
            files = [out] if out.is_file() else []
            return ToolResult(f"{engine} exit {run.code}; profile: {out if files else 'not written'}\n"
                              f"{self._tail(run, 25)}", ok=run.code == 0 and bool(files), files=files)
        out = outputs / f"profile-{stamp}.prof"
        command = [python, "-c", runners.PROFILE_DRIVER, kind, target, str(out), "40", json.dumps(argv)]
        run, refusal = await self._execute(arguments, context, command, root, label=f"cProfile {target}")
        if refusal:
            return refusal
        result = runners.driver_result(run.output)
        if result is None:
            return ToolResult.failure(f"the profiled program did not finish (exit {run.code}):\n{self._tail(run)}")
        lines = [f"cProfile of {target} (exit {result['exit']}): total {result['total']:.4f} s of profiled time",
                 "By cumulative time:", *runners.profile_rows_text(result["rows"], root),
                 "By self time:", *runners.profile_rows_text(result["by_self"], root, 8),
                 f"Profile file: {out} (snakeviz / pstats)"]
        return ToolResult("\n".join(lines), files=[out] if out.is_file() else [])

    async def _memory(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        kind, target, argv = runners.target_of(str(arguments.get("target") or ""))
        command = [python, "-c", runners.MEMORY_DRIVER, kind, target, "15", json.dumps(argv)]
        run, refusal = await self._execute(arguments, context, command, root, label=f"tracemalloc {target}")
        if refusal:
            return refusal
        result = runners.driver_result(run.output)
        if result is None:
            return ToolResult.failure(f"the program did not finish (exit {run.code}):\n{self._tail(run)}")
        rows = [f"{row['kib']:>10.1f} KiB  {row['blocks']:>7} blocks  {row['where']}" for row in result["rows"]]
        return ToolResult(f"tracemalloc of {target} (exit {result['exit']}): peak {result['peak_kib']:.1f} KiB, "
                          f"still allocated at the end {result['current_kib']:.1f} KiB\n" + _lines("Top lines", rows))

    async def _debug(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        kind, target, argv = runners.target_of(str(arguments.get("target") or ""))
        breakpoints = [str(b) for b in arguments.get("breakpoints") or []]
        if not breakpoints:
            return ToolResult.failure("debug needs at least one breakpoint ('file.py:LINE' or 'module.function')")
        commands = runners.debug_commands(breakpoints, [str(c) for c in arguments.get("commands") or
                                                        DEFAULT_DEBUG_COMMANDS])
        command = [python, "-c", runners.DEBUG_DRIVER, kind, target, json.dumps(argv), json.dumps(commands)]
        run, refusal = await self._execute(arguments, context, command, root, label=f"pdb {target}")
        if refusal:
            return refusal
        result = runners.driver_result(run.output)
        if result is None:
            return ToolResult.failure(f"the debugger did not finish (exit {run.code}):\n{self._tail(run)}")
        return ToolResult(f"pdb on {target} (commands: {'; '.join(commands)}):\n{result['transcript'].strip()}")

    # ------------------------------------------------------------------ #
    # quality / audit / upgrade
    # ------------------------------------------------------------------ #

    async def _quality(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        paths = _paths(arguments)
        files = analysis.python_files(root, paths)
        if not files:
            return ToolResult.failure("no Python files to analyse")
        sections = []
        radon = self._program("radon", python, context)
        if radon:
            run, refusal = await self._execute(arguments, context, [radon, "cc", "-j", "-s", *(paths or ["."])], root,
                                               label="radon cc")
            if refusal:
                return refusal
            rows = runners.parse_radon_cc(run.output, root)
            sections.append(_lines("Cyclomatic complexity (radon), over 5, highest first",
                                   [text for value, text in rows if value > 5]))
            run, refusal = await self._execute(arguments, context, [radon, "mi", "-j", *(paths or ["."])], root,
                                               label="radon mi")
            if refusal is None:
                sections.append(_lines("Maintainability index (radon), lowest first",
                                       runners.parse_radon_mi(run.output, root), 10))
        else:
            found = [f for f in analysis.complexity(root, files) if f.value > 5]
            sections.append(_lines("Cyclomatic complexity (computed from the AST; radon not installed), over 5",
                                   [f"{f.path}:{f.line} {f.name}: {f.value} ({analysis.grade(f.value)})"
                                    for f in found]))
        vulture = self._program("vulture", python, context)
        if vulture:
            run, refusal = await self._execute(arguments, context, [vulture, *(paths or ["."]), "--min-confidence",
                                                                    "60"], root, label="vulture")
            if refusal:
                return refusal
            sections.append(_lines("Dead code (vulture)", runners.parse_vulture(run.output, root)))
        else:
            sections.append("Dead code: vulture is not installed. " + project.missing("vulture", python))
        groups = analysis.duplicates(root, files)
        sections.append(_lines("Duplicated functions (same body)",
                               [" = ".join(f"{f.path}:{f.line} {f.name}" for f in group) for group in groups], 15))
        sections.append(f"{len(files)} files analysed. Refactoring proposals must keep the tests green (run_tests).")
        return ToolResult("\n\n".join(sections))

    async def _audit(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        from engine.coding.verification.security.vulnerabilities import parse_pip_audit

        program = self._program("pip-audit", python, context)
        if not program:
            return ToolResult.failure(project.missing("pip-audit", python))
        requirement = next((n for n in ("requirements.txt", "requirements-dev.txt") if (root / n).is_file()), "")
        source = ["-r", requirement] if requirement else (["."] if (root / "pyproject.toml").is_file() else [])
        if not source:
            return ToolResult.failure("nothing to audit: no requirements.txt or pyproject.toml")
        await context.status(msg("Online: the PyPI / OSV advisory database (pip-audit)"))
        run, refusal = await self._execute(arguments, context, [program, "-f", "json", "--progress-spinner", "off",
                                                                *source], root, network=True,
                                           network_reason="pip-audit: vulnerability database (PyPI / OSV)",
                                           label="pip-audit")
        if refusal:
            return refusal
        found = parse_pip_audit(run.output)
        if found is None:
            return ToolResult.failure(f"pip-audit did not answer (exit {run.code}):\n{self._tail(run, 20)}")
        rows = [f"{v.package} {v.version}: {v.id} ({v.severity})" + (f", fixed in {v.fix}" if v.fix else "")
                for v in found]
        return ToolResult(_lines(f"Known vulnerabilities (pip-audit {' '.join(source)})", rows))

    async def _upgrade(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        files = analysis.python_files(root, _paths(arguments))
        sections = [_lines("Known migrations", [f.text() for f in analysis.migrations(root, files)])]
        pyupgrade = self._program("pyupgrade", python, context)
        if not pyupgrade:
            sections.append("Syntax upgrades: " + project.missing("pyupgrade", python))
            return ToolResult("\n\n".join(sections))
        from engine.coding.workspace.environment import collect_facts

        version = (await asyncio.to_thread(collect_facts, root, python)).versions.get("python") or ()
        flag = f"--py{version[0]}{version[1]}-plus" if len(version) >= 2 and version[0] == 3 else "--py38-plus"
        scratch = Path(tempfile.mkdtemp(prefix="pyupgrade-", dir=context.workspace))
        try:
            copies = {}
            for path in files[:300]:
                copy = scratch / analysis._relative(path, root)
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, copy)
                copies[copy] = path
            run, refusal = await self._execute(arguments, context, [pyupgrade, flag, *map(str, copies)], scratch,
                                               label="pyupgrade (on copies)")
            if refusal:
                return refusal
            diffs = []
            for copy, original in copies.items():
                before = original.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                after = copy.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                relative = analysis._relative(original, root)
                diffs += difflib.unified_diff(before, after, f"a/{relative}", f"b/{relative}")
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        diff = "".join(diffs)
        sections.append(f"pyupgrade {flag} (computed on copies, nothing written; apply with edit_file):\n"
                        + (diff[:6000] if diff else "no change"))
        return ToolResult("\n\n".join(sections))

    # ------------------------------------------------------------------ #
    # package / notebook / docs
    # ------------------------------------------------------------------ #

    async def _package(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        operation = str(arguments.get("operation") or "check")
        if operation == "inspect":
            raw = str(arguments.get("path") or "")
            if not raw:
                return ToolResult.failure("inspect needs the path of a .whl or .tar.gz")
            report = await asyncio.to_thread(runners.inspect_package, _inside(raw, context))
            return ToolResult(report.text())
        if operation == "build":
            if not self._program("build", python, context) and \
                    not (Path(python).parent / "pyproject-build").exists():
                return ToolResult.failure(project.missing("build", python))
            run, refusal = await self._execute(arguments, context, [python, "-m", "build", "--outdir", "dist", "."],
                                               root, network=True, label="python -m build",
                                               network_reason="build backend download (isolated build)")
            if refusal:
                return refusal
            built = sorted((root / "dist").glob("*"), key=lambda p: p.stat().st_mtime)[-2:] if run.code == 0 else []
            reports = [runners.inspect_package(p).text() for p in built if p.name.endswith((".whl", ".tar.gz"))]
            return ToolResult(f"python -m build: exit {run.code}\n{self._tail(run, 15)}\n\n" + "\n\n".join(reports)
                              + "\nPublishing to PyPI is the user's decision: twine upload only after their explicit "
                                "confirmation.", ok=run.code == 0)
        problems = runners.check_pyproject(root)
        return ToolResult(_lines("Publishing checks of pyproject.toml", problems) if problems else
                          "pyproject.toml has the publishing metadata (name, version, description, readme, licence, "
                          "requires-python, build-system) and a changelog.")

    async def _notebook(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        raw = str(arguments.get("path") or "")
        if not raw.endswith(".ipynb"):
            return ToolResult.failure("path must be an .ipynb notebook")
        source = _inside(raw, context)
        operation = str(arguments.get("operation") or "to_script")
        if operation == "lint":
            nbqa = self._program("nbqa", python, context)
            if not nbqa:
                return ToolResult.failure(project.missing("nbqa", python))
            run, refusal = await self._execute(arguments, context, [nbqa, "ruff", str(source)], root, label="nbqa ruff")
            if refusal:
                return refusal
            return ToolResult(f"nbqa ruff: exit {run.code}\n{self._tail(run)}")
        target = _inside(str(arguments.get("output") or ""), context) if arguments.get("output") else \
            source.with_suffix(".py")
        if not any(target.is_relative_to(base) for base in (root.resolve(), context.workspace.resolve())):
            return ToolResult.failure("the script goes inside the project or the working folder")
        if target.exists():
            return ToolResult.failure(f"{target.name} already exists: choose another output (nothing is overwritten)")
        script = await asyncio.to_thread(runners.notebook_to_script, source.read_text(encoding="utf-8"))
        target.write_text(script, encoding="utf-8")
        return ToolResult(f"Script written: {target} ({len(script.splitlines())} lines). Next: move the code into "
                          "functions / a package and cover it with tests.", files=[target])

    async def _docs(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        if str(arguments.get("operation") or "coverage") == "build":
            outputs = self._outputs(context)
            if (root / "mkdocs.yml").is_file():
                program = self._program("mkdocs", python, context)
                argv = [program, "build", "--site-dir", str(outputs / "site")] if program else None
                key = "mkdocs"
            else:
                conf = next((p for p in (root / "docs" / "conf.py", root / "docs" / "source" / "conf.py",
                                         root / "conf.py") if p.is_file()), None)
                if conf is None:
                    return ToolResult.failure("no docs configuration (mkdocs.yml or a Sphinx conf.py)")
                program = self._program("sphinx-build", python, context)
                argv = [program, "-b", "html", "-q", str(conf.parent), str(outputs / "html")] if program else None
                key = "sphinx-build"
            if argv is None:
                return ToolResult.failure(project.missing(key, python))
            run, refusal = await self._execute(arguments, context, argv, root, label=f"{key} build")
            if refusal:
                return refusal
            return ToolResult(f"{key}: exit {run.code}\n{self._tail(run, 30)}", ok=run.code == 0)
        documented, total, missing_items = analysis.docstrings(root, analysis.python_files(root, _paths(arguments)))
        share = 100.0 * documented / total if total else 100.0
        return ToolResult(f"Docstring coverage: {documented}/{total} ({share:.1f}%)\n"
                          + _lines("Missing", [f.text() for f in missing_items]))

    # ------------------------------------------------------------------ #
    # async / coverage
    # ------------------------------------------------------------------ #

    async def _async(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        files = analysis.python_files(root, _paths(arguments))
        found = analysis.async_pitfalls(root, files)
        return ToolResult(_lines(f"asyncio / threading pitfalls in {len(files)} files", [f.text() for f in found]))

    async def _coverage(self, arguments: dict, context: ToolContext, root: Path, python: str) -> ToolResult:
        if "coverage" not in await asyncio.to_thread(project.importable, python, ("coverage", "pytest")):
            return ToolResult.failure(project.missing("coverage", python))
        scratch = Path(tempfile.mkdtemp(prefix="coverage-", dir=context.workspace))
        data, report = scratch / ".coverage", scratch / "coverage.json"
        try:
            run, refusal = await self._execute(
                arguments, context, [python, "-m", "coverage", "run", f"--data-file={data}", "-m", "pytest", "-q",
                                     "-p", "no:cacheprovider", *_paths(arguments)], root, label="coverage run")
            if refusal:
                return refusal
            tests = self._tail(run, 3)
            run, refusal = await self._execute(arguments, context, [python, "-m", "coverage", "json",
                                                                    f"--data-file={data}", "-o", str(report)], root,
                                               label="coverage json")
            if refusal:
                return refusal
            text = report.read_text(encoding="utf-8") if report.is_file() else ""
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        total, files = runners.parse_coverage_json(text, root)
        if total is None:
            return ToolResult.failure(f"no coverage data (the tests did not run?):\n{tests}")
        rows = [f"{percent:5.1f}%  {name}" + (f"  missing: {runners.line_ranges(lines)}" if lines else "")
                for percent, name, lines in files if percent < 100]
        return ToolResult(f"Coverage: {total}% (tests: {tests.splitlines()[-1] if tests else '?'})\n"
                          + _lines("Files below 100%, lowest first", rows))
