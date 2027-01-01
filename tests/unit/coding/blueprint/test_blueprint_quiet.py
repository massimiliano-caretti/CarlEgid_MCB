"""A blueprint stays out of the person's way (measured 2026-11-07 on bench v2/07: 136 review lines instead of 58 and
52 steps instead of 17): .carlegid/ out of git's sight, proofs out of the project's test runs, a rename sized direct."""

from __future__ import annotations

import subprocess

from engine.coding.blueprint import proofs, sizing, store, trace
from engine.coding.blueprint.model import Blueprint, Need, Scenario


def _git(root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)


def test_git_never_sees_the_carlegid_folder(tmp_path):
    _git(tmp_path)
    store.save(tmp_path, Blueprint(slug="pay", title="Pay"))
    store.save(tmp_path, Blueprint(slug="pay", title="Pay"))
    exclude = (tmp_path / ".git" / "info" / "exclude").read_text()
    assert exclude.count(".carlegid/") == 1
    status = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=tmp_path, capture_output=True, text=True)
    assert ".carlegid" not in status.stdout


def test_proofs_live_in_a_hidden_folder_and_are_still_traced(tmp_path):
    _git(tmp_path)
    need = Need(id="N-01", text="Pay rounds to cents", scenarios=[Scenario(given="1.005", when="pay", then="1.01")])
    blueprint = Blueprint(slug="pay", title="Pay", needs=[need])
    made = proofs.skeletons(tmp_path, blueprint)
    assert made.path.startswith(".carlegid/proofs/") and (tmp_path / made.path).is_file()
    found = trace.index(tmp_path, use_cache=False)
    assert found.proofs.get("pay/N-01")                                   # the hidden proof is still the need's proof


def test_a_rename_or_a_move_is_direct():
    features = {"words": 60, "files": 2, "steps": 2}
    for text in ("Rename Customer to Client everywhere", "rinomina il modulo customer in client", "move utils into core"):
        assert sizing.size_of(features, "normal", "", text).size == sizing.DIRECT
    assert sizing.size_of(features, "normal", "", "Add a discount rule to invoices").size == sizing.LIGHT
