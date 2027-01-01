"""
Command lines and output parsers of the python_dev tool (engine/tools/code/python_dev/). Pure functions: they build
argv lists and read outputs, the tool runs them under the sandbox.

Driver scripts (run with the PROJECT's interpreter through `python -c`, so the user's code is imported only inside the
sandboxed process; each prints one `CARLEGID_RESULT <json>` line):
  PROFILE_DRIVER  cProfile around a script / module (pytest included), the top functions by cumulative time and the
                  .prof file (readable by snakeviz / pstats)
  MEMORY_DRIVER   tracemalloc around a script / module: peak and the lines that allocated most
  DEBUG_DRIVER    pdb driven by a command list (breakpoints, continue, step, next, print, where...): the agent's own
                  debugger, no extra package; the transcript is what pdb printed
Parsers: mypy (static_checks.parse_mypy) plus the stub hints, pyright JSON, radon JSON, vulture lines, pip-audit
(security/vulnerabilities.parse_pip_audit), coverage JSON. Environment commands per manager (env_command), notebooks
to scripts, wheels / sdists / pyproject checks.
"""

from __future__ import annotations

import json
import re
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

RESULT_PREFIX = "CARLEGID_RESULT "
MAX_ROWS = 25

# --------------------------------------------------------------------------- #
# Drivers
# --------------------------------------------------------------------------- #

_RUN_TARGET = r'''
def _run_target(kind, target, argv):
    import runpy, sys
    sys.argv = [target, *argv]
    try:
        if kind == "module":
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(target)))
            runpy.run_path(target, run_name="__main__")
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    return 0
'''

PROFILE_DRIVER = _RUN_TARGET + r'''
import cProfile, json, pstats, sys
kind, target, out, top = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
argv = json.loads(sys.argv[5])
profile = cProfile.Profile()
profile.enable()
try:
    code = _run_target(kind, target, argv)
finally:
    profile.disable()
profile.dump_stats(out)
stats = pstats.Stats(profile)
rows = []
for (file, line, function), (cc, nc, tt, ct, callers) in stats.stats.items():
    if file == "<string>" or "runpy" in file or function in ("<built-in method builtins.exec>",
                                                             "<method 'disable' of '_lsprof.Profiler' objects>"):
        continue                                       # the driver's own frames
    rows.append({"function": function, "file": file, "line": line, "calls": nc, "primitive": cc,
                 "tottime": round(tt, 6), "cumtime": round(ct, 6)})
rows.sort(key=lambda r: -r["cumtime"])
print("CARLEGID_RESULT " + json.dumps({"exit": code, "total": round(stats.total_tt, 6), "rows": rows[:top],
                                       "by_self": sorted(rows, key=lambda r: -r["tottime"])[:top]}))
'''

MEMORY_DRIVER = _RUN_TARGET + r'''
import json, sys, tracemalloc
kind, target, top = sys.argv[1], sys.argv[2], int(sys.argv[3])
argv = json.loads(sys.argv[4])
tracemalloc.start(10)
try:
    code = _run_target(kind, target, argv)
finally:
    snapshot = tracemalloc.take_snapshot()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
snapshot = snapshot.filter_traces([tracemalloc.Filter(False, name) for name in (
    "<frozen importlib._bootstrap>", "<frozen importlib._bootstrap_external>", "<frozen runpy>", "<string>",
    tracemalloc.__file__, "<unknown>")])
rows = [{"where": str(stat.traceback[0]), "kib": round(stat.size / 1024, 1), "blocks": stat.count}
        for stat in snapshot.statistics("lineno")[:top]]
print("CARLEGID_RESULT " + json.dumps({"exit": code, "current_kib": round(current / 1024, 1),
                                       "peak_kib": round(peak / 1024, 1), "rows": rows}))
'''

DEBUG_DRIVER = _RUN_TARGET + r'''
import io, json, pdb, sys
kind, target = sys.argv[1], sys.argv[2]
argv, commands = json.loads(sys.argv[3]), json.loads(sys.argv[4])
transcript = io.StringIO()
debugger = pdb.Pdb(stdin=io.StringIO("\n".join(commands) + "\n"), stdout=transcript, nosigint=True)
debugger.use_rawinput = False
debugger.prompt = "(Pdb) "
code = 0
try:
    code = debugger.runcall(_run_target, kind, target, argv)
except BaseException as exc:
    transcript.write(f"\n[stopped: {type(exc).__name__}: {exc}]\n")
print("CARLEGID_RESULT " + json.dumps({"exit": code, "transcript": transcript.getvalue()[-20000:]}))
'''


