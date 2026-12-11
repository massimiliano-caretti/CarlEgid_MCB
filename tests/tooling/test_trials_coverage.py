"""
Every default-off setting of docs/OFF_FEATURES.md is covered by a trial of the one runner (owner 2026-12-11: nothing
left after it): it is in eval/trials/coverage_cpu.yaml (the CPU lane) or eval/trials/coverage_gpu.yaml (the GPU lane),
unless its status needs no trial. While the GPU lane's file is not written yet, the CPU lane's part is still checked
and the rest is skipped with its reason.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.support.script_folders import add_script_folders

add_script_folders("trials")
import plan_cpu_extra  # noqa: E402
import trial_plan  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OFF_FEATURES = ROOT / "docs" / "OFF_FEATURES.md"
CPU_FILE = ROOT / "eval" / "trials" / "coverage_cpu.yaml"
GPU_FILE = ROOT / "eval" / "trials" / "coverage_gpu.yaml"
NO_TRIAL = ("opt-in by design", "off by the owner's decision", "measured, adopted", "measured, not adopted")


def off_rows(text: str) -> dict[str, str]:
    """{setting: status} of the generated tables (the cells never hold a "|": off_features._cell)."""
    found = {}
    for line in text.splitlines():
        if line.startswith("| `"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            found[cells[0].strip("`")] = cells[3]
    return found


def coverage(path: Path) -> dict[str, str]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    switches = data.get("switches", data) if isinstance(data, dict) else {}
    return {str(key): str(value) for key, value in (switches or {}).items() if isinstance(key, str)}


def known_trials() -> set[str]:
    plans = (*trial_plan.PLAN, *trial_plan.OPTIONAL, *plan_cpu_extra.cpu_trials(), *plan_cpu_extra.gpu_trials())
    return {trial.id for trial in plans}


def uncovered(rows: dict[str, str], covered: set[str]) -> list[str]:
    return sorted(name for name, status in rows.items() if name not in covered and status not in NO_TRIAL)


def test_off_rows_and_uncovered_on_a_small_table():
    text = ("| Setting | Default | What it does | Status | Evidence / item | On when |\n|---|---|---|---|---|---|\n"
            "| `a.b` | `false` | x | opt-in by design | y |  |\n"
            "| `a.c` | `false` (`true` in settings.yaml) | x | waiting for its A/B | y | z |\n"
            "| `a.d` | `off` | x | not evaluated yet |  |  |\n")
    rows = off_rows(text)
    assert rows == {"a.b": "opt-in by design", "a.c": "waiting for its A/B", "a.d": "not evaluated yet"}
    assert uncovered(rows, {"a.c"}) == ["a.d"]


def test_the_cpu_lane_covers_its_switches_with_real_trials():
    rows, cpu, trials = off_rows(OFF_FEATURES.read_text(encoding="utf-8")), coverage(CPU_FILE), known_trials()
    assert len(cpu) >= 48
    assert [name for name in cpu if name not in rows] == []                       # every one is a real off setting
    assert [f"{name}: {value}" for name, value in cpu.items() if value not in trials and value not in NO_TRIAL] == []
    pending = [name for name, value in cpu.items() if value in NO_TRIAL and rows[name] not in NO_TRIAL]
    assert pending == [], "a switch said to need no trial whose status still waits for one"


def test_the_services_have_a_stand_in_or_a_reason():
    data = yaml.safe_load(CPU_FILE.read_text(encoding="utf-8"))
    services, trials = data["services"], known_trials()
    assert {"matrix", "ldap", "oidc", "ssh_remote_folder"} <= set(services)
    assert all(value in trials or value == "opt-in by design" for value in services.values()), services
    assert {"telegram", "discord", "signal", "blink", "onedrive", "google_drive", "sharepoint", "confluence"} <= {
        name for name, value in services.items() if value == "opt-in by design"}


def test_every_off_setting_is_covered_by_a_trial_or_needs_none():
    rows, cpu = off_rows(OFF_FEATURES.read_text(encoding="utf-8")), coverage(CPU_FILE)
    gpu = coverage(GPU_FILE) if GPU_FILE.is_file() else None
    if gpu is not None:
        trials = known_trials()
        assert [f"{name}: {value}" for name, value in gpu.items()
                if value not in trials and value not in NO_TRIAL] == []
    missing = uncovered(rows, set(cpu) | set(gpu or {}))
    if gpu is None:
        pytest.skip(f"eval/trials/coverage_gpu.yaml is not written yet (the GPU lane's): {len(missing)} settings "
                    "outside the CPU lane are not checked")
    assert missing == [], f"{len(missing)} off settings with no trial: {', '.join(missing[:20])}"
