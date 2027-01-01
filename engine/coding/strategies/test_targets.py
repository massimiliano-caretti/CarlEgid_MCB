"""
The `target` of run_tests turned into what each runner understands, and the answer when it selects no test.

Probe of 2026-12-26 on real runners: run_tests prints a failing test as "[1] c::tests::d" (cargo), "./b::TestF" (go),
"calc.test.js::add works" (node), and the model asks for exactly that name again. cargo took it as a filter that matches
nothing and ended with 0: "ALL PASSED - 0 passed" on a crate where every test fails. The same for `tests/a.rs`, for
`src/lib.rs` and for a wrong name; ctest too. go and node refused the name, node with a name filter that matches
nothing reports the file itself as a passing test. So:

  arguments(framework, root, target, script)   the runner's arguments for a file, a folder, a printed id or a bare name
  nothing_ran(framework, summary, output, target)   a green run in which no test ran: it proves nothing
  no_match_text(framework, root, target)       what is said then, with the nearest test names of the project
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Iterator
from pathlib import Path

from engine.coding.strategies.test_projects import PYTHON_TEST_NAME
from engine.coding.workspace.paths import IGNORED_DIRS
from engine.coding.verification.run_counts import only_files_passed
from engine.core import foreign_dirs

# Without it one file that does not import hides every other result: once it is fixed, the failures that were there all
# along look new. `cargo test --no-fail-fast` is the same for its test binaries.
KEEP_COLLECTING = "--continue-on-collection-errors"
MAX_FILES = 400
MAX_FILE_BYTES = 400_000
MAX_NAMES = 10
BARE_PYTHON = re.compile(r"[A-Za-z_]\w*(?:(?:::|\.)[A-Za-z_]\w*)*")
GO_TEST = re.compile(r"(?:Test|Example|Fuzz|Benchmark)\w*(?:/.*)?")
NOTHING_FOUND = re.compile(r"^ERROR: (?:file or directory )?not found: |\bno tests ran\b|^No tests were found|"
                           r"^Could not find '|^\d+ deselected\b", re.MULTILINE)
PER_TEST = frozenset({"go", "cargo", "node", "ctest"})
DEFINITIONS = {
    "pytest": ((".py",), re.compile(r"^[ \t]*(?:async[ \t]+)?def[ \t]+(test\w*)", re.MULTILINE)),
    "go": (("_test.go",), re.compile(r"^func[ \t]+(Test\w+)\(", re.MULTILINE)),
    "cargo": ((".rs",), re.compile(r"#\[(?:\w+::)*test[^\]]*\]\s*(?:#\[[^\]]*\]\s*)*(?:pub[ \t]+)?(?:async[ \t]+)?fn[ \t]+(\w+)")),
    "node": ((".js", ".mjs", ".cjs", ".ts", ".mts", ".tsx", ".jsx"),
             re.compile(r"\b(?:test|it)(?:\.\w+)?\([ \t]*(?:'((?:[^'\\\n]|\\.)+)'|\"((?:[^\"\\\n]|\\.)+)\"|`([^`$\n]+)`)")),
}
DEFINITIONS["npm"] = DEFINITIONS["node"]


def _inside(root: Path, name: str) -> Path | None:
    """The file or folder of the project the name is (None: not one)."""
    try:
        path = root / name
        return path if name and path.exists() and path.resolve().is_relative_to(root.resolve()) else None
    except (OSError, ValueError):
        return None


def arguments(framework: str, root: Path, target: str, script: str = "") -> list[str]:
    """The arguments selecting `target` ([] = the whole suite). `script`: the text of package.json's test script."""
    target = target.strip()
    if not target:
        return []
    builder = {"pytest": _pytest, "go": _go, "cargo": _cargo, "node": _node, "npm": _node}.get(framework)
    return builder(root, target, script) if builder else [target]


