"""
Red/green proof: does a new or changed test really test the change?

The tests added or changed in the turn are run in an isolated copy of the project that has the turn's
TEST changes but the ORIGINAL source files (from the restore point of the turn). There they must fail for the
bug (an assertion, or the bug's own error raised in the code under test); in the real project they must pass. A
test that passes on the old code too would not have caught the bug: "ineffective test". A red for another reason
(wrong_red: syntax, import or collection error, missing fixture, a name the old code lacks raised in the test) is
no proof either way: "unproven", never "effective" (F110).

The same copy also tells whether an unchanged test that fails now was already failing before the turn
(pre-existing) when the baseline did not cover it.

A NEGATIVE CASE passes on the old code by nature: a test that only asserts what must not happen (`not in`,
`pytest.raises`, `assertRaises`, `== []`, `is None`, `assertFalse`...) or one built on a negative example of the
request (expected output: nothing, empty, an error). negative_case() recognises it, so session.py reports it as
ineffective without blocking (bench v2/05 lost two fix rounds to a legitimate `..._no_tags` test).
"""

from __future__ import annotations

import ast
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.verification.failure_classes import FRAME_PATTERN, _last_frame
from engine.coding.verification.impact import is_test_file
from engine.coding.workspace.worktrees import WorktreeError, WorktreeManager

CODE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".go", ".rs", ".java", ".kt",
                 ".rb", ".php", ".c", ".h", ".cpp", ".hpp", ".cs", ".swift"}
JS_TEST_CALL = re.compile(r"""\b(?:it|test)(?:\.only|\.concurrent)?\(\s*(['"`])(.+?)\1""")
GO_TEST_FUNC = re.compile(r"^func (Test\w+)\(", re.MULTILINE)


@dataclass
class TurnChanges:
    """Files changed in the turn, split into tests and source, with their original content (None = new file)."""
    tests: dict[str, str | None] = field(default_factory=dict)        # relative path -> original
    sources: dict[str, str | None] = field(default_factory=dict)
    others: dict[str, str | None] = field(default_factory=dict)

    @classmethod
    def from_originals(cls, root: Path, originals: dict[Path, str | None]) -> "TurnChanges":
        changes = cls()
        for path, original in originals.items():
            try:
                relative = Path(path).resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                continue                                    # outside the project
            if is_test_file(relative):
                changes.tests[relative] = original
            elif Path(relative).suffix in CODE_SUFFIXES:
                changes.sources[relative] = original
            else:
                changes.others[relative] = original
        return changes


# --------------------------------------------------------------------------- #
# New / changed test functions
# --------------------------------------------------------------------------- #

