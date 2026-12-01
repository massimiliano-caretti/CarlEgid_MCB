"""
The live interface checks on a staging copy (tests/interface/live): opt-in, never part of the default run.

    CARLEGID_TESTS_STAGING=1 python -m pytest -q tests/interface/live            # the fake model (a few minutes)
    CARLEGID_TESTS_STAGING_MODEL=1 python -m pytest -q tests/interface/live      # + qwen3.5:4b (GPU lock, ~10 min)

Each run writes its pass / fail table (results.md, results.json) and the screenshots to $CARLEGID_STAGING_SHOTS
(default: a temporary folder named in the run's output).
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

import pytest

RESULTS: list[dict] = []


def shots_folder() -> Path:
    folder = Path(os.environ.get("CARLEGID_STAGING_SHOTS") or Path(tempfile.gettempdir()) / "carlegid_staging_shots")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def opted_in() -> bool:
    """A staging run was asked for: a default run (every check skipped) writes no table."""
    return "1" in (os.environ.get("CARLEGID_TESTS_STAGING"), os.environ.get("CARLEGID_TESTS_STAGING_MODEL"))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if not opted_in() or "tests/interface/live" not in str(item.fspath).replace(os.sep, "/"):
        return
    if report.when == "call" or (report.when == "setup" and not report.passed):
        what = item.function.__doc__.strip().splitlines()[0] if item.function.__doc__ else item.name
        result = "skipped" if report.skipped else ("passed" if report.passed else "failed")
        detail = ""
        if report.skipped and isinstance(report.longrepr, tuple):
            detail = str(report.longrepr[2])
        elif report.failed:
            crash = getattr(report.longrepr, "reprcrash", None)
            detail = (crash.message if crash else str(report.longrepr).strip().splitlines()[-1]).splitlines()[0][:300]
            page = getattr(item, "funcargs", {}).get("page")
            if page is not None:                                   # what the page showed when the check failed
                try:
                    page.screenshot(path=str(shots_folder() / f"failed_{item.name}.png"))
                except Exception:                                  # noqa: BLE001 - the page may be gone
                    pass
        RESULTS.append({"module": item.module.__name__.rsplit(".", 1)[-1], "test": item.name, "what": what,
                        "result": result, "seconds": round(report.duration, 1), "detail": detail})


def pytest_sessionfinish(session, exitstatus):
    if not RESULTS:
        return
    folder = shots_folder()
    stamp = time.strftime("%Y-%m-%d %H:%M")
    (folder / "results.json").write_text(json.dumps({"when": stamp, "results": RESULTS}, indent=1) + "\n",
                                         encoding="utf-8")
    lines = [f"# Staging interface checks ({stamp})", "", "| Check | Result | s | Detail |", "|---|---|---|---|"]
    lines += [f"| {r['what']} | {r['result']} | {r['seconds']} | {r['detail'].replace('|', '/')} |" for r in RESULTS]
    (folder / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
