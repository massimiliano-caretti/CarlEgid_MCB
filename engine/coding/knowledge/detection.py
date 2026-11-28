"""
Deterministic detection for the knowledge base: build / test / run / lint commands (manifests, test planner,
CarlEgid.md) and coding conventions counted on sample files (Python, JavaScript; the other languages in
conventions_langs.py) or read from the linters' configuration. Part of engine/coding/turn/project_knowledge.py (the facade re-exports every name).
"""

from __future__ import annotations

import ast
import io
import logging
import re
import tokenize
from collections import Counter
from pathlib import Path

import yaml

from engine.coding.knowledge.base import (MAJORITY, MAX_SAMPLE_BYTES, MAX_SAMPLE_FILES, _json, _read, _toml,
                                          is_test_path, walk_sources)

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

TEST_COMMANDS = {"pytest": "python -m pytest", "unittest": "python -m unittest", "go": "go test ./...",
                 "cargo": "cargo test", "maven": "mvn test", "gradle": "gradle test", "dotnet": "dotnet test",
                 "ctest": "ctest", "rspec": "bundle exec rspec", "mix": "mix test", "swift": "swift test",
                 "dart": "dart test", "bazel": "bazel test //...", "deno": "deno test", "phpunit": "vendor/bin/phpunit"}


def _make_targets(root: Path) -> set[str]:
    for name in ("GNUmakefile", "makefile", "Makefile"):
        text = _read(root / name)
        if text:
            return set(re.findall(r"^([A-Za-z][\w.-]*)\s*:(?!=)", text, re.MULTILINE))
    return set()


def detect_commands(root: Path) -> dict[str, str]:
    """build / test / run / lint / format commands of the project (deterministic; only what is detected)."""
    root = Path(root)
    commands: dict[str, str] = {}

    def put(kind: str, command: str) -> None:
        if command and kind not in commands:
            commands[kind] = command

    try:
        from engine.coding.verification.frameworks import configured_command
        put("test", configured_command(root))
    except Exception as exc:
        logger.debug("Configured test command not detected: %s", exc)
    package = _json(root / "package.json")
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    if package:
        try:
            from engine.coding.verification.build_adapters import js_package_manager
            manager = js_package_manager(root)
        except Exception:
            manager = "npm"
        for kind, names in (("build", ("build",)), ("test", ("test",)), ("lint", ("lint",)), ("format", ("format",)),
                            ("run", ("dev", "start", "serve"))):
            for name in names:
                if name in scripts:
                    put(kind, f"{manager} test" if name == "test" else f"{manager} run {name}")
                    break
    targets = _make_targets(root)
    for kind, names in (("build", ("build", "all")), ("test", ("test", "check")), ("lint", ("lint",)),
                        ("format", ("format", "fmt")), ("run", ("run", "serve", "start"))):
        for name in names:
            if name in targets:
                put(kind, f"make {name}")
                break
    pyproject = _toml(root / "pyproject.toml")
    tool = pyproject.get("tool", {}) if isinstance(pyproject.get("tool"), dict) else {}
    python_project = bool(pyproject) or (root / "setup.py").is_file() or (root / "requirements.txt").is_file()
    if python_project:
        manifest_text = _read(root / "pyproject.toml") + _read(root / "requirements-dev.txt") + _read(root / "requirements.txt")
        if "ruff" in tool or (root / "ruff.toml").is_file() or (root / ".ruff.toml").is_file() or re.search(r"\bruff\b", manifest_text):
            put("lint", "ruff check .")
        elif (root / ".flake8").is_file() or "[flake8]" in _read(root / "setup.cfg") + _read(root / "tox.ini"):
            put("lint", "flake8")
        if "mypy" in tool or (root / "mypy.ini").is_file():
            put("typecheck", "mypy .")
        if "black" in tool:
            put("format", "black .")
        elif "ruff" in tool and isinstance(tool.get("ruff"), dict) and "format" in tool["ruff"]:
            put("format", "ruff format .")
        if pyproject.get("build-system"):
            put("build", "python -m build")
        project = pyproject.get("project") if isinstance(pyproject.get("project"), dict) else {}
        entry = next(iter((project.get("scripts") or {}).keys()), "") if isinstance(project.get("scripts"), dict) else ""
        if entry:
            put("run", entry)
        for name, command in (("manage.py", "python manage.py runserver"), ("main.py", "python main.py"),
                              ("app.py", "python app.py")):
            if (root / name).is_file():
                put("run", command)
                break
    if (root / "Cargo.toml").is_file():
        put("build", "cargo build")
        put("test", "cargo test")
        put("lint", "cargo clippy")
        put("format", "cargo fmt")
        put("run", "cargo run")
    if (root / "go.mod").is_file():
        put("build", "go build ./...")
        put("test", "go test ./...")
        put("lint", "golangci-lint run" if any((root / n).is_file() for n in (".golangci.yml", ".golangci.yaml"))
            else "go vet ./...")
        put("format", "gofmt -w .")
    if (root / "CMakeLists.txt").is_file():
        put("build", "cmake -B build && cmake --build build")
    if "test" not in commands:
        try:
            from engine.coding.strategies.test_runner import plan_tests
            plan = plan_tests(root, "", "python", root / ".carlegid_junit.xml")
            if plan is not None:
                put("test", TEST_COMMANDS.get(plan.framework, f"run_tests ({plan.framework})"))
        except Exception as exc:
            logger.debug("Test plan not detected: %s", exc)
    return commands


