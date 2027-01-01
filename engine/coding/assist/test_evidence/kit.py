"""
The test-writing kit (agent.test_evidence): the project's runner, the exact first lines of the test file and how to
write it in batches. Deterministic, read from the project's files; no model call.

Night trial 2026-12-20 (docs/research/2026-12-22-test-writing.md): every arm lost v2/13, v2/14 and v2/20.
  - one write of the whole file: 4,622 tokens (v2/13, 154 s of decode), 3,401 (v2/14, 100 s), 1,434 + 2,589 (v2/20),
    then most of the rest of the 300 s fixing tests one by one;
  - an assertion API of another library: v2/14 called chai's `assert.propertyVal` on node:assert (5 of its 8
    failures), v2/20 used `Store` without importing it.
The kit names the runner and its assertions (and what is NOT there), gives the import line of the module under test
from the test file's folder, and asks for a first batch of at most BATCH tests run at once, then the next ones.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from engine.coding.assist.test_evidence.api import ModuleApi

BATCH = 8
TEST_PATH = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*(?:test_[\w-]+\.py|[\w-]+_test\.py|[\w.-]+\.(?:test|spec)\."
                       r"(?:m?js|cjs|ts|tsx|jsx)|[\w-]+_test\.go))(?![\w/-])")

RUNNERS = {
    "pytest": ("pytest",
               "plain `assert value == expected`; an error: `with pytest.raises(ValueError, match=\"part of the "
               "message\"):` (match is a regular expression: escape ( ) . $ with re.escape or leave them out)"),
    "node": ("node:test",
             "first lines `import { test } from \"node:test\";` and `import assert from \"node:assert/strict\";`; "
             "assertions: assert.equal, assert.deepEqual (arrays and objects), assert.notEqual, assert.ok, assert.match, "
             "assert.throws(() => f(x), { name: \"TypeError\", message: \"...\" }); node:assert has NO propertyVal, "
             "include, lengthOf or expect (those are chai / jest)"),
    "jest": ("jest", "expect(value).toBe(x) for primitives, toEqual(x) for arrays and objects, "
                     "expect(() => f(x)).toThrow(\"message\"); test(\"name\", () => { ... })"),
    "vitest": ("vitest", "first line `import { test, expect } from \"vitest\";`; expect(value).toBe(x), toEqual(x), "
                         "expect(() => f(x)).toThrow(\"message\")"),
    "go": ("go test", "func TestName(t *testing.T) { if got := F(x); got != want { t.Errorf(\"F(%v) = %v, want %v\", "
                      "x, got, want) } } in a _test.go file of the same package"),
    "cargo": ("cargo test", "#[cfg(test)] mod tests { use super::*; #[test] fn name() { assert_eq!(f(x), want); } }"),
}


def _package(root: Path) -> dict:
    try:
        return json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def runner_of(root: Path) -> str:
    """pytest | node | jest | vitest | go | cargo | "" (read from the project's files, nothing run)."""
    package = _package(root)
    if package or (root / "package.json").is_file():
        deps = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
        script = str((package.get("scripts") or {}).get("test", ""))
        for name in ("vitest", "jest"):
            if name in deps or name in script:
                return name
        if "mocha" in deps or "mocha" in script or "ava" in deps:
            return ""                                      # a runner the kit does not describe
        return "node"
    if any((root / name).exists() for name in ("pytest.ini", "conftest.py", "tox.ini", "setup.cfg")) or \
            (root / "pyproject.toml").exists() or (root / "tests").is_dir() and any((root / "tests").glob("test_*.py")):
        return "pytest"
    if (root / "go.mod").exists():
        return "go"
    if (root / "Cargo.toml").exists():
        return "cargo"
    return ""


def test_file_of(request_text: str, root: Path, apis: list[ModuleApi], runner: str) -> str:
    """The test file the request names, else a conventional one in the project's tests folder."""
    match = TEST_PATH.search(request_text or "")
    if match:
        return match.group(1)
    from engine.coding.verification.acceptance import tests_folder
    folder = tests_folder(root) or ("tests/" if runner == "pytest" else "test/")
    stem = Path(apis[0].path).stem if apis else "module"
    if runner == "pytest":
        return f"{folder}test_{stem}.py"
    return f"{folder}{stem}.test.{'mjs' if runner == 'node' else 'js'}"


def import_line(api: ModuleApi, test_file: str) -> str:
    names = ", ".join(api.names)
    if api.language == "python":
        return f"from {api.module} import {names}" if api.module else ""
    relative = os.path.relpath(api.path, str(Path(test_file).parent) or ".").replace(os.sep, "/")
    relative = relative if relative.startswith(".") else "./" + relative
    if api.commonjs:
        return f"const {{ {names} }} = require(\"{relative}\");"
    return f"import {{ {names} }} from \"{relative}\";"


def kit_note(root: Path, request_text: str, apis: list[ModuleApi], pins_current: bool) -> str:
    """The note ("" when no runner is recognised)."""
    runner = runner_of(Path(root))
    if runner not in RUNNERS:
        return ""
    label, how = RUNNERS[runner]
    test_file = test_file_of(request_text, Path(root), apis, runner)
    lines = [f"[Writing the tests] Runner: {label} (run_tests runs it). Test file: {test_file}.", f"- Syntax: {how}."]
    imports = [line for line in (import_line(api, test_file) for api in apis) if line]
    if imports:
        lines.append("- Import the code under test exactly so: " + " ".join(f"`{line}`" for line in imports))
    lines.append(f"- Write the file in batches: the first {BATCH} tests at most (short ones: no docstrings, no "
                 f"comments, one behaviour each), run_tests at once, fix what fails, then add the next batch at the "
                 f"end of the file with edit_file. A long file written in one go costs minutes before its first run.")
    if pins_current:
        lines.append("- The tests must pass on the current code: when one fails, the code is right and the test is "
                     "wrong; take the value the run (or the observed table) shows and change the test, never the code. "
                     "Pin the boundaries (the value on each side of a limit) and every error message.")
    return "\n".join(lines)


__all__ = ["BATCH", "RUNNERS", "import_line", "kit_note", "runner_of", "test_file_of"]