def target_of(spec: str) -> tuple[str, str, list[str]]:
    """("script" | "module", target, argv) of a profiling / debugging target.

    'app.py --n 3'           -> script app.py with its arguments
    '-m package.cli --x'     -> module package.cli
    'tests/test_a.py::test_b' (a pytest node id) or 'pytest -k x' -> module pytest (quiet, no cache)"""
    import shlex

    parts = shlex.split(spec.strip())
    if not parts:
        raise ValueError("empty target")
    if parts[0] == "-m" and len(parts) > 1:
        return "module", parts[1], parts[2:]
    if parts[0] in ("pytest", "py.test"):
        return "module", "pytest", ["-q", "-p", "no:cacheprovider", *parts[1:]]
    if "::" in parts[0] or re.search(r"(^|/)test_[^/]*\.py$|_test\.py$", parts[0]):
        return "module", "pytest", ["-q", "-p", "no:cacheprovider", "-s", *parts]
    return "script", parts[0], parts[1:]


def driver_result(output: str) -> dict | None:
    for line in reversed((output or "").splitlines()):
        if line.startswith(RESULT_PREFIX):
            try:
                return json.loads(line[len(RESULT_PREFIX):])
            except ValueError:
                return None
    return None


def debug_commands(breakpoints: list[str], commands: list[str], max_commands: int = 40) -> list[str]:
    """pdb commands: the breakpoints, continue to the first one, the agent's commands, then quit."""
    script = [f"break {b.strip()}" for b in breakpoints if b.strip()]
    script.append("continue")
    script += [c.strip() for c in commands if c.strip()][:max_commands]
    script.append("quit")
    return script


def profile_rows_text(rows: list[dict], root: Path, limit: int = 15) -> list[str]:
    lines = []
    for row in rows[:limit]:
        file = str(row.get("file") or "")
        try:
            file = Path(file).resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            file = Path(file).name if "site-packages" in file or file.startswith("/") else file
        lines.append(f"  {row['cumtime']:.4f}s cum  {row['tottime']:.4f}s self  {row['calls']:>8} calls  "
                     f"{row['function']} ({file}:{row['line']})")
    return lines


# --------------------------------------------------------------------------- #
# Type checkers
# --------------------------------------------------------------------------- #

STUB_HINT = re.compile(r'pip install (types-[\w.\-]+)')
MISSING_STUBS = re.compile(r'(?:Library stubs not installed for|missing library stubs or py\.typed marker).*?"([\w.]+)"'
                           r'|"([\w.]+)".*?missing library stubs')


def mypy_command(runner: list[str], paths: list[str], strict: bool) -> list[str]:
    return [*runner, "--show-error-codes", "--no-color-output", "--no-error-summary", "--hide-error-context",
            *(["--strict"] if strict else []), *(paths or ["."])]


def stub_hints(output: str) -> list[str]:
    return sorted(set(STUB_HINT.findall(output or "")))


def pyright_config(paths: list[Path], strict: bool, python: str) -> dict:
    return {"include": [str(p) for p in paths], "typeCheckingMode": "strict" if strict else "standard",
            "reportMissingModuleSource": "none"} | ({"pythonPath": python} if python else {})


def parse_pyright(output: str, root: Path) -> tuple[list[str], dict]:
    """(problem lines 'file:line severity rule: message', summary counts)."""
    start = (output or "").find("{")
    if start < 0:
        return [], {}                                   # no JSON: pyright did not run (not "0 errors")
    try:
        data = json.loads(output[start:])
    except ValueError:
        return [], {}
    lines = []
    for item in data.get("generalDiagnostics") or []:
        file = str(item.get("file") or "")
        try:
            file = Path(file).resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, OSError):
            pass
        line = int(((item.get("range") or {}).get("start") or {}).get("line", 0)) + 1
        rule = f" [{item['rule']}]" if item.get("rule") else ""
        lines.append(f"{file}:{line} {item.get('severity', 'error')}{rule}: {item.get('message', '').splitlines()[0]}")
    summary = data.get("summary") or {}
    return lines, {key: summary.get(key, 0) for key in ("errorCount", "warningCount", "informationCount",
                                                         "filesAnalyzed")}


