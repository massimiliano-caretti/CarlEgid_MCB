"""
docs/DEVELOPMENT_RULES.md "Decisions asserted by tests" (AR-30): every test the table names exists, so the table never
points to a renamed or deleted test; and the D89 durability rule is stated as decided (NORMAL, never OFF).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RULES = ROOT / "docs" / "DEVELOPMENT_RULES.md"
ROW = re.compile(r"^\| (D\d+) \| [^|]+ \| `([^`:]+)::(\w+)` \|$")


def _rows() -> list[tuple[str, str, str]]:
    text = RULES.read_text(encoding="utf-8").split("## Decisions asserted by tests", 1)[1].split("\n## ", 1)[0]
    return [match.groups() for line in text.splitlines() if (match := ROW.match(line))]


def test_every_listed_test_exists():
    rows = _rows()
    assert len(rows) >= 5 and "D89" in {decision for decision, _, _ in rows}
    for decision, path, name in rows:
        source = ROOT / path
        assert source.is_file(), f"{decision}: {path} does not exist"
        names = {node.name for node in ast.walk(ast.parse(source.read_text(encoding="utf-8")))
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assert name in names, f"{decision}: {path} has no test {name}"


def test_the_durability_rule_states_d89():
    text = RULES.read_text(encoding="utf-8")
    assert "WAL + `synchronous=NORMAL`" in text and "never `synchronous=OFF`" in text
    assert "no `synchronous=NORMAL" not in text