def _pytest(root: Path, target: str, _script: str) -> list[str]:
    if _inside(root, target.partition("::")[0]) is not None or not BARE_PYTHON.fullmatch(target):
        return [target]
    module = _inside(root, target.replace(".", "/") + ".py")
    if module is not None:                                  # "tests.test_cart"
        return [module.relative_to(root).as_posix()]
    parts = re.split(r"::|\.", target)
    # only the files that define it: another file that does not import says nothing about this test
    return ["-k", " and ".join(parts), *defining_files("pytest", root, parts[-1])]


def _go(root: Path, target: str, _script: str) -> list[str]:
    package, separator, name = target.partition("::")
    if not separator and _inside(root, target) is None and GO_TEST.fullmatch(target):
        package, separator, name = "", "::", target
    path = _inside(root, package)
    if path is not None:
        folder = path.parent if path.is_file() else path
        relative = folder.relative_to(root).as_posix()
        package = "." if relative == "." else f"./{relative}"
        if path.is_dir() and not separator and not any(folder.glob("*.go")):
            package += "/..."
    if not separator or name.startswith("["):               # "./b::[package]": the package that does not build
        return [package or "./..."]
    pattern = "/".join(f"^{re.escape(part)}$" for part in name.split("/"))
    return ["-run", pattern, package if package and package != "?" else "./..."]


def _cargo(root: Path, target: str, _script: str) -> list[str]:
    from engine.coding.verification.frameworks.cargo import cargo_selection, cargo_targets

    packages, binaries = cargo_targets(root)
    path = _inside(root, target)
    if path is not None and path.is_file() and path.suffix == ".rs":
        if path.parent.name == "tests" and path.stem.replace("-", "_") in binaries:
            return cargo_selection(root, None, [f"{path.stem.replace('-', '_')}::"])
        parts = path.relative_to(root).as_posix().split("/")
        if "src" in parts:                                  # a source file: the tests of its module
            inner = [p for p in Path(*parts[parts.index("src") + 1:]).with_suffix("").parts if p != "mod"]
            owner = _cargo_package(path, root)
            chosen = ["-p", owner] if owner in packages and len(packages) > 1 else []
            kind = {"lib": ["--lib"], "main": ["--bins"]}.get(inner[0]) if len(inner) == 1 else None
            if inner[:1] == ["bin"] and len(inner) > 1:
                kind = ["--bin", inner[1]]
            return chosen + (kind or ["::".join(inner) + "::"])
    if path is not None and path.is_dir():
        owner = _cargo_package(path, root)
        return ["-p", owner] if owner in packages else []
    binary, separator, name = target.partition("::")
    if separator and binary in binaries and name:
        selection = cargo_selection(root, None, [target])
        if "--doc" in selection:
            return [*selection, name]
        return [*selection, "--", "--exact", name]
    return ["-p", target] if target in packages else [target]


def _cargo_package(path: Path, root: Path) -> str:
    from engine.coding.verification.frameworks.cargo import _cargo_manifest

    for folder in [path, *path.parents]:
        name = (_cargo_manifest(folder / "Cargo.toml").get("package") or {}).get("name") \
            if (folder / "Cargo.toml").is_file() else None
        if isinstance(name, str):
            return name
        if folder == root:
            break
    return ""


def _node(root: Path, target: str, script: str) -> list[str]:
    file, separator, name = target.partition("::")
    if separator and _inside(root, file) is not None:
        name = name.split(" > ")[-1]
        if not name or name == file or name == Path(file).name:   # a file that does not load is named after itself
            return [file]
    elif _inside(root, target) is not None or re.search(r"[*/\\]|\.\w{1,4}$", target):
        return [target]
    else:
        file, name = "", target.split(" > ")[-1]
    option = _name_option(script, name)
    if not option:                                          # an unknown runner: the file alone is safe
        return [file] if file else [target]
    return [*option, *([file] if file else [])]