# --------------------------------------------------------------------------- #
# Quality, audit, coverage
# --------------------------------------------------------------------------- #

def parse_radon_cc(output: str, root: Path) -> list[tuple[int, str]]:
    """(complexity, 'file:line name grade') from `radon cc -j`, highest first."""
    try:
        data = json.loads(output or "{}")
    except ValueError:
        return []
    rows = []
    for file, blocks in data.items():
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict):
                continue
            name = f"{block['classname']}.{block['name']}" if block.get("classname") else block.get("name", "?")
            rows.append((int(block.get("complexity", 0)),
                         f"{_rel(file, root)}:{block.get('lineno', 0)} {name} ({block.get('rank', '?')})"))
    return sorted(rows, key=lambda r: -r[0])


def parse_radon_mi(output: str, root: Path) -> list[str]:
    try:
        data = json.loads(output or "{}")
    except ValueError:
        return []
    rows = [(float(v.get("mi", 0)), f"{_rel(f, root)}: MI {float(v.get('mi', 0)):.1f} ({v.get('rank', '?')})")
            for f, v in data.items() if isinstance(v, dict)]
    return [text for _, text in sorted(rows)]


VULTURE_LINE = re.compile(r"^(?P<file>[^:]+):(?P<line>\d+): (?P<what>.+?) \((?P<confidence>\d+)% confidence")


def parse_vulture(output: str, root: Path) -> list[str]:
    found = []
    for line in (output or "").splitlines():
        match = VULTURE_LINE.match(line.strip())
        if match:
            found.append(f"{_rel(match['file'], root)}:{match['line']} {match['what']} "
                         f"({match['confidence']}% confidence)")
    return found