# --------------------------------------------------------------------------- #
# Conventions (deterministic)
# --------------------------------------------------------------------------- #

def _share(part: float, whole: float) -> float:
    return part / whole if whole else 0.0


def _percent(part: float, whole: float) -> str:
    return f"{round(100 * _share(part, whole))}%"


def sample_files(root: Path, files: list[Path], suffixes: set[str], limit: int = MAX_SAMPLE_FILES) -> list[Path]:
    """Spread sample: files of the given languages from every folder (largest first within each folder)."""
    by_folder: dict[Path, list[Path]] = {}
    for relative in files:
        if relative.suffix.lower() in suffixes:
            by_folder.setdefault(relative.parent, []).append(relative)
    for folder in by_folder.values():
        folder.sort(key=lambda path: -((root / path).stat().st_size if (root / path).exists() else 0))
    picked: list[Path] = []
    while len(picked) < limit and any(by_folder.values()):
        for folder in sorted(by_folder):
            if by_folder[folder]:
                picked.append(by_folder[folder].pop(0))
                if len(picked) >= limit:
                    break
    return picked


def _indentation(lines: list[str]) -> Counter:
    units: Counter = Counter()
    for line in lines:
        if line.startswith("\t"):
            units["tabs"] += 1
        else:
            stripped = len(line) - len(line.lstrip(" "))
            if stripped and line.strip():
                units[stripped] += 1
    if "tabs" in units and units["tabs"] > sum(v for k, v in units.items() if k != "tabs"):
        return Counter({"tabs": units["tabs"]})
    spaces = Counter()
    for width, count in units.items():
        if width == "tabs":
            continue
        for unit in (2, 4):
            if width % unit == 0:
                spaces[unit] += count
    if spaces.get(2) and spaces.get(4) and spaces[4] >= MAJORITY * spaces[2]:
        spaces = Counter({4: spaces[4], 2: spaces[2] - spaces[4]})
    return spaces


