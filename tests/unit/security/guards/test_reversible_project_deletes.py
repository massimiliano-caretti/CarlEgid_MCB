"""
Reversible project deletes (safety.reversible_project_deletes, owner's decision 2026-12-13): a single file of the
open project that git tracks, with no uncommitted changes and held by the turn's git snapshot, is deleted or moved
without the dialog and listed on the undo card. Every other delete keeps the explicit confirmation, and a refusal
points to refactor(action='move') when the intent looks like a move.
"""

from __future__ import annotations

import asyncio
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.workspace.checkpoints import CheckpointStore
from engine.coding.workspace.command_snapshot import take_snapshot
from engine.core.settings import SafetySettings
from engine.security.guards import destructive_guard as dg
from engine.security.guards import reversible_deletes

CHAT = "chat-1"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(repo.parent), "PATH": "/usr/bin:/bin"})


def make_repo(root: Path) -> Path:
    (root / "crm").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    (root / "crm" / "customer.py").write_text("class Customer:\n    pass\n")
    (root / "crm" / "orders.py").write_text("ORDERS = []\n")
    (root / "README.md").write_text("hello\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    return root.resolve()


class Project(SimpleNamespace):
    def snapshot(self) -> None:
        """The git snapshot CarlEgid takes before the first command of the turn."""
        snapshot = take_snapshot(self.repo, CHAT, str(self.turn), token=self.store.turn_token(CHAT))
        assert snapshot is not None
        self.store.record_snapshot(CHAT, snapshot)

    def created(self, relative: str, content: str) -> Path:
        """A file an editing tool wrote in this turn (recorded as new in the restore point)."""
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        self.store.save_original(CHAT, path, None)
        path.write_text(content)
        return path

    def assess(self, command: str):
        return dg.assess_shell(command, self.env)


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "systemp"))
    (tmp_path / "systemp").mkdir()
    repo = make_repo(tmp_path / "project")
    (repo / "notes.txt").write_text("my untracked notes\n")
    store = CheckpointStore(tmp_path / "checkpoints")
    turn = store.begin(CHAT, "turn")
    safety = SafetySettings()
    services = SimpleNamespace(checkpoints=store, settings=SimpleNamespace(safety=safety))
    workspace = (tmp_path / "data" / "workspace" / CHAT)
    workspace.mkdir(parents=True)
    env = dg.GuardEnv(cwd=repo, workspace=workspace.resolve(), project_root=repo, conversation_id=CHAT,
                      services=services, deletion_guard=True)
    project = Project(repo=repo, store=store, turn=turn, services=services, safety=safety, env=env, tmp=tmp_path,
                      workspace=workspace.resolve())
    project.snapshot()
    return project


# --------------------------------------------------------------------------- allowed

@pytest.mark.parametrize("command", ["rm crm/customer.py", "git rm -q crm/customer.py", "rm -f crm/customer.py",
                                     "mv crm/customer.py systemp_dest/"])
def test_a_tracked_clean_file_held_by_the_snapshot_is_deleted_without_the_dialog(project, command):
    if "systemp_dest" in command:                                # a move into the temp folder is a delete
        (project.tmp / "systemp" / "old").mkdir()
        command = command.replace("systemp_dest/", str(project.tmp / "systemp" / "old") + "/")
    assessment = project.assess(command)
    assert not assessment.requires_confirmation, assessment.describe()
    assert assessment.reversible == [str(project.repo / "crm" / "customer.py")]


def test_a_python_delete_of_a_reversible_file_runs_too(project):
    assessment = dg.assess_python("import os\nos.remove('crm/customer.py')\n", project.env)
    assert not assessment.requires_confirmation
    assert assessment.reversible == [str(project.repo / "crm" / "customer.py")]


def test_write_elsewhere_then_rm_is_a_move_listed_on_the_undo_card(project):
    from engine.agents.review.delivery import file_rows, undo_section

    original = (project.repo / "crm" / "customer.py").read_text()
    project.created("crm/models/customer.py", original)
    assessment = project.assess("rm crm/customer.py")
    assert not assessment.requires_confirmation
    recorded = reversible_deletes.record(project.env, [Path(p) for p in assessment.reversible])
    assert recorded == [{"path": str(project.repo / "crm" / "customer.py"),
                         "moved_to": str(project.repo / "crm" / "models" / "customer.py")}]
    (project.repo / "crm" / "customer.py").unlink()            # the command runs
    rows = file_rows(project.store.turn_changes(CHAT), project.repo, [])
    by_path = {row["path"]: row for row in rows}
    assert by_path["crm/customer.py"]["deleted"] and by_path["crm/models/customer.py"]["new"]
    undo = undo_section(project.services, CHAT, project.repo, rows, None)
    assert "git restore -- crm/customer.py" in undo["commands"]
    assert any(command.startswith("rm ") and "crm/models/customer.py" in command for command in undo["commands"])
    # The restore point gives the original bytes back
    assert project.store.turn_original(CHAT, project.repo / "crm" / "customer.py") == (True, original.encode())


