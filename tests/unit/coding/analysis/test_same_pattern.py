"""engine/coding/analysis/ripple/same_pattern.py: real case 65e7dc87, and what must stay silent."""

from __future__ import annotations

import time
from pathlib import Path

from engine.coding.analysis.ripple.model import FileChange
from engine.coding.analysis.ripple.same_pattern import MAX_REMOVED_LINES, removed_expressions, sweep

BEFORE = '''def line_net(item):
    return Decimal(str(round(float(item.unit_price) * item.quantity, 2)))


def line_vat(item):
    return Decimal(str(round(float(line_net(item)) * float(item.vat_rate), 2)))
'''
FIXED_ONE = BEFORE.replace("Decimal(str(round(float(line_net(item)) * float(item.vat_rate), 2)))",
                           '(line_net(item) * item.vat_rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)')


def test_run_65e7dc87_fixed_line_vat_and_kept_line_net(tmp_path):
    (tmp_path / "totals.py").write_text(FIXED_ONE, encoding="utf-8")
    note = sweep(tmp_path, [FileChange("totals.py", BEFORE, FIXED_ONE)])
    assert "round(float(" in note and "totals.py:2: return Decimal(str(round(float(item.unit_price)" in note
    assert note.count("\n- ") == 1 and note.count("totals.py:") == 1


def test_another_file_of_the_project_is_found(tmp_path):
    (tmp_path / "other.py").write_text("# round(float(x))\ny = round(float(x), 2)\n", encoding="utf-8")
    (tmp_path / "test_other.py").write_text("y = round(float(x), 2)\n", encoding="utf-8")
    note = sweep(tmp_path, [FileChange("a.py", "z = round(float(x), 2)\n", "z = quantize(x)\n")])
    assert "other.py:2:" in note and "test_other.py" not in note


def test_silent_when_all_fixed_moved_or_common(tmp_path):
    both = BEFORE.replace("round(float(", "exact(")
    assert sweep(tmp_path, [FileChange("totals.py", BEFORE, both)]) == ""
    moved = [FileChange("a.py", "z = round(float(x))\n", "z = 1\n"), FileChange("b.py", None, "z = round(float(x))\n")]
    assert sweep(tmp_path, moved) == ""                  # the count did not fall
    assert removed_expressions([FileChange("a.py", "print(str(x))\nz = len(str(x))\n", "z = 1\n")]) == []
    big = "".join(f"x{i} = round(float({i}))\n" for i in range(MAX_REMOVED_LINES + 1))
    assert sweep(tmp_path, [FileChange("a.py", big + "y = round(float(1))\n", "y = round(float(1))\n")]) == ""


def test_bounded_on_a_large_project():
    root = Path(__file__).resolve().parents[4]
    started = time.monotonic()
    sweep(root, [FileChange("nothing.py", "x = round(float(y))\n", "x = 1\n")])
    assert time.monotonic() - started < 1.0              # 0.08 s of walk; generous for a loaded machine