def python_conventions(root: Path, files: list[Path]) -> list[str]:
    code = [f for f in files if f.suffix == ".py" and not is_test_path(f)]
    tests = [f for f in files if f.suffix == ".py" and is_test_path(f)]
    sample = sample_files(root, code, {".py"})
    stats = Counter()
    lines_all: list[str] = []
    budget = MAX_SAMPLE_BYTES
    for relative in sample:
        text = _read(root / relative, 120_000)
        budget -= len(text)
        if budget < 0:
            break
        lines_all += text.splitlines()
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            continue
        stats["files"] += 1
        if "from __future__ import annotations" in text:
            stats["future_annotations"] += 1
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stats["functions"] += 1
                if re.fullmatch(r"_{0,2}[a-z][a-z0-9_]*_{0,2}", node.name):
                    stats["snake_functions"] += 1
                arguments = [a for a in node.args.args + node.args.kwonlyargs if a.arg not in ("self", "cls")]
                if node.returns is not None or any(a.annotation is not None for a in arguments):
                    stats["annotated"] += 1
                if not node.name.startswith("_"):
                    stats["public_functions"] += 1
                    if ast.get_docstring(node):
                        stats["documented_functions"] += 1
            elif isinstance(node, ast.ClassDef):
                stats["classes"] += 1
                if re.fullmatch(r"_?[A-Z][A-Za-z0-9]*", node.name):
                    stats["pascal_classes"] += 1
                bases = [getattr(b, "id", getattr(b, "attr", "")) for b in node.bases]
                if any(str(b).endswith(("Error", "Exception")) for b in bases):
                    stats["custom_exceptions"] += 1
                if any(isinstance(d, ast.Name) and d.id == "dataclass" or isinstance(d, ast.Call) and getattr(d.func, "id", "") == "dataclass"
                       for d in node.decorator_list):
                    stats["dataclasses"] += 1
            elif isinstance(node, ast.ExceptHandler):
                stats["handlers"] += 1
                if node.type is None:
                    stats["bare_except"] += 1
                elif isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException"):
                    stats["broad_except"] += 1
            elif isinstance(node, ast.Raise) and node.cause is not None:
                stats["raise_from"] += 1
            elif isinstance(node, ast.JoinedStr):
                stats["fstrings"] += 1
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Attribute) and func.attr == "format" and isinstance(func.value, ast.Constant):
                    stats["format_calls"] += 1
                if isinstance(func, ast.Name) and func.id == "print":
                    stats["prints"] += 1
                if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in ("logger", "logging", "log"):
                    stats["logging_calls"] += 1
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) \
                    and isinstance(node.left.value, str):
                stats["percent_format"] += 1
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os" and node.attr == "path":
                stats["os_path"] += 1
            elif isinstance(node, ast.Name) and node.id == "Path":
                stats["pathlib"] += 1
        try:
            for token in tokenize.generate_tokens(io.StringIO(text).readline):
                if token.type == tokenize.STRING:
                    body = token.string.lstrip("rbuRBUfF")
                    if body.startswith(('"""', "'''")):
                        continue
                    stats["double_quotes" if body.startswith('"') else "single_quotes"] += 1
        except (tokenize.TokenError, IndentationError, SyntaxError):
            pass
    if not stats["files"]:
        return []
    result: list[str] = []
    indent = _indentation(lines_all)
    if indent:
        unit, count = indent.most_common(1)[0]
        if _share(count, sum(indent.values())) >= MAJORITY:
            result.append(f"Python indentation: {'tabs' if unit == 'tabs' else f'{unit} spaces'}")
    quotes = stats["double_quotes"] + stats["single_quotes"]
    if quotes >= 10:
        preferred = "double" if stats["double_quotes"] >= stats["single_quotes"] else "single"
        if _share(max(stats["double_quotes"], stats["single_quotes"]), quotes) >= MAJORITY:
            result.append(f"Strings: {preferred} quotes ({_percent(max(stats['double_quotes'], stats['single_quotes']), quotes)})")
    naming = []
    if stats["functions"] >= 5 and _share(stats["snake_functions"], stats["functions"]) >= MAJORITY:
        naming.append("snake_case functions")
    if stats["classes"] >= 2 and _share(stats["pascal_classes"], stats["classes"]) >= MAJORITY:
        naming.append("PascalCase classes")
    if naming:
        result.append("Naming: " + ", ".join(naming))
    if stats["functions"] >= 5:
        share = _share(stats["annotated"], stats["functions"])
        if share >= MAJORITY:
            result.append(f"Type hints on functions ({_percent(stats['annotated'], stats['functions'])})"
                          + ("; `from __future__ import annotations`" if _share(stats["future_annotations"], stats["files"]) >= 0.5 else ""))
        elif share <= 0.2:
            result.append("Type hints are rarely used")
    if stats["public_functions"] >= 5:
        share = _share(stats["documented_functions"], stats["public_functions"])
        if share >= 0.6:
            result.append(f"Docstrings on public functions ({_percent(stats['documented_functions'], stats['public_functions'])})")
    formats = {"f-strings": stats["fstrings"], "str.format": stats["format_calls"], "% formatting": stats["percent_format"]}
    total_formats = sum(formats.values())
    if total_formats >= 5:
        name, count = max(formats.items(), key=lambda item: item[1])
        if _share(count, total_formats) >= MAJORITY:
            result.append(f"String formatting: {name}")
    if stats["pathlib"] + stats["os_path"] >= 5:
        if _share(stats["pathlib"], stats["pathlib"] + stats["os_path"]) >= MAJORITY:
            result.append("Paths: pathlib.Path (not os.path)")
        elif _share(stats["os_path"], stats["pathlib"] + stats["os_path"]) >= MAJORITY:
            result.append("Paths: os.path")
    errors = []
    if stats["custom_exceptions"]:
        errors.append(f"{stats['custom_exceptions']} custom exception classes")
    if stats["raise_from"]:
        errors.append("`raise ... from` chaining")
    if stats["handlers"] >= 3:
        if stats["bare_except"] == 0:
            errors.append("no bare `except:`")
        if _share(stats["broad_except"], stats["handlers"]) >= 0.5:
            errors.append("broad `except Exception` handlers are common (usually logged)")
    if stats["logging_calls"] + stats["prints"] >= 5:
        errors.append("logging module" if stats["logging_calls"] >= stats["prints"] else "print for output")
    if errors:
        result.append("Error handling / output: " + ", ".join(errors))
    if stats["dataclasses"] >= 2:
        result.append(f"Data containers: @dataclass ({stats['dataclasses']} in the sample)")
    result += python_test_conventions(root, tests)
    return result


