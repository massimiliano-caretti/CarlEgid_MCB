"""
F161: the evaluation documented in eval/REPRODUCE.md can be started from a clean checkout: every script it names
exists, every plan it names is committed and every committed plan has its row (L8.3).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "eval" / "REPRODUCE.md").read_text(encoding="utf-8")


def test_every_documented_script_exists():
    scripts = set(re.findall(r"python (?:-m pytest )?((?:scripts|bench|tests)/[\w/.-]+\.py)", PAGE))
    assert len(scripts) >= 6
    assert [path for path in sorted(scripts) if not (ROOT / path).is_file()] == []


def _table_plans() -> list[str]:
    return re.findall(r"^\| ([a-z][\w-]*) \|", PAGE, flags=re.MULTILINE)


def test_every_plan_of_the_table_is_committed():
    plans = _table_plans()
    assert "l3-coding" in plans
    assert [plan for plan in plans if not (ROOT / "eval" / "plans" / f"{plan}.yaml").is_file()] == []


def test_every_committed_plan_has_its_row():
    """L8.3: a plan without a row cannot be rerun by a third party (blueprints-ab, lrn-* included)."""
    committed = sorted(path.stem for path in (ROOT / "eval" / "plans").glob("*.yaml"))
    assert len(committed) >= 12
    assert sorted(set(committed) - set(_table_plans())) == []
