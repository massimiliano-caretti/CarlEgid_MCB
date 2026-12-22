"""An edit of the same size within the same second must never run the old code (session.note_edit drops the edited
module's cached bytecode, engine/coding/verification/session.py)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from engine.coding.verification.session import VerificationSession


def _run(root: Path) -> str:
    return subprocess.run([sys.executable, "-c", "import mod; print(mod.VALUE)"], cwd=root, capture_output=True,
                          text=True, check=True).stdout.strip()


def test_a_same_size_edit_in_the_same_second_runs_the_new_code(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    module = root / "mod.py"
    module.write_text('VALUE = "ffffff"\n', encoding="utf-8")
    stamp = module.stat().st_mtime
    assert _run(root) == "ffffff"                                  # the import wrote __pycache__/mod.*.pyc
    assert list((root / "__pycache__").glob("mod.*.pyc"))
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    module.write_text('VALUE = "202020"\n', encoding="utf-8")      # same size ...
    os.utime(module, (stamp, stamp))                               # ... and the same mtime: the .pyc would match
    session.note_edit(module)
    assert not list((root / "__pycache__").glob("mod.*.pyc"))
    assert _run(root) == "202020"


def test_only_the_edited_modules_bytecode_goes(tmp_path):
    root = tmp_path / "project"
    (root / "__pycache__").mkdir(parents=True)
    for name in ("mod.cpython-312.pyc", "mod2.cpython-312.pyc", "other.cpython-312.pyc"):
        (root / "__pycache__" / name).write_bytes(b"x")
    (root / "mod.py").write_text("A = 1\n", encoding="utf-8")
    (root / "notes.txt").write_text("x", encoding="utf-8")
    session = VerificationSession(root, python=sys.executable, store_dir=tmp_path / "store",
                                  work_dir=tmp_path / "work", level="standard")
    session.note_edit(root / "notes.txt")
    session.note_edit(root / "mod.py")
    assert sorted(path.name for path in (root / "__pycache__").iterdir()) == ["mod2.cpython-312.pyc",
                                                                               "other.cpython-312.pyc"]
