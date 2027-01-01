"""
PUB-NEG: every folder under eval/results has a row in docs/CLAIMS.md or docs/COMPARISONS.md
(scripts/ci/check_results_rows.py), the coding pilots are published with their caveats, and eval/reproduce.sh names
the command of every plan it is given.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import check_results_rows as rows  # noqa: E402

pytestmark = pytest.mark.core


def test_every_result_folder_has_a_row():
    assert rows.missing() == []


def test_a_folder_nobody_links_is_reported(tmp_path):
    results = tmp_path / "eval" / "results"
    (results / "shown" ).mkdir(parents=True)
    (results / "shown" / "run.json").write_text("{}", encoding="utf-8")
    (results / "hidden").mkdir()
    page = tmp_path / "docs" / "CLAIMS.md"
    page.parent.mkdir()
    page.write_text("- a line ([result](../eval/results/shown/run.json)) and a dead [link](../eval/results/gone/x.json)\n",
                    encoding="utf-8")
    assert rows.missing((page,), results) == ["hidden"]


def test_the_coding_pilots_are_published_with_their_caveats():
    comparisons = (ROOT / "docs" / "COMPARISONS.md").read_text(encoding="utf-8")
    claims = (ROOT / "docs" / "CLAIMS.md").read_text(encoding="utf-8")
    assert "## Null and negative results" in comparisons
    assert "1 of 4" in comparisons and "3 of 4" in comparisons and "contaminated" in comparisons
    assert "not measured" in comparisons                              # lean3's "calls 0"
    assert "ca0-trials4/trials-20261212_140503.json" in claims and "ca0-lean3/lean3-3.json" in claims


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell script")
def test_reproduce_sh_prints_a_plan_s_command_and_refuses_an_unknown_one():
    script = ROOT / "eval" / "reproduce.sh"
    shown = subprocess.run(["sh", str(script), "ca0-new3arm"], capture_output=True, text=True, timeout=30)
    assert shown.returncode == 0 and "coding_vs_openhands.py --plan ca0-new3arm --dry-run" in shown.stdout
    unknown = subprocess.run(["sh", str(script), "no-such-plan"], capture_output=True, text=True, timeout=30)
    assert unknown.returncode == 2 and "no-such-plan" in unknown.stderr
    listed = subprocess.run(["sh", str(script)], capture_output=True, text=True, timeout=30)
    assert listed.returncode == 0 and "ca0-trials4" in listed.stdout
