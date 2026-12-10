"""scripts/dev/maintainability_report.py (L5.3): coverage per area, joined runs, subprocess code apart, split plans."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("maintainability_report", ROOT / "scripts/dev/maintainability_report.py")
report = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(report)


def _run(files):
    return {"files": {f"/x/engine/{name}": {"summary": {"num_statements": n}, "executed_lines": lines}
                      for name, (n, lines) in files.items()}}


def test_areas_join_runs_and_keep_subprocess_code_apart():
    first = _run({"core/a.py": (10, [1, 2, 3]), "memory/b.py": (10, list(range(1, 10))),
                  "sandbox/helpers/h.py": (100, [])})
    second = _run({"core/a.py": (10, [3, 4, 5, 6, 7, 8, 9, 10])})
    rows = dict((name, (n, c)) for name, n, c in report.coverage_rows([first, second]))
    assert rows["core/a.py"] == (10, 10) and rows["memory/b.py"] == (10, 9)
    table = "\n".join(report.area_table(report.coverage_rows([first])))
    assert "| core | 30.0 % | 10 | 1 | MISS |" in table and "| memory | 90.0 % |" in table
    assert "**60.0 %**" in table and "not measurable here" in table          # helpers out of the total


def test_split_plan_follows_the_files_own_sections(tmp_path):
    banner = "# " + "-" * 40
    body = []
    for name in ("Parsing", "Writing", "Tools"):
        body += [banner, f"# {name}", banner] + [f"x_{name.lower()}_{i} = {i}" for i in range(300)]
    path = tmp_path / "big.py"
    path.write_text("\n".join(body) + "\n")
    plan = report.split_plan(path)
    assert len(plan) == 3 and plan[0].startswith("lines 1-303 ") and "Parsing" in plan[0] and "Tools" in plan[2]


def test_the_files_that_run_in_another_process_are_kept_whole_with_their_reason():
    """L5.3b: the six files that run in the sandbox's Python or inside a traced program get a reason, not a plan."""
    lines = report.oversized()
    whole = [line.split("`")[1] for line in lines if "kept whole:" in line]
    assert whole and all(name.startswith(tuple(report.KEPT_WHOLE)) for name in whole)
    planned = [line.split("`")[1] for line in lines if line.startswith("- ") and "kept whole:" not in line]
    assert not any(name.startswith(tuple(report.KEPT_WHOLE)) for name in planned)