def test_guard_tool_call_approves_the_reversible_delete_for_the_net_and_records_it(project):
    from engine.agents.review.delivery import file_rows

    context = SimpleNamespace(services=project.services, conversation_id=CHAT, code_root=project.repo,
                              workspace=project.workspace, project_root=project.repo, restricted=False, emit=None)
    tool = SimpleNamespace(name="run_shell", group="code", permission_summary=lambda arguments: "")
    arguments = {"command": "git rm -q crm/orders.py"}
    refusal = asyncio.run(dg.guard_tool_call(tool, arguments, context, command=arguments["command"]))
    assert refusal is None
    approved = dg.take_confirmed(context, "run_shell", arguments)
    assert approved is not None and approved.covers(project.repo / "crm" / "orders.py")
    assert not approved.covers(project.repo / "crm" / "customer.py") and not approved.everything
    git(project.repo, "rm", "-q", "crm/orders.py")
    rows = file_rows(project.store.turn_changes(CHAT), project.repo, [])
    assert [(row["path"], row["deleted"]) for row in rows] == [("crm/orders.py", True)]


def test_git_mv_and_mv_inside_the_project_stay_allowed(project):
    assert not project.assess("git mv crm/customer.py crm/client.py").requires_confirmation
    assert not project.assess("mv crm/customer.py crm/client.py").requires_confirmation


def test_read_only_inline_node_and_python_are_judged_by_their_content(project):
    assert not project.assess("node -e 'import(\"./src/cart.js\").then(m => console.log(Object.keys(m)))'") \
        .requires_confirmation
    assert not project.assess("python -c 'import json; print(json.load(open(\"package.json\")))'").requires_confirmation
    assert project.assess("node -e 'const m = \"./x.js\"; import(m)'").requires_confirmation
    assert project.assess("node -e 'import(\"fs\").then(fs => fs.unlinkSync(\"crm/notes.txt\"))'").requires_confirmation


# --------------------------------------------------------------------------- refusals that remain

def test_an_untracked_file_still_asks(project):
    assessment = project.assess("rm notes.txt")
    assert assessment.requires_confirmation and not assessment.reversible
    hint, permitted = assessment.hint()
    assert reversible_deletes.WHY_UNTRACKED in hint and not permitted


def test_a_file_with_uncommitted_changes_still_asks(project):
    (project.repo / "crm" / "customer.py").write_text("class Customer:\n    name = ''\n")
    assessment = project.assess("rm crm/customer.py")
    assert assessment.requires_confirmation and not assessment.reversible
    assert reversible_deletes.WHY_DIRTY in assessment.hint()[0]


def test_a_tracked_clean_file_outside_the_project_still_asks(project):
    other = make_repo(project.tmp / "other")
    assessment = project.assess(f"rm {other / 'crm' / 'customer.py'}")
    assert assessment.requires_confirmation and not assessment.reversible


def test_without_the_turn_snapshot_it_still_asks(project):
    project.store.begin(CHAT, "next turn")                     # a new turn: the old snapshot is not this turn's
    assessment = project.assess("rm crm/customer.py")
    assert assessment.requires_confirmation and not assessment.reversible
    assert reversible_deletes.WHY_NO_SNAPSHOT in assessment.hint()[0]


def test_a_file_committed_after_the_snapshot_still_asks(project):
    (project.repo / "crm" / "customer.py").write_text("class Customer:\n    name = ''\n")
    git(project.repo, "commit", "-q", "-am", "changed after the snapshot")
    assessment = project.assess("rm crm/customer.py")
    assert assessment.requires_confirmation
    assert reversible_deletes.WHY_NOT_IN_SNAPSHOT in assessment.hint()[0]


def test_rm_rf_of_a_folder_still_asks(project):
    assessment = project.assess("rm -rf crm")
    assert assessment.requires_confirmation and not assessment.reversible


def test_a_mixed_delete_asks_and_its_confirmation_approves_both(project):
    assessment = project.assess("rm crm/customer.py notes.txt")
    assert assessment.requires_confirmation
    approved = dg.approved_of(assessment)
    assert approved.covers(project.repo / "notes.txt") and approved.covers(project.repo / "crm" / "customer.py")


def test_the_setting_off_gives_the_dialog_back(project):
    project.safety.reversible_project_deletes = False
    assert project.assess("rm crm/customer.py").requires_confirmation


# --------------------------------------------------------------------------- refusal texts

def refusal_for(project, command: str) -> str:
    context = SimpleNamespace(services=project.services, conversation_id=CHAT, code_root=project.repo,
                              workspace=project.workspace, project_root=project.repo, restricted=False, emit=None)
    tool = SimpleNamespace(name="run_shell", group="code", permission_summary=lambda arguments: "")
    result = asyncio.run(dg.guard_tool_call(tool, {"command": command}, context, command=command))
    assert result is not None and not result.ok
    return result.output


def test_a_refused_delete_that_looks_like_a_move_points_to_refactor(project):
    (project.repo / "crm" / "customer.py").write_text("class Customer:\n    name = ''\n")   # dirty: refused
    project.created("crm/models/customer.py", "class Customer:\n    name = ''\n")
    text = refusal_for(project, "rm crm/customer.py")
    assert "refactor(action='move', path='crm/customer.py', new_path='crm/models/customer.py')" in text
    assert "Do not retry it in another form" not in text
    assert reversible_deletes.WHY_DIRTY in text


def test_a_move_onto_an_existing_file_points_to_refactor(project):
    # onto a tracked, clean file the move runs (git gives it back); onto the untracked notes it is refused
    assert not project.assess("mv crm/customer.py crm/orders.py").requires_confirmation
    text = refusal_for(project, "mv crm/customer.py notes.txt")
    assert "refactor(action='move', path='crm/customer.py'" in text
    assert "Do not retry it in another form" not in text


def test_a_refused_delete_without_a_permitted_form_keeps_the_warning_and_says_why(project):
    text = refusal_for(project, "rm notes.txt")
    assert "Do not retry it in another form" in text
    assert reversible_deletes.WHY_UNTRACKED in text and "refactor" not in text