def _python_tests(source: str) -> dict[tuple[str, ...], str]:
    """(class, function) or (function,) -> ast dump, for the test functions of the file."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    found: dict[tuple[str, ...], str] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            found[(node.name,)] = ast.dump(node)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test"):
                    found[(node.name, child.name)] = ast.dump(child)
    return found


def _chunks(source: str, pattern: re.Pattern, group: int) -> dict[str, str]:
    matches = list(pattern.finditer(source))
    # stripped: a test followed by a newly appended one gains only blank lines, it is not a changed test
    return {m.group(group): source[m.start():(matches[i + 1].start() if i + 1 < len(matches) else len(source))].strip()
            for i, m in enumerate(matches)}


def changed_test_targets(framework: str, relative: str, original: str | None, current: str,
                         go_package: str = "") -> list[str] | None:
    """
    Ids (in the framework's format) of the tests added or changed in the file; [] = none (refactor);
    None = the language/framework is not supported for the proof.
    """
    suffix = Path(relative).suffix
    if suffix == ".py" and framework in ("pytest", "unittest"):
        before, after = _python_tests(original or ""), _python_tests(current)
        keys = [key for key, dump in after.items() if before.get(key) != dump]
        if framework == "pytest":
            return ["::".join([relative, *key]) for key in keys]
        module = relative[:-3].replace("/", ".")
        return [".".join([module, *key]) for key in keys]
    if framework in ("jest", "vitest", "node") and suffix in {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}:
        before, after = _chunks(original or "", JS_TEST_CALL, 2), _chunks(current, JS_TEST_CALL, 2)
        names = [name for name, chunk in after.items() if before.get(name) != chunk]
        return [f"{relative}::{name}" for name in names]
    if framework == "go" and suffix == ".go":
        before, after = _chunks(original or "", GO_TEST_FUNC, 1), _chunks(current, GO_TEST_FUNC, 1)
        return [f"{go_package}::{name}" for name, chunk in after.items() if before.get(name) != chunk]
    return None


# --------------------------------------------------------------------------- #
# Negative cases
# --------------------------------------------------------------------------- #

NEGATIVE_CALLS = {"raises", "assertRaises", "assertRaisesRegex", "assertNotIn", "assertFalse", "assertIsNone",
                  "assertNotEqual", "assertNotIsInstance", "assertNotRegex", "assertNotAlmostEqual", "assertWarns",
                  "assertLogs", "assertNoLogs"}
EMPTY_LITERALS = ("[]", "{}", "''", '""', "()", "0", "None", "False", "set()")
# JS / TS: the chunk of one test (changed_test_targets) asserts only negations / absence / throws
JS_NEGATIVE = re.compile(r"\.not\.|\.toThrow\w*\(|\.toBeNull\(|\.toBeUndefined\(|\.toBeFalsy\(|\.toHaveLength\(\s*0\s*\)|"
                         r"\.toEqual\(\s*(\[\]|\{\}|''|\"\"|null|undefined)\s*\)|\.toBe\(\s*(null|undefined|false|0|''|\"\")\s*\)|"
                         r"\.rejects\.|assert\.throws\(|assert\.rejects\(|assert\.(ok|strictEqual)\(\s*![^,)]")
JS_ASSERTION = re.compile(r"\bexpect\(|\bassert\.\w+\(|\bassert\(")


def _negative_assertion(node: ast.AST) -> bool | None:
    """True / False for an assertion node (negative / positive), None for a statement that asserts nothing."""
    if isinstance(node, ast.Assert):
        test = node.test
        if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
            return True
        if isinstance(test, ast.Compare) and len(test.ops) == 1:
            op, right = test.ops[0], test.comparators[0]
            if isinstance(op, ast.NotIn):
                return True
            if isinstance(op, (ast.Is, ast.Eq)) and ast.unparse(right) in EMPTY_LITERALS:
                return True                              # x is None / x == [] / len(x) == 0
            return False
        return False
    if isinstance(node, ast.With):
        calls = [item.context_expr for item in node.items if isinstance(item.context_expr, ast.Call)]
        if any(_call_name(call) in NEGATIVE_CALLS for call in calls):
            return True
        return None
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        name = _call_name(node.value)
        if name in NEGATIVE_CALLS:
            return True
        if name in ("assertEqual", "assertIs") and len(node.value.args) == 2 and any(
                ast.unparse(arg) in EMPTY_LITERALS for arg in node.value.args):
            return True
        if name and name.startswith("assert"):
            return False
    return None


def _call_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""


def _python_test_node(text: str, key: tuple[str, ...]) -> ast.AST | None:
    """The function node of the test (class, name) or (name,) in a test file, None when absent or unparsable."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in tree.body:
        if len(key) == 2 and isinstance(node, ast.ClassDef) and node.name == key[0]:
            return next((c for c in node.body if isinstance(c, functions) and c.name == key[1]), None)
        if len(key) == 1 and isinstance(node, functions) and node.name == key[0]:
            return node
    return None


def _python_negative(node: ast.AST) -> bool:
    """The test function asserts only negative things (and at least one thing)."""
    verdicts = [v for v in (_negative_assertion(child) for child in ast.walk(node)) if v is not None]
    return bool(verdicts) and all(verdicts)


def _split_target(framework: str, root: Path, target: str) -> tuple[str, tuple[str, ...]]:
    """(relative file, (class, function) or (function,)) of a target id in the framework's format."""
    if framework == "unittest" and "::" not in target:          # tests.test_x.TestCase.test_a / tests.test_x.test_a
        parts = target.split(".")
        for cut in (2, 1):
            module = "/".join(parts[:-cut]) + ".py"
            if len(parts) > cut and (root / module).is_file():
                return module, tuple(parts[-cut:])
        return "", ()
    relative, _, name = target.partition("::")
    return relative, tuple(part for part in name.split("::") if part)


def negative_case(framework: str, root: Path, target: str, examples: list[str] | None = None) -> bool:
    """
    True when the test of `target` (an id of changed_test_targets) is a negative case: its assertions only say what
    must NOT happen, or its source quotes the input of a negative example of the request (`examples`).
    """
    relative, key = _split_target(framework, root, target)
    try:
        text = (root / relative).read_text(encoding="utf-8", errors="replace") if relative and key else ""
    except OSError:
        return False
    node = _python_test_node(text, key) if relative.endswith(".py") else None
    if relative.endswith(".py"):
        own = (ast.get_source_segment(text, node) or "") if node is not None else ""
    else:
        own = _chunks(text, JS_TEST_CALL, 2).get(key[-1]) or _chunks(text, GO_TEST_FUNC, 1).get(key[-1]) or ""
    if not own:
        return False
    for example in examples or []:
        quoted = str(example or "").strip()
        if len(quoted) >= 3 and quoted in own:
            return True
    if node is not None:
        return _python_negative(node)
    assertions = JS_ASSERTION.findall(own)
    return bool(assertions) and len(JS_NEGATIVE.findall(own)) >= len(assertions)


def target_matches(target: str, test_id: str, framework: str) -> bool:
    """True when the run id belongs to the target (parametrized cases, describe prefixes, nested names)."""
    if test_id == target:
        return True
    if framework == "pytest":
        return test_id.startswith(target + "[")
    if framework in ("jest", "vitest"):
        file, _, name = target.partition("::")
        return test_id.startswith(file + "::") and (test_id.endswith(" " + name) or test_id.endswith("::" + name))
    if framework == "node":
        name = target.split("::", 1)[-1]
        return test_id.split("::", 1)[-1].split(" > ")[-1] == name
    return False


# --------------------------------------------------------------------------- #
# Red for the expected bug (F110)
# --------------------------------------------------------------------------- #

# A red that tells nothing about the behaviour: the test cannot load or reach the old code at all
SYNTAX_RED = re.compile(r"\b(SyntaxError|IndentationError|TabError)\b")
IMPORT_RED = re.compile(r"\b(ModuleNotFoundError|ImportError)\b|Cannot find module|ERR_MODULE_NOT_FOUND")
FIXTURE_RED = re.compile(r"fixture '[^']+' not found")
# A name the old code does not have, raised IN THE TEST (raised in the code under test it is the bug's own error)
MISSING_NAME_RED = re.compile(r"NameError: name '\w+' is not defined|AttributeError: module '[\w.]+' has no attribute|"
                              r"ReferenceError: \w+ is not defined|\b\w+\.\w+ is not a function")


def wrong_red(text: str) -> str:
    """
    Why a failing test on the ORIGINAL code is not a reproduction of the bug ("" = it is one): a syntax, import or
    collection error, a missing fixture, or a name the old code lacks raised in the test itself.
    """
    text = text or ""
    if SYNTAX_RED.search(text):
        return "syntax error"
    if IMPORT_RED.search(text):
        return "import error"
    if FIXTURE_RED.search(text):
        return "missing fixture"
    frame = _innermost_frame(text)
    if MISSING_NAME_RED.search(text) and frame and is_test_file(frame):
        return "missing name"
    return ""


def raised_in_test(text: str) -> bool:
    """The innermost frame of the failure is a test file: the test itself raised, not the code it calls."""
    frame = _innermost_frame(text or "")
    return bool(frame) and is_test_file(frame)


def _innermost_frame(text: str) -> str:
    """Path of the frame that raised: the first of a JavaScript stack, the last of a Python traceback."""
    js = [m.group(3) or m.group(5) for m in FRAME_PATTERN.finditer(text) if m.group(3) or m.group(5)]
    return js[0] if js else _last_frame(text)


# --------------------------------------------------------------------------- #
# Isolated copy with the original sources
# --------------------------------------------------------------------------- #

def build_original_copy(root: Path, destination: Path, sources: dict[str, str | None]) -> Path:
    """
    Copy of the project (dependencies and caches skipped, environments linked) where the changed SOURCE files
    are put back to their original content (new source files removed). Test files stay as they are now.
    Raises WorktreeError when the project is too big to copy.
    """
    if destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    destination.mkdir(parents=True)
    WorktreeManager._copy_tree(root, destination)
    WorktreeManager._link_environments(root, destination)
    for relative, original in sources.items():
        target = destination / relative
        if original is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(original, encoding="utf-8")
    return destination


def python_probe_module(relative: str) -> str | None:
    """Dotted module of a source file (for the editable-install check), None when not importable by name."""
    path = Path(relative)
    if path.suffix != ".py":
        return None
    parts = list(path.with_suffix("").parts)
    if parts and parts[0] == "src":
        parts = parts[1:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or not all(p.isidentifier() for p in parts):
        return None
    return ".".join(parts)


__all__ = ["TurnChanges", "changed_test_targets", "target_matches", "negative_case", "build_original_copy",
           "python_probe_module", "wrong_red", "WorktreeError"]
