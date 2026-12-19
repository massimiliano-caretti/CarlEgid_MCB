"""
PC-1.4: docs/COMPARISONS.md, the method and raw results of PC-1.1 and PC-1.2, is linked from docs/CLAIMS.md, describes
PC-1.3 from its two 4-task records (never as a claim), and quotes the public records it links without changing a
number.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "COMPARISONS.md"
PC11 = ROOT / "eval" / "results" / "t55-finetune-200" / "2026-12-09-pc11.json"
PC12 = ROOT / "eval" / "results" / "l7-documents-v2" / "2026-12-09-pc12.json"
TRIALS4 = ROOT / "eval" / "results" / "ca0-trials4" / "trials-20261212_140503.json"
LEAN3 = ROOT / "eval" / "results" / "ca0-lean3" / "lean3-3.json"


def _text() -> str:
    return PAGE.read_text(encoding="utf-8")


def test_the_page_is_linked_from_claims_and_links_only_existing_records():
    assert "(COMPARISONS.md)" in (ROOT / "docs" / "CLAIMS.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\((\.\./eval/[^)\s]+)\)", _text())
    assert links and all((PAGE.parent / link).resolve().is_file() for link in links)
    assert "**PC-1.3 is recorded as a description only (n = 4), never as a win or a loss.**" in _text()


def test_the_coding_pilots_are_those_of_the_records():
    text = _text()
    trials = json.loads(TRIALS4.read_text(encoding="utf-8"))["data"]
    ours, theirs = trials["descriptive"]["carlegid"], trials["descriptive"]["openhands"]
    assert f"| resolved | {ours['resolved']} of 4 | {theirs['resolved']} of 4 |" in text
    assert f"| timed out at 240 s | {ours['timed_out']} |" in text
    assert f"| edits of a protected path | {ours['protected_violations']} | {theirs['protected_violations']} |" in text
    assert f"| seconds, median (total) | {ours['seconds_median']} ({ours['seconds_total']}) | " \
           f"{theirs['seconds_median']} ({theirs['seconds_total']}) |" in text
    assert f"McNemar p = {trials['comparisons']['resolved']['p_value']}" in text
    lean = json.loads(LEAN3.read_text(encoding="utf-8"))["data"]["descriptive"]
    assert all(arm["resolved"] == 4 for arm in lean.values())
    assert (f"full {lean['carlegid']['seconds_median']}, lean {lean['carlegid_lean']['seconds_median']}, OpenHands\n"
            f"{lean['openhands']['seconds_median']}") in text
    assert lean["carlegid"]["model_calls"]["calls"] == 0 and "means *not measured*" in text


def test_the_speed_and_memory_of_every_arm_are_those_of_the_record():
    data = json.loads(PC11.read_text(encoding="utf-8"))["data"]
    text = _text()
    for arm, (run,) in data["runs"].items():
        row = next(line for line in text.splitlines() if line.startswith(f"| `{arm}` | {run['tokens_per_s']:,}"))
        for value in (run["sm_clock_mhz"], run["torch_peak_mb"], run["smi_peak_mb"]):
            assert f" {value:,} |" in row, (arm, value)
    for arm, speed in data["speed"].items():
        low, high = speed["ci_ratio"]
        assert f"| `{arm}` | +{speed['difference']} |" in text and f"{low:.4f} to {high:.4f}" in text


def test_every_question_s_verdict_and_citations_are_those_of_the_record():
    data = json.loads(PC12.read_text(encoding="utf-8"))["data"]
    rows = {line.split(" | ")[0].strip("| "): line.split(" | ") for line in _text().splitlines()
            if re.match(r"\| q\d\d \|", line)}
    assert sorted(rows) == sorted(data["per_question"])
    for question, arms in data["per_question"].items():
        cells = rows[question]
        for verdict, cited, arm in ((3, 4, "carlegid"), (5, 6, "openwebui")):
            assert cells[verdict] == ("yes" if arms[arm]["correct"] else "no"), (question, arm)
            names = re.findall(r"`([^`]+)`", cells[cited])
            assert names == [name.rsplit("/", 1)[-1] for name in arms[arm]["cited"]], (question, arm)
    correct = data["comparisons"]["correct"]
    assert f"{correct['carlegid'] * 100:.2f}%" in _text() and f"{correct['openwebui'] * 100:.2f}%" in _text()