def python_test_conventions(root: Path, tests: list[Path]) -> list[str]:
    if not tests:
        return []
    stats = Counter()
    for relative in sample_files(root, tests, {".py"}, 25):
        text = _read(root / relative, 80_000)
        stats["files"] += 1
        stats["test_functions"] += len(re.findall(r"^def test_\w+", text, re.MULTILINE))
        stats["testcase"] += len(re.findall(r"class \w+\((unittest\.)?TestCase\)", text))
        stats["fixtures"] += text.count("@pytest.fixture")
        stats["parametrize"] += text.count("pytest.mark.parametrize")
        stats["monkeypatch"] += text.count("monkeypatch")
        stats["mock"] += len(re.findall(r"\bmock\b|MagicMock|patch\(", text))
    folders = Counter(str(Path(*t.parts[:1])) if len(t.parts) > 1 else "." for t in tests)
    location = folders.most_common(1)[0][0]
    names = Counter("test_*.py" if t.name.startswith("test_") else "*_test.py" for t in tests)
    style = "pytest functions" if stats["test_functions"] >= stats["testcase"] else "unittest.TestCase classes"
    extras = [name for name, key in (("fixtures", "fixtures"), ("parametrize", "parametrize"), ("monkeypatch", "monkeypatch"),
                                     ("mocks", "mock")) if stats[key]]
    line = f"Tests: {style} in {location}/ ({names.most_common(1)[0][0]})"
    if extras:
        line += "; uses " + ", ".join(extras)
    return [line]