def _name_option(script: str, name: str) -> list[str]:
    if not script or re.search(r"\bnode\b[^&|;]*\s--test\b", script):
        return [f"--test-name-pattern=^{re.escape(name)}$"]
    if re.search(r"\b(?:jest|vitest|react-scripts)\b", script):
        return ["-t", re.escape(name)]
    return ["-g", name] if re.search(r"\bmocha\b", script) else []


def nothing_ran(framework: str, summary, output: str, target: str, arguments_used: list[str] = ()) -> bool:
    """No test ran, though the runner may have ended with 0 (a runner whose output is not read stays trusted)."""
    if summary.passed or summary.failed or summary.skipped:
        filtered = any(str(a).startswith("--test-name-pattern") for a in arguments_used)
        return filtered and not summary.failed and only_files_passed(output)
    if summary.ok:
        return framework in PER_TEST or bool(NOTHING_FOUND.search(output))
    return bool(target) and bool(NOTHING_FOUND.search(output))


def _definitions(framework: str, root: Path) -> Iterator[tuple[str, list[str]]]:
    """(file, names of its tests) read from the sources of the project (bounded)."""
    if framework not in DEFINITIONS:
        return
    suffixes, pattern = DEFINITIONS[framework]
    seen = 0
    for folder, folders, files in foreign_dirs.walk(root):
        folders[:] = sorted(d for d in folders if d not in IGNORED_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not name.endswith(suffixes):
                continue
            seen += 1
            if seen > MAX_FILES:
                return
            path = Path(folder) / name
            try:
                if path.stat().st_size <= MAX_FILE_BYTES:
                    found = pattern.findall(path.read_text(encoding="utf-8", errors="replace"))
                    names = [n if isinstance(n, str) else next(filter(None, n), "") for n in found]
                    yield path.relative_to(root).as_posix(), [n for n in names if n]
            except OSError:
                continue


def test_names(framework: str, root: Path) -> list[str]:
    """The tests defined in the project."""
    return list(dict.fromkeys(name for _, names in _definitions(framework, root) for name in names))


def defining_files(framework: str, root: Path, name: str) -> list[str]:
    return [file for file, names in _definitions(framework, root) if name in names]


def _scripts(root: Path, target: str) -> list[str]:
    """Python files named as tests that define none: programs that check by themselves (main(), a bare assert)."""
    asked = target.partition("::")[0]
    return [file for file, names in _definitions("pytest", root)
            if not names and PYTHON_TEST_NAME.match(file.rsplit("/", 1)[-1]) and asked in ("", file)]


def no_match_text(framework: str, root: Path, target: str) -> str:
    """The result of a run in which no test ran, never readable as a pass."""
    names = test_names(framework, root)
    scripts = _scripts(root, target) if framework == "pytest" else []
    if scripts:
        return (f"Tests (pytest): NO TESTS FOUND - no test ran, so nothing is verified. {', '.join(scripts[:3])} defines no "
                f"function named test_*: give its checks such names, or run it as a program (run_shell: python {scripts[0]}).")
    if not target:
        return (f"Tests ({framework}): NO TESTS FOUND - no test ran, so nothing is verified. "
                "Write the tests first, then run run_tests again.")
    wanted = re.split(r"::| > ", target)[-1]
    near = difflib.get_close_matches(wanted, names, n=MAX_NAMES, cutoff=0.4)
    shown = near + [name for name in names if name not in near][:MAX_NAMES - len(near)]
    more = f" (+{len(names) - len(shown)} more)" if len(names) > len(shown) else ""
    listed = f" Tests in the project: {', '.join(shown)}{more}." if shown else ""
    return (f"Tests ({framework}): NO TEST MATCHES {target!r} - no test ran, so nothing is verified.{listed} "
            "Give one of these names or a test file, or omit target to run them all.")


__all__ = ["KEEP_COLLECTING", "arguments", "defining_files", "no_match_text", "nothing_ran", "test_names"]