def parse_coverage_json(text: str, root: Path) -> tuple[float | None, list[tuple[float, str, list[int]]]]:
    """(total percent, [(percent, file, missing lines)]) lowest coverage first."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return None, []
    total = (data.get("totals") or {}).get("percent_covered")
    files = []
    for name, info in (data.get("files") or {}).items():
        summary = info.get("summary") or {}
        files.append((float(summary.get("percent_covered", 0.0)), _rel(name, root),
                      [int(n) for n in info.get("missing_lines") or []]))
    return (round(float(total), 2) if total is not None else None), sorted(files)


def line_ranges(lines: list[int], limit: int = 12) -> str:
    """[1,2,3,7,9,10] -> '1-3, 7, 9-10' (at most `limit` ranges)."""
    ranges: list[list[int]] = []
    for number in sorted(set(lines)):
        if ranges and number == ranges[-1][1] + 1:
            ranges[-1][1] = number
        else:
            ranges.append([number, number])
    text = [f"{a}-{b}" if a != b else str(a) for a, b in ranges[:limit]]
    return ", ".join(text) + (f", ... (+{len(ranges) - limit} ranges)" if len(ranges) > limit else "")


def _rel(name: str, root: Path) -> str:
    try:
        return Path(name).resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return name


# --------------------------------------------------------------------------- #
# Environments
# --------------------------------------------------------------------------- #

ENV_CHANGES = ("sync", "lock", "create", "add", "remove")


def env_command(manager: str, operation: str, packages: list[str], python_version: str, project_python: str,
                program: str, root: Path) -> list[str] | str:
    """argv of an environment operation for the manager, or the reason it cannot be done."""
    version = python_version.strip()
    if manager == "uv":
        table = {"sync": ["sync"], "lock": ["lock"], "create": ["venv", *(["--python", version] if version else [])],
                 "add": ["add", *packages], "remove": ["remove", *packages]}
    elif manager == "poetry":
        table = {"sync": ["install", "--sync"], "lock": ["lock"], "create": ["env", "use", version or "python3"],
                 "add": ["add", *packages], "remove": ["remove", *packages]}
    elif manager == "pdm":
        table = {"sync": ["sync"], "lock": ["lock"], "create": ["venv", "create", *([version] if version else [])],
                 "add": ["add", *packages], "remove": ["remove", *packages]}
    elif manager == "pipenv":
        table = {"sync": ["sync", "--dev"], "lock": ["lock"], "create": ["--python", version or "3"],
                 "add": ["install", *packages], "remove": ["uninstall", *packages]}
    elif manager == "conda":
        spec = next((n for n in ("environment.yml", "environment.yaml") if (root / n).is_file()), "environment.yml")
        table = {"sync": ["env", "update", "--file", spec], "create": ["env", "create", "--file", spec],
                 "add": ["install", "--yes", *packages], "remove": ["remove", "--yes", *packages]}
        if operation == "lock":
            return "conda has no lockfile of its own: conda-lock (pip install conda-lock) does it, after the user's OK"
    elif manager == "pip":
        requirement = next((n for n in ("requirements.txt", "requirements-dev.txt") if (root / n).is_file()), "")
        pip = [project_python, "-m", "pip"]
        if operation == "create":
            return [program or project_python, "-m", "venv", ".venv"]
        if operation == "sync":
            if requirement:
                return [*pip, "install", "-r", requirement]
            if (root / "pyproject.toml").is_file() or (root / "setup.py").is_file():
                return [*pip, "install", "-e", "."]
            return "nothing to install from: no requirements.txt or pyproject.toml"
        if operation == "lock":
            return ("pip has no lockfile: `pip freeze` shows the installed versions, pip-tools (pip-compile) writes a "
                    "requirements lock after the user's OK")
        table = {"add": [*pip, "install", *packages], "remove": [*pip, "uninstall", "--yes", *packages]}
        return table.get(operation) or f"unknown operation {operation}"
    else:
        return "no environment manager recognised (no lockfile, pyproject, requirements or environment.yml)"
    if operation in ("add", "remove") and not packages:
        return f"{operation} needs the package names"
    argv = table.get(operation)
    return [program, *argv] if argv else f"unknown operation {operation} for {manager}"


def valid_requirements(packages: list[str]) -> list[str]:
    """Requirement names only: a leading '-' would be an option of the manager."""
    return [p for p in packages if re.fullmatch(r"[A-Za-z0-9_.\-\[\],<>=!~@ ]+", p) and not p.startswith("-")]


# --------------------------------------------------------------------------- #
# Notebooks
# --------------------------------------------------------------------------- #

def notebook_to_script(text: str) -> str:
    """The code cells of an .ipynb as a script; markdown cells become comments, IPython magics are commented out."""
    data = json.loads(text)
    language = (((data.get("metadata") or {}).get("kernelspec") or {}).get("language") or "python").lower()
    if language != "python":
        raise ValueError(f"the notebook's kernel is {language}, not Python")
    parts = []
    for number, cell in enumerate(data.get("cells") or [], 1):
        source = cell.get("source") or ""
        source = "".join(source) if isinstance(source, list) else str(source)
        if not source.strip():
            continue
        if cell.get("cell_type") == "markdown":
            parts.append("\n".join(f"# {line}".rstrip() for line in source.splitlines()))
        elif cell.get("cell_type") == "code":
            lines = [f"# {line}  (IPython magic)" if line.lstrip().startswith(("%", "!")) else line
                     for line in source.splitlines()]
            parts.append(f"# In[{number}]:\n" + "\n".join(lines))
    return "\n\n\n".join(parts).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Packages
# --------------------------------------------------------------------------- #

@dataclass
class PackageReport:
    kind: str                                   # wheel | sdist
    metadata: dict[str, list[str]] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def text(self, max_files: int = 40) -> str:
        meta = self.metadata
        lines = [f"{self.kind}: {_first(meta, 'Name')} {_first(meta, 'Version')}",
                 f"Requires-Python: {_first(meta, 'Requires-Python') or '(not declared)'}",
                 f"License: {_first(meta, 'License-Expression') or _first(meta, 'License') or '(not declared)'}",
                 f"Dependencies ({len(meta.get('Requires-Dist', []))}): "
                 + (", ".join(meta.get("Requires-Dist", [])[:20]) or "none"),
                 f"Files ({len(self.files)}): " + ", ".join(self.files[:max_files])
                 + (" ..." if len(self.files) > max_files else "")]
        lines.append("Problems: " + ("; ".join(self.problems) if self.problems else "none found"))
        return "\n".join(lines)


def _first(meta: dict[str, list[str]], key: str) -> str:
    return (meta.get(key) or [""])[0]


def parse_metadata(text: str) -> dict[str, list[str]]:
    meta: dict[str, list[str]] = {}
    for line in text.split("\n\n", 1)[0].splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            key, value = line.split(":", 1)
            meta.setdefault(key.strip(), []).append(value.strip())
    return meta


def inspect_package(path: Path) -> PackageReport:
    """What a wheel or an sdist contains, read from the archive (nothing is extracted or run)."""
    name = path.name
    if name.endswith(".whl"):
        report = PackageReport("wheel")
        with zipfile.ZipFile(path) as archive:
            report.files = archive.namelist()
            metadata = next((n for n in report.files if n.endswith(".dist-info/METADATA")), "")
            if metadata:
                report.metadata = parse_metadata(archive.read(metadata).decode("utf-8", errors="replace"))
            else:
                report.problems.append("no .dist-info/METADATA")
    elif name.endswith((".tar.gz", ".tgz", ".zip")):
        report = PackageReport("sdist")
        if name.endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                report.files = archive.namelist()
                pkg_info = next((n for n in report.files if n.count("/") == 1 and n.endswith("/PKG-INFO")), "")
                text = archive.read(pkg_info).decode("utf-8", errors="replace") if pkg_info else ""
        else:
            with tarfile.open(path, "r:*") as archive:
                members = archive.getmembers()
                report.files = [m.name for m in members]
                member = next((m for m in members if m.name.count("/") == 1 and m.name.endswith("/PKG-INFO")), None)
                handle = archive.extractfile(member) if member is not None else None
                text = handle.read().decode("utf-8", errors="replace") if handle is not None else ""
        if text:
            report.metadata = parse_metadata(text)
        else:
            report.problems.append("no PKG-INFO at the top level")
    else:
        raise ValueError("not a wheel (.whl) or an sdist (.tar.gz / .zip)")
    junk = [f for f in report.files if "__pycache__" in f or f.endswith((".pyc", ".pyo")) or "/.git/" in f
            or f.endswith((".DS_Store", ".env"))]
    if junk:
        report.problems.append(f"{len(junk)} files that do not belong in a distribution (e.g. {junk[0]})")
    if report.kind == "wheel" and any(re.search(r"(^|/)tests?/", f) for f in report.files):
        report.problems.append("the tests are packaged inside the wheel")
    if not _first(report.metadata, "Requires-Python"):
        report.problems.append("Requires-Python not declared")
    return report


REQUIRED_PROJECT_FIELDS = ("name", "description", "readme", "requires-python")


def check_pyproject(root: Path) -> list[str]:
    """Publishing readiness of pyproject.toml [project]: the problems found ([] = ready)."""
    import tomllib

    try:
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ["no pyproject.toml (the standard place for the package metadata)"]
    except (OSError, ValueError) as exc:
        return [f"pyproject.toml is not valid TOML: {exc}"]
    problems = []
    if "build-system" not in data:
        problems.append("no [build-system] table (build backend undeclared)")
    project = data.get("project")
    if not isinstance(project, dict):
        return problems + ["no [project] table"]
    dynamic = set(project.get("dynamic") or [])
    for key in REQUIRED_PROJECT_FIELDS:
        if key not in project and key not in dynamic:
            problems.append(f"[project] has no {key}")
    if "version" not in project and "version" not in dynamic:
        problems.append("[project] has no version (nor dynamic = [\"version\"])")
    if "license" not in project and "license" not in dynamic and "license-files" not in project:
        problems.append("[project] has no license")
    readme = project.get("readme")
    if isinstance(readme, str) and not (root / readme).is_file():
        problems.append(f"the readme {readme} does not exist")
    if not any((root / n).is_file() for n in ("CHANGELOG.md", "CHANGELOG.rst", "CHANGES.md", "HISTORY.md",
                                               "CHANGELOG", "docs/changelog.md")):
        problems.append("no changelog (CHANGELOG.md)")
    return problems
