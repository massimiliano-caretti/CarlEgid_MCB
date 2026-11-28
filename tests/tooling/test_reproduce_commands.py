"""
F161: the evaluation documented in eval/REPRODUCE.md can be started from a clean checkout: every script it names
exists and every plan it names is committed.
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


def test_every_plan_of_the_table_is_committed():
    plans = re.findall(r"^\| (l\d[\w-]*) \|", PAGE, flags=re.MULTILINE)
    assert "l3-coding" in plans
    assert [plan for plan in plans if not (ROOT / "eval" / "plans" / f"{plan}.yaml").is_file()] == []