def js_conventions(root: Path, files: list[Path]) -> list[str]:
    suffixes = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"}
    code = [f for f in files if f.suffix in suffixes and not is_test_path(f)]
    if not code:
        return []
    stats = Counter()
    lines_all: list[str] = []
    for relative in sample_files(root, code, suffixes):
        text = _read(root / relative, 120_000)
        lines = text.splitlines()
        lines_all += lines
        statements = [l.rstrip() for l in lines if l.strip() and not l.strip().startswith(("//", "*", "/*", "{", "}", "@"))
                      and not l.rstrip().endswith(("{", "(", "[", ",", "=>", "&&", "||", "?", ":"))]
        stats["statements"] += len(statements)
        stats["semicolons"] += sum(1 for l in statements if l.endswith(";"))
        stats["single"] += len(re.findall(r"'[^'\n]*'", text))
        stats["double"] += len(re.findall(r'"[^"\n]*"', text))
        stats["var"] += len(re.findall(r"\bvar\s", text))
        stats["letconst"] += len(re.findall(r"\b(let|const)\s", text))
        stats["esm"] += len(re.findall(r"^\s*import\s.+from\s", text, re.MULTILINE))
        stats["cjs"] += len(re.findall(r"\brequire\(", text))
        stats["camel"] += len(re.findall(r"\bfunction\s+[a-z][A-Za-z0-9]*\b|\bconst\s+[a-z][A-Za-z0-9]*\s*=", text))
        stats["snake"] += len(re.findall(r"\bfunction\s+[a-z]+_[a-z_]+\b|\bconst\s+[a-z]+_[a-z_]+\s*=", text))
    result = []
    indent = _indentation(lines_all)
    if indent:
        unit, count = indent.most_common(1)[0]
        if _share(count, sum(indent.values())) >= MAJORITY:
            result.append(f"JS/TS indentation: {'tabs' if unit == 'tabs' else f'{unit} spaces'}")
    if stats["statements"] >= 20:
        share = _share(stats["semicolons"], stats["statements"])
        if share >= MAJORITY:
            result.append("JS/TS: semicolons at the end of statements")
        elif share <= 0.15:
            result.append("JS/TS: no semicolons")
    quotes = stats["single"] + stats["double"]
    if quotes >= 10 and _share(max(stats["single"], stats["double"]), quotes) >= MAJORITY:
        result.append(f"JS/TS strings: {'single' if stats['single'] > stats['double'] else 'double'} quotes")
    if stats["letconst"] + stats["var"] >= 5 and _share(stats["letconst"], stats["letconst"] + stats["var"]) >= 0.9:
        result.append("JS/TS: const/let, never var")
    if stats["esm"] + stats["cjs"] >= 3:
        result.append("JS/TS modules: " + ("ES modules (import/export)" if stats["esm"] >= stats["cjs"] else "CommonJS (require)"))
    if stats["camel"] + stats["snake"] >= 5 and _share(stats["camel"], stats["camel"] + stats["snake"]) >= MAJORITY:
        result.append("JS/TS naming: camelCase functions and variables")
    package = _json(root / "package.json")
    dev = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})} if package else {}
    framework = next((name for name in ("vitest", "jest", "mocha", "ava", "@playwright/test", "cypress") if name in dev), "")
    tests = [f for f in files if f.suffix in suffixes and is_test_path(f)]
    if framework or tests:
        pattern = Counter(re.sub(r"^.*?(\.(test|spec))?(\.\w+)$", r"*\1\3", t.name) for t in tests).most_common(1)
        result.append(f"JS/TS tests: {framework or 'test files'}" + (f" ({pattern[0][0]})" if pattern else ""))
    return result


