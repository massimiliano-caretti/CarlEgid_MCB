"""
CA-3, the proof of a coding turn bound to its tree (engine/coding/verification/proof.py): the identity of a git work
tree changes with an edit of a tracked file, a new untracked file and a commit, and not with a file git ignores; a
folder without git uses the content hash; the proof gathers the commands after the last edit, red -> green,
regressions, pre-existing failures and what stayed unchecked from the card and the session; check() says current,
then stale after an edit (with the checks to run again), and unknown without an identity. The delivery report
carries the checked proof. PC-8 A4: a proof bound to files (bind, files_state), read in the folder or at a commit.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from engine.coding.verification import proof
from engine.coding.verification.evidence import EvidenceLog, RunRecord


def _repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text("def add(a, b):\n    return a + b\n")
    (root / ".gitignore").write_text("build/\n")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "start"], check=True)
    return root


def test_the_git_identity_follows_every_change_git_sees(tmp_path):
    root = _repo(tmp_path / "p")
    first = proof.tree_id(root)
    assert first.startswith("git:") and proof.tree_id(root) == first
    (root / "build").mkdir()
    (root / "build" / "out.txt").write_text("ignored")
    assert proof.tree_id(root) == first                                   # ignored files do not count
    (root / "app.py").write_text("def add(a, b):\n    return a - b\n")
    edited = proof.tree_id(root)
    (root / "new.py").write_text("x = 1\n")
    untracked = proof.tree_id(root)
    (root / "new.py").write_text("x = 2\n")
    assert len({first, edited, untracked, proof.tree_id(root)}) == 4


def test_without_git_the_contents_say_it(tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    (root / "a.py").write_text("print(1)\n")
    first = proof.tree_id(root)
    assert first.startswith("files:")
    (root / "a.py").write_text("print(2)\n")
    assert proof.tree_id(root) != first
    assert proof.tree_id(tmp_path / "missing") == "" and proof.tree_id(None) == ""


def _session() -> SimpleNamespace:
    log = EvidenceLog()
    log.record(RunRecord("test", "baseline", "pytest -q", "pytest", passed=["t1"], failed=["t_old"], exit_code=1,
                         edit_generation=0))
    log.record(RunRecord("test", "final", "pytest -q tests/test_app.py", "pytest", passed=["t1", "t_new"],
                         exit_code=0, edit_generation=2))
    log.record(RunRecord("test", "redgreen", "pytest -q t_new", "pytest", failed=["t_new"], exit_code=1,
                         edit_generation=2, in_copy=True))
    report = SimpleNamespace(proofs=[{"effective": ["t_new"], "ineffective": [], "unproven": [], "checked": ["t_new"]},
                                     {"effective": [], "ineffective": [], "unproven": ["t_odd"], "checked": []}])
    return SimpleNamespace(evidence=log, generation=2, last_report=report)


CARD = {"status": "partial", "level": "standard",
        "tests": {"ran": True, "after_last_change": True, "passed": 2, "failed": 0, "full_suite": "not_run",
                  "regressions": [], "pre_existing": ["t_old"]},
        "red_green": [{"test": "t_new", "status": "proven"}], "uncovered": ["app.py:5-7"],
        "skipped": [{"text": "full suite: over the time budget"}],
        "requirements": [{"text": "keep the API", "status": "met"}, {"text": "add a CLI flag", "status": "unmet"}]}


def test_the_proof_gathers_the_evidence_and_knows_when_it_is_stale(tmp_path):
    root = _repo(tmp_path / "p")
    block = proof.build(CARD, _session(), root)
    assert block["tree"] == proof.tree_id(root) and block["state"] == proof.CURRENT
    assert [row["command"] for row in block["commands"]] == ["pytest -q", "pytest -q tests/test_app.py"]  # no copy runs
    assert [row["after_last_edit"] for row in block["commands"]] == [False, True]
    assert block["commands"][1]["passed"] == 2 and block["commands"][0]["failed"] == 1
    assert block["red_green"] == {"proven": ["t_new"], "ineffective": [], "unproven": ["t_odd"]}
    assert block["pre_existing"] == ["t_old"] and block["regressions"] == []
    assert block["unchecked"] == ["full suite: over the time budget", "lines no test ran: app.py:5-7",
                                  "requirement not met: add a CLI flag"]
    assert proof.check(block, root)["state"] == proof.CURRENT
    (root / "app.py").write_text("changed after the checks\n")
    assert proof.check(block, root)["state"] == proof.STALE
    assert proof.check({**block, "tree": ""}, root)["state"] == proof.UNKNOWN


def test_the_delivery_report_carries_the_checked_proof(tmp_path, monkeypatch):
    import asyncio

    from engine.agents.review import delivery

    root = _repo(tmp_path / "p")
    block = proof.build(CARD, _session(), root)
    (root / "app.py").write_text("edited by the user meanwhile\n")
    report = {"files": [{"path": "app.py"}]}
    monkeypatch.setattr(delivery, "turn_repos", lambda services, context: [])
    monkeypatch.setattr(delivery, "build_report", lambda *args, **kwargs: dict(report))
    attached = []

    async def attach(services, conversation_id, card, emit):
        attached.append(card)

    monkeypatch.setattr("engine.agents.review.coordinator.attach_card", attach)
    parts = {}
    recorder = SimpleNamespace(set_part=lambda name, value: parts.__setitem__(name, value))
    loop = SimpleNamespace(turn_review=SimpleNamespace(card={"proof": block}))
    context = SimpleNamespace(project_root=str(root), conversation_id="c1")
    result = asyncio.run(delivery.attach_delivery_report(None, loop, context, "fix it", None, recorder))
    assert result["proof"]["state"] == proof.STALE and parts["proof"]["state"] == proof.STALE
    assert attached and attached[0]["proof"]["tree"] == block["tree"]
    assert parts["proof_root"] == str(root)                    # where the Run API checks it again


# --------------------------------------------------------------------------- #
# Launch report point 3: the proof checked again when it is READ
# --------------------------------------------------------------------------- #

def _view(block: dict, root: Path | None) -> dict:
    state = {"proof": block, "report": {"proof": block, "files": []}}
    if root is not None:
        state["proof_root"] = str(root)
    return {"run": {"id": "r1"}, "state": state, "proof": block, "report": state["report"], "cards": []}


def test_the_served_view_says_current_while_the_files_are_the_proven_ones(tmp_path):
    root = _repo(tmp_path / "p")
    block = proof.build(CARD, _session(), root)
    served = proof.served_view(_view(block, root))
    assert served["proof"]["state"] == proof.CURRENT and served["proof"]["rechecked"] is True
    assert served["proof"]["delivered_state"] == proof.CURRENT
    assert served["report"]["proof"]["state"] == proof.CURRENT and served["state"]["proof"]["state"] == proof.CURRENT
    assert "proof_root" not in served["state"]                 # the folder is never served


def test_an_edit_after_the_delivery_never_keeps_the_green(tmp_path):
    root = _repo(tmp_path / "p")
    block = proof.check(proof.build(CARD, _session(), root), root)          # current at delivery
    (root / "app.py").write_text("def add(a, b):\n    return b + a\n")      # a rejected hunk, a hand edit...
    served = proof.served_view(_view(block, root))
    assert served["proof"]["state"] == proof.STALE and served["proof"]["delivered_state"] == proof.CURRENT
    assert served["report"]["proof"]["state"] == proof.STALE


def test_a_run_recorded_without_its_folder_is_unknown_now(tmp_path):
    root = _repo(tmp_path / "p")
    block = proof.build(CARD, _session(), root)
    served = proof.served_view(_view(block, None))
    assert served["proof"]["state"] == proof.UNKNOWN and served["proof"]["delivered_state"] == proof.CURRENT
    gone = proof.served_view(_view(block, tmp_path / "removed"))
    assert gone["proof"]["state"] == proof.UNKNOWN


def test_a_view_without_a_proof_is_served_as_it_is():
    view = {"run": {"id": "r1"}, "state": {"proof_root": "/x"}, "proof": None, "report": None}
    served = proof.served_view(view)
    assert served["proof"] is None and served["report"] is None and "proof_root" not in served["state"]


def test_a_stale_proof_names_the_checks_to_run_again(tmp_path):
    root = _repo(tmp_path / "p")
    block = proof.build(CARD, _session(), root)
    assert proof.recheck(block, root)["rerun"] == []                        # current: nothing to run again
    (root / "app.py").write_text("def add(a, b):\n    return b + a\n")      # a hunk accepted only in part
    assert proof.recheck(block, root)["rerun"] == ["pytest -q", "pytest -q tests/test_app.py", "red -> green: t_new"]
    assert proof.rerun_of(None) == []


def test_a_proof_bound_to_files_reads_them_in_the_folder_or_at_a_commit(tmp_path):
    root = _repo(tmp_path / "p")
    binding = proof.bind({"app.py": "def add(a, b):\n    return a + b\n", "gone.py": None})
    assert proof.files_state(binding, proof.folder_reader(root)) == {"state": proof.CURRENT, "changed": []}
    assert proof.files_state(binding, proof.commit_reader(root, "HEAD"))["state"] == proof.CURRENT
    (root / "app.py").write_text("edited by hand\n")
    (root / "gone.py").write_text("back again\n")
    assert proof.files_state(binding, proof.folder_reader(root)) == {"state": proof.STALE,
                                                                     "changed": ["app.py", "gone.py"]}
    assert proof.files_state(binding, proof.commit_reader(root, "HEAD"))["state"] == proof.CURRENT   # not committed
    assert proof.files_state({}, proof.folder_reader(root))["state"] == proof.UNKNOWN
