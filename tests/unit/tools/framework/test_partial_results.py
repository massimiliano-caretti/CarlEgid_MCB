"""
Partial failures never hidden (AR-21): ToolResult.partial and CheckFailed (engine/tools/framework/base.py), the
translation QA without LanguageTool, and a lint of engine/domains for a failed sub-check written as {"error": ...}
inside a result.

The lint counts, per file, the dict literals with an "error" key whose value is computed (an f-string, a call, an
expression) and the assignments x["error"] = <computed>: the ad-hoc way a sub-check failure ends up inside an ok
result. tests/support/partial_failure_baseline.json records today's counts and only shrinks: a file over its count, or
a new file, fails. Migrate a site with CheckFailed + ToolResult.partial (or make the whole result a failure), then
`python tests/unit/tools/framework/test_partial_results.py --shrink`.
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from engine.tools.framework.base import PARTIAL_PREFIX, CheckFailed, ToolResult
from engine.tools.framework.validation import OUTPUT_STRICT, check_structured

ROOT = Path(__file__).resolve().parents[4]
DOMAINS = ROOT / "engine" / "domains"
BASELINE = ROOT / "tests" / "support" / "partial_failure_baseline.json"
COMPUTED = (ast.JoinedStr, ast.Call, ast.BinOp, ast.BoolOp, ast.IfExp)


def _error_sites(tree: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            lines += [node.lineno for key, value in zip(node.keys, node.values)
                      if isinstance(key, ast.Constant) and key.value == "error" and isinstance(value, COMPUTED)]
        elif isinstance(node, ast.Assign) and isinstance(node.value, COMPUTED):
            lines += [node.lineno for target in node.targets if isinstance(target, ast.Subscript)
                      and isinstance(target.slice, ast.Constant) and target.slice.value == "error"]
    return sorted(lines)


def current_counts() -> dict[str, int]:
    counts = {}
    for path in sorted(DOMAINS.rglob("*.py")):
        found = _error_sites(ast.parse(path.read_text(encoding="utf-8")))
        if found:
            counts[str(path.relative_to(ROOT))] = len(found)
    return counts


def test_error_entries_inside_results_only_shrink():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    current = current_counts()
    grown = {name: (count, baseline.get(name, 0)) for name, count in current.items() if count > baseline.get(name, 0)}
    assert grown == {}, ("a failed sub-check written as {'error': ...} inside a result (count, allowed): use "
                         f"CheckFailed + ToolResult.partial: {grown}")
    shrunk = {name: (current.get(name, 0), count) for name, count in baseline.items() if current.get(name, 0) < count}
    assert shrunk == {}, f"fewer sites than recorded: python {Path(__file__).relative_to(ROOT)} --shrink ({shrunk})"


def test_lint_sees_literals_and_assignments_not_lookup_tables():
    source = ('a = {"error": str(exc)}\nb = {"error": f"failed: {x}"}\nc = {"error": 0, "warning": 1}\n'
              'd = {"error": RISK}\nrow["error"] = str(exc)\nrow["error"] = None\n')
    assert _error_sites(ast.parse(source)) == [1, 2, 5]


def test_partial_marks_the_first_line_and_the_structured_payload():
    result = ToolResult('{"issues": []}').partial({"grammar": "LanguageTool\nnot installed"})
    assert result.ok and result.output == 'PARTIAL: grammar failed (LanguageTool not installed)\n{"issues": []}'
    assert result.structured == {"partial": ["grammar"]}
    both = ToolResult("text", structured={"count": 2, "partial": ["a"]}).partial({"b": "x" * 500, "a": "again"})
    assert both.structured == {"count": 2, "partial": ["a", "b"]}
    first = both.output.split("\n", 1)[0]
    assert first.startswith(PARTIAL_PREFIX + "b failed (xxx") and first.endswith("…); a failed (again)")
    untouched = ToolResult("all good")
    assert untouched.partial({}) is untouched and untouched.output == "all good" and untouched.structured is None


def test_a_partial_payload_passes_the_strict_output_check_of_a_tool_without_schema():
    class Plain:
        name = "plain"
        output_schema = None
        operations = None

    result = ToolResult("text").partial({"grammar": "missing"})
    assert check_structured(Plain(), result, OUTPUT_STRICT) is result and result.ok


def test_check_failed_keeps_the_payload_entry():
    failure = CheckFailed("grammar", "LanguageTool failed: boom")
    assert (failure.check, failure.reason, failure.entry()) == ("grammar", "LanguageTool failed: boom",
                                                               {"error": "LanguageTool failed: boom"})


if __name__ == "__main__":
    if "--shrink" in sys.argv:
        recorded = json.loads(BASELINE.read_text(encoding="utf-8"))
        now = current_counts()
        kept = {name: min(count, now[name]) for name, count in recorded.items() if name in now}
        BASELINE.write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print(f"{BASELINE}: {sum(kept.values())} sites in {len(kept)} files")
