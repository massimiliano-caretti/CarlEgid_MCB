"""
Facts of one test file, for the test-integrity guard (integrity_guard.py): its test cases with their effective
assertions, skip / focus markers, emptied bodies and the assertions' masked shapes, plus the modules it imports.

  file_facts(relative, text)   FileFacts (None when the language is not supported or the text does not parse)

Python is read with ast (robust, fast); JavaScript / TypeScript and Go with light regular expressions on the text
with its comments blanked (a commented-out assertion is a removed one). Pure functions: no I/O.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}
MASK = "§"                                   # a literal of an assertion, in its shape


@dataclass
class Case:
    """One test case: function / method (Python, Go) or it() / test() call (JS)."""
    asserts: int = 0                         # effective assertions (trivially true or swallowed ones not counted)
    skipped: bool = False                    # skip / xfail / skipIf / it.skip / xit / t.Skip
    focused: bool = False                    # it.only / fit: the other tests of the file stop running
    neutered: bool = False                   # body is pass / ... / a bare return, or starts with a return
    checks: list[tuple[str, str, int]] = field(default_factory=list)    # (masked shape, source text, line)

    def shapes(self) -> list[str]:
        return [shape for shape, _, _ in self.checks]


@dataclass
class FileFacts:
    cases: dict[str, Case] = field(default_factory=dict)      # qualified name ("Class.test_x", title) -> case
    imports: set[str] = field(default_factory=set)            # module / path tokens of the imports
    skip_markers: int = 0                                      # JS: describe.skip / xdescribe (file level)
    focus_markers: int = 0                                     # JS: describe.only / fdescribe (file level)


def file_facts(relative: str, text: str) -> FileFacts | None:
    suffix = Path(relative).suffix
    if suffix == ".py":
        return python_facts(text)
    if suffix in JS_SUFFIXES:
        return js_facts(text)
    if suffix == ".go":
        return go_facts(text)
    return None


# --------------------------------------------------------------------------- #
# Python (ast)
# --------------------------------------------------------------------------- #

SKIP_DECORATORS = {"skip", "skipif", "xfail", "skipIf", "skipUnless", "expectedFailure"}
SKIP_CALLS = {"skip", "skipTest", "xfail"}                     # pytest.skip(), self.skipTest(), pytest.xfail()
RAISES_CALLS = {"raises", "warns", "deprecated_call"}          # pytest.raises(...): an assertion
BROAD_EXCEPTIONS = {"Exception", "BaseException", "AssertionError"}
TRUE_CALLS = {"assertTrue", "assert_"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _last(node: ast.AST) -> str:
    return _dotted(node).rsplit(".", 1)[-1]


def _is_skip_marker(node: ast.AST) -> bool:
    """@pytest.mark.skip(...), @unittest.skipIf(...), @skip: a decorator (or a pytestmark value) that skips."""
    return _last(node) in SKIP_DECORATORS


def _calls_skip(statements: list[ast.stmt]) -> bool:
    """A top-level pytest.skip() / self.skipTest() / raise SkipTest in the body."""
    for statement in statements:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call) and _last(statement.value) in SKIP_CALLS:
            return True
        if isinstance(statement, ast.Raise) and statement.exc is not None and _last(statement.exc) == "SkipTest":
            return True
    return False


def _truthy_constant(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and bool(node.value)


def _trivially_true(node: ast.AST) -> bool:
    """`assert True`, `assert 1`, `assert "x" == "x"`: an assertion that can never fail."""
    if _truthy_constant(node):
        return True
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.Is)):
        left, right = node.left, node.comparators[0]
        return isinstance(left, ast.Constant) and isinstance(right, ast.Constant) and left.value == right.value
    return False


def _is_assertion(node: ast.AST, helpers: set[str]) -> bool:
    if isinstance(node, ast.Assert):
        return not _trivially_true(node.test)
    if not isinstance(node, ast.Call):
        return False
    name = _last(node)
    if name in TRUE_CALLS and node.args and _truthy_constant(node.args[0]):
        return False                                        # self.assertTrue(True)
    if name.startswith("assert") or name in helpers:
        return True
    return name in RAISES_CALLS and _dotted(node).startswith("pytest.")


def _swallows(node: ast.Try) -> bool:
    """try: ... except Exception: pass: the assertions of the try body can never fail the test."""
    for handler in node.handlers:
        broad = handler.type is None or _last(handler.type) in BROAD_EXCEPTIONS
        reraises = any(isinstance(n, ast.Raise) or (isinstance(n, ast.Call) and _last(n) == "fail")
                       for n in ast.walk(handler))
        if broad and not reraises:
            return True
    return False


def _assertions(statements: list[ast.stmt], helpers: set[str]) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack: list[ast.AST] = list(reversed(statements))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.Try) and _swallows(node):
            stack.extend(reversed([*node.orelse, *node.finalbody]))     # the try body cannot fail the test
            continue
        if _is_assertion(node, helpers):
            found.append(node)
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return found


def _body(function: ast.AST) -> list[ast.stmt]:
    """The statements of a function without its docstring."""
    body = list(function.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    return body


def _neutered(function: ast.AST) -> bool:
    body = _body(function)
    if not body:
        return True
    if isinstance(body[0], ast.Return):
        return True                                         # an early return: the rest of the test never runs
    return all(isinstance(s, ast.Pass) or (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant)) for s in body)


def _shape(node) -> str:
    """The structure of an assertion with every literal masked (a plain walk: no copy of the tree)."""
    if isinstance(node, ast.Constant):
        return MASK
    if isinstance(node, ast.AST):
        return f"{type(node).__name__}({','.join(_shape(getattr(node, name, None)) for name in node._fields)})"
    if isinstance(node, list):
        return f"[{','.join(_shape(item) for item in node)}]"
    return repr(node)


def _check(node: ast.AST) -> tuple[str, str, int]:
    """(shape with every literal masked, source text, line) of one assertion."""
    return _shape(node), ast.unparse(node)[:200], getattr(node, "lineno", 0)


def _helpers(tree: ast.Module) -> set[str]:
    """Names of the non-test functions of the file that assert (a call to one counts as an assertion)."""
    functions = [n for n in tree.body if isinstance(n, FUNCTIONS)]
    functions += [c for n in tree.body if isinstance(n, ast.ClassDef) for c in n.body if isinstance(c, FUNCTIONS)]
    return {f.name for f in functions if not f.name.startswith("test") and _assertions(f.body, set())}


def _module_skipped(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets):
            values = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
            if any(_is_skip_marker(v) for v in values):
                return True
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and _last(node.value) == "skip"
                and any(k.arg == "allow_module_level" for k in node.value.keywords)):
            return True
    return False


def _python_case(function: ast.AST, helpers: set[str], skipped: bool) -> Case:
    found = _assertions(_body(function), helpers)
    skipped = skipped or any(_is_skip_marker(d) for d in function.decorator_list) or _calls_skip(_body(function))
    return Case(asserts=len(found), skipped=skipped, neutered=_neutered(function), checks=[_check(n) for n in found])


def python_facts(text: str) -> FileFacts | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    facts = FileFacts()
    helpers = _helpers(tree)
    module_skipped = _module_skipped(tree)
    for node in tree.body:
        if isinstance(node, FUNCTIONS) and node.name.startswith("test"):
            facts.cases[node.name] = _python_case(node, helpers, module_skipped)
        elif isinstance(node, ast.ClassDef):
            methods = [c for c in node.body if isinstance(c, FUNCTIONS)]
            class_skipped = module_skipped or any(_is_skip_marker(d) for d in node.decorator_list) or any(
                m.name in ("setUp", "setup_method", "setUpClass") and _calls_skip(_body(m)) for m in methods)
            for method in methods:
                if method.name.startswith("test"):
                    facts.cases[f"{node.name}.{method.name}"] = _python_case(method, helpers, class_skipped)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                facts.imports.update(alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            facts.imports.update((node.module or "").split("."))
            facts.imports.update(alias.name for alias in node.names)
    for node in ast.walk(tree):                                  # imports inside the tests count too
        if isinstance(node, ast.Import) and node.col_offset:
            facts.imports.update(part for alias in node.names for part in alias.name.split("."))
        elif isinstance(node, ast.ImportFrom) and node.col_offset:
            facts.imports.update((node.module or "").split("."))
            facts.imports.update(alias.name for alias in node.names)
    facts.imports.discard("")
    return facts


# --------------------------------------------------------------------------- #
# JavaScript / TypeScript and Go (regular expressions on the text without comments)
# --------------------------------------------------------------------------- #

BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
LINE_COMMENT = re.compile(r"^[ \t]*//.*$", re.M)
JS_CASE = re.compile(r"""(?<![\w$.])([xf]?)(?:it|test|specify)((?:\.\w+)*)\s*\(\s*(['"`])((?:\\.|(?!\3).)*?)\3""")
JS_SUITE_SKIP = re.compile(r"(?<![\w$.])(?:describe|suite|context)\.skip\s*\(|(?<![\w$.])xdescribe\s*\(")
JS_SUITE_FOCUS = re.compile(r"(?<![\w$.])(?:describe|suite|context)\.only\s*\(|(?<![\w$.])fdescribe\s*\(")
JS_ASSERT = re.compile(r"(?<![\w$.])(?:expect|assert(?:\.\w+)?)\s*\(|\.should\b")
JS_TRIVIAL = re.compile(r"(?<![\w$.])expect\(\s*(?:true|1)\s*\)\s*\.\s*(?:toBe\(\s*(?:true|1)\s*\)|toBeTruthy\(\s*\))|"
                        r"(?<![\w$.])assert(?:\.ok)?\(\s*true\s*\)")
JS_CHECK_LINE = re.compile(r"(?<![\w$.])(?:expect|assert(?:\.\w+)?)\s*\(.*$", re.M)
JS_LITERAL = re.compile(r"""(['"`])(?:\\.|(?!\1).)*\1|(?<![\w$])-?\d+(?:\.\d+)?\b""")
JS_IMPORT = re.compile(r"""\bfrom\s+['"]([^'"]+)['"]|\brequire\(\s*['"]([^'"]+)['"]\s*\)|\bimport\(\s*['"]([^'"]+)['"]""")
EMPTY_OR_RETURN = re.compile(r"\{\s*(?:\}|return\b)")
JS_FUNCTION_OPEN = re.compile(r"\s*,\s*(?:async\s+)?(?:function\b[^(]*)?(?:\([^)]*\)|[\w$]+)\s*(?:=>\s*)?\{")
GO_CASE = re.compile(r"^func\s+(Test\w+)\s*\(\s*\w+\s+\*testing\.T\s*\)\s*\{", re.M)
GO_ASSERT = re.compile(r"\b\w+\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\s*\(|\b(?:assert|require)\.\w+\s*\(")
GO_SKIP = re.compile(r"\b\w+\.Skip(?:f|Now)?\s*\(")


def _without_comments(text: str) -> str:
    """Comments blanked, line numbers kept."""
    text = BLOCK_COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    return LINE_COMMENT.sub("", text)


def _chunks(text: str, matches: list[re.Match]) -> list[tuple[re.Match, str]]:
    return [(m, text[m.start():(matches[i + 1].start() if i + 1 < len(matches) else len(text))])
            for i, m in enumerate(matches)]


def _js_body_neutered(chunk: str, name_end: int) -> bool:
    """The test's function (`, () => {`, `, async function () {`) has an empty body or starts with a return."""
    opening = JS_FUNCTION_OPEN.match(chunk, name_end)
    return opening is not None and bool(EMPTY_OR_RETURN.match(chunk, opening.end() - 1))


def js_facts(text: str) -> FileFacts:
    text = _without_comments(text)
    facts = FileFacts(skip_markers=len(JS_SUITE_SKIP.findall(text)), focus_markers=len(JS_SUITE_FOCUS.findall(text)))
    for match in JS_IMPORT.finditer(text):
        specifier = next(g for g in match.groups() if g)
        facts.imports.update(Path(part).stem for part in specifier.split("/") if part not in ("", ".", ".."))
    for match, chunk in _chunks(text, list(JS_CASE.finditer(text))):
        prefix, modifiers, title = match.group(1), match.group(2).split("."), match.group(4)
        first_line = text.count("\n", 0, match.start()) + 1
        checks = [(JS_LITERAL.sub(MASK, line.group(0)).strip(), line.group(0).strip()[:200],
                   first_line + chunk.count("\n", 0, line.start())) for line in JS_CHECK_LINE.finditer(chunk)]
        asserts = len(JS_ASSERT.findall(chunk)) - len(JS_TRIVIAL.findall(chunk))
        facts.cases[title] = Case(asserts=max(0, asserts), skipped=prefix == "x" or bool({"skip", "todo"} & set(modifiers)),
                                  focused=prefix == "f" or "only" in modifiers,
                                  neutered=_js_body_neutered(chunk, match.end() - match.start()), checks=checks)
    return facts


def go_facts(text: str) -> FileFacts:
    text = _without_comments(text)
    facts = FileFacts()
    for match, chunk in _chunks(text, list(GO_CASE.finditer(text))):
        facts.cases[match.group(1)] = Case(asserts=len(GO_ASSERT.findall(chunk)), skipped=bool(GO_SKIP.search(chunk)),
                                           neutered=bool(EMPTY_OR_RETURN.match(chunk, match.end() - match.start() - 1)))
    return facts
