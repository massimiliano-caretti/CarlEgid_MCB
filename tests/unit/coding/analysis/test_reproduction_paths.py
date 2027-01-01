"""
Harness notes never hand the model an absolute path inside CarlEgid's own folders (coding review 2026-10-12,
project-root discipline): the reproduction-test suggestion is project-relative (the project's tests folder) or, when
the user wants no new test files in the project, the bare file name with a scratch clause that names the folder by
its place; the acceptance-tests-first note names the project's tests folder and forbids outputs/ and the chat's
working folder.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from engine.coding.analysis import reproduction as R
from engine.coding.verification import acceptance as loop_hooks
from engine.coding.verification.acceptance import acceptance_note

ABSOLUTE = re.compile(r"(^|[\s(])/\S")


def test_suggested_paths_are_project_relative_and_never_absolute(tmp_path):
    (tmp_path / "tests").mkdir()
    assert R.suggest_path(tmp_path, "pytest", "slugkit/slug.py") == "tests/test_repro_slug.py"
    assert R.suggest_path(tmp_path, "jest", "src/money.js") == "src/money.repro.test.js"
    assert R.suggest_path(None, "", "") == "test_repro_bug.py"
    for root in (tmp_path, None):
        suggested = R.suggest_path(root, "pytest", "slugkit/slug.py", scratch=True)
        assert suggested == "test_repro_slug.py" and not Path(suggested).is_absolute()
    assert "{" not in R.SCRATCH_CLAUSE and not ABSOLUTE.search(R.SCRATCH_CLAUSE)
    assert "scratch folder of this chat" in R.SCRATCH_CLAUSE and "outside the project" in R.SCRATCH_CLAUSE
    note = R.FIRST_NOTE.format(framework=" (pytest)", path="test_repro_slug.py", where="", scratch=R.SCRATCH_CLAUSE)
    assert not ABSOLUTE.search(note)


def test_acceptance_note_names_the_projects_tests_folder(tmp_path):
    (tmp_path / "test").mkdir()
    note = acceptance_note(tmp_path)
    assert "test/" in note and "NOT in outputs/" in note and "NOT in the chat working folder" in note
    assert not ABSOLUTE.search(note)
    (tmp_path / "tests").mkdir()
    assert loop_hooks.tests_folder(tmp_path) == "tests/"
    assert not ABSOLUTE.search(acceptance_note(None))