def linter_conventions(root: Path) -> list[str]:
    """Formatting / lint rules from the configuration files."""
    result: list[str] = []
    tool = _toml(root / "pyproject.toml").get("tool", {})
    tool = tool if isinstance(tool, dict) else {}
    ruff = tool.get("ruff") if isinstance(tool.get("ruff"), dict) else _toml(root / "ruff.toml") or _toml(root / ".ruff.toml")
    if ruff:
        details = []
        if ruff.get("line-length"):
            details.append(f"line length {ruff['line-length']}")
        lint = ruff.get("lint") if isinstance(ruff.get("lint"), dict) else ruff
        if lint.get("select"):
            details.append("rules " + ",".join(map(str, lint["select"]))[:80])
        result.append("ruff" + (f": {', '.join(details)}" if details else " configured"))
    black = tool.get("black")
    if isinstance(black, dict):
        result.append("black" + (f": line length {black['line-length']}" if black.get("line-length") else ""))
    if isinstance(tool.get("isort"), dict):
        result.append("isort" + (f" (profile {tool['isort']['profile']})" if tool["isort"].get("profile") else ""))
    mypy = tool.get("mypy")
    if isinstance(mypy, dict):
        result.append("mypy" + (" strict" if mypy.get("strict") else ""))
    for name in (".flake8", "setup.cfg", "tox.ini"):
        text = _read(root / name)
        match = re.search(r"\[flake8\][^\[]*?max-line-length\s*=\s*(\d+)", text, re.DOTALL)
        if match:
            result.append(f"flake8: max line length {match.group(1)}")
            break
    editor = _read(root / ".editorconfig")
    if editor:
        style = re.search(r"indent_style\s*=\s*(\w+)", editor)
        size = re.search(r"indent_size\s*=\s*(\d+)", editor)
        if style or size:
            result.append(".editorconfig: " + " ".join(filter(None, [style and style.group(1), size and f"size {size.group(1)}"])))
    prettier = next((root / name for name in (".prettierrc", ".prettierrc.json", ".prettierrc.yaml", ".prettierrc.yml")
                     if (root / name).is_file()), None)
    package = _json(root / "package.json")
    options: dict = {}
    if prettier is not None:
        try:
            loaded = yaml.safe_load(_read(prettier))
            options = loaded if isinstance(loaded, dict) else {}
        except yaml.YAMLError:
            options = {}
    elif isinstance(package.get("prettier"), dict):
        options = package["prettier"]
    if prettier is not None or options:
        details = [f"{key}={value}" for key, value in options.items() if key in ("semi", "singleQuote", "tabWidth", "printWidth", "trailingComma")]
        result.append("prettier" + (f": {', '.join(details)}" if details else " configured"))
    if any((root / name).exists() for name in (".eslintrc", ".eslintrc.js", ".eslintrc.json", ".eslintrc.cjs", ".eslintrc.yml",
                                                "eslint.config.js", "eslint.config.mjs", "eslint.config.cjs")):
        result.append("eslint configured")
    tsconfig = _json(root / "tsconfig.json")
    if isinstance(tsconfig.get("compilerOptions"), dict) and tsconfig["compilerOptions"].get("strict"):
        result.append("TypeScript strict mode")
    rustfmt = _toml(root / "rustfmt.toml") or _toml(root / ".rustfmt.toml")
    if rustfmt.get("max_width"):
        result.append(f"rustfmt: max width {rustfmt['max_width']}")
    clang = _read(root / ".clang-format")
    match = re.search(r"BasedOnStyle:\s*(\w+)", clang)
    if match:
        result.append(f"clang-format: {match.group(1)} style")
    return ["Configured tools: " + "; ".join(result)] if result else []


def extract_conventions(root: Path, files: list[Path] | None = None) -> list[str]:
    from engine.coding.knowledge.conventions_langs import other_conventions  # imports this module
    root = Path(root)
    files = walk_sources(root) if files is None else files
    return (linter_conventions(root) + python_conventions(root, files) + js_conventions(root, files)
            + other_conventions(root, files))
