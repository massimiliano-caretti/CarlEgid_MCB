"""
agent.flaky_rerun_skip_deterministic (engine/coding/verification/session_runs.py): a test failing on an import,
syntax or collection error is not re-run alone to check if it is flaky (bench 2026-12-12: the same ImportError
re-run in two tasks); an ordinary assertion failure still is.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.coding.verification.session_runs import deterministic_failure
from tests.unit.coding.verification.test_verification_core import CALC, make_project, new_session, write

IMPORT_FAILING_ONCE = """from pathlib import Path


def test_imports():
    marker = Path(__file__).with_name("import.marker")
    if not marker.exists():
        marker.write_text("x")
        raise ImportError("cannot import name 'Client' from 'crm'")
"""


@pytest.mark.parametrize("text", [
    "ImportError: cannot import name 'Client' from 'crm'", "E   ModuleNotFoundError: No module named 'crm.customer'",
    "SyntaxError: invalid syntax", "ERROR collecting tests/test_a.py", "Cannot find module './client'",
    "The requested module './a.js' does not provide an export named 'Client'"])
def test_deterministic_texts(text):
    assert deterministic_failure(text)


@pytest.mark.parametrize("text", ["", "assert 3 == 4", "AssertionError: expected 5", "TimeoutError: slow"])
def test_ordinary_failures_stay_rerunnable(text):
    assert not deterministic_failure(text)


def _finalize(tmp_path, skip: bool):
    root = make_project(tmp_path / "proj", {"tests/test_imports.py": IMPORT_FAILING_ONCE})
    session = new_session(root, tmp_path)
    session.skip_deterministic_reruns = skip
    session.snapshot(root / "calc.py")
    session.baseline_state = "skipped"
    write(root, {"calc.py": CALC + "\n# edit\n"})
    session.note_edit(root / "calc.py")
    report = asyncio.run(session.finalize())
    session.cleanup()
    return report


def test_an_import_error_is_not_rerun(tmp_path):
    report = _finalize(tmp_path, skip=True)
    assert not any(r.source == "flaky_rerun" for r in report.records)


def test_setting_off_reruns_as_before(tmp_path):
    report = _finalize(tmp_path, skip=False)
    assert any(r.source == "flaky_rerun" for r in report.records)
