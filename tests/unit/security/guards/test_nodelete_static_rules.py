"""
Deletion guard, static layer (safety.deletion_guard): every shell / git / Python pattern that deletes, empties or
moves away a USER file asks the explicit destructive confirmation; CarlEgid's own files (the chat's scratch, scripts
and logs, what CarlEgid created in this turn) do not. The guard off gives the earlier rules back.
"""

from __future__ import annotations

import dataclasses
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.guards import destructive_guard as dg
from engine.security.guards import user_files


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "HOME": str(repo.parent), "PATH": "/usr/bin:/bin"})


@pytest.fixture()
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "systemp"))
    (tmp_path / "systemp").mkdir()
    (tmp_path / "systemp" / "users_tmp_file.txt").write_text("someone's temp file")
    repo = tmp_path / "project"
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    (repo / ".gitignore").write_text("build/\n")
    (repo / "src" / "app.py").write_text("print('v1')\n")
    (repo / "README.md").write_text("hello\n")
    (repo / "data.csv").write_text("a,b\n1,2\n")
    (repo / "empty_dir").mkdir()
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "first")
    git(repo, "branch", "feature")
    (repo / "notes.txt").write_text("my untracked notes\n")
    workspace = tmp_path / "data" / "workspace" / "chat"
    for folder in ("outputs", "scratch", "scripts", "logs"):
        (workspace / folder).mkdir(parents=True)
    (workspace / "outputs" / "report.pdf").write_bytes(b"%PDF delivered earlier")
    (workspace / "scratch" / "probe.py").write_text("print(1)")
    (workspace / "scripts" / "run.py").write_text("print(1)")
    env = dg.GuardEnv(cwd=repo.resolve(), workspace=workspace.resolve(), project_root=repo.resolve())
    return SimpleNamespace(repo=repo.resolve(), workspace=workspace.resolve(), env=env, tmp=tmp_path)


def asks(command: str, env) -> bool:
    return dg.assess_shell(command, env).requires_confirmation


def asks_python(code: str, env) -> bool:
    return dg.assess_python(code, env).requires_confirmation


SHELL_DELETES = [
    "rm data.csv", "rm -f notes.txt", "rm -rf src", "rm -r src/", "unlink README.md", "rmdir empty_dir",
    "shred -u notes.txt", "find . -name '*.csv' -delete", "find src -name '*.py' -exec rm {} \\;",
    "ls *.csv | xargs rm", "echo notes.txt | xargs -I{} rm {}", "mkdir -p /x/y; rsync -a --delete /nonexistent/ src/",
    "truncate -s 0 notes.txt", ": > notes.txt", "> data.csv", "cp /dev/null notes.txt",
    "mv notes.txt $CARLEGID_SCRATCH/", "mv data.csv /dev/null", "gio remove notes.txt",
    "bash -c 'rm data.csv'", "sudo rm -f README.md", "cd src && rm app.py", "tar --remove-files -cf x.tar notes.txt",
    "python3 -c \"import os; os.remove('data.csv')\"",
]


@pytest.mark.parametrize("command", SHELL_DELETES)
def test_shell_deletes_of_user_files_ask(command, project):
    env = dataclasses.replace(project.env, variables={"CARLEGID_SCRATCH": str(project.workspace / "scratch")})
    assert asks(command, env), command


@pytest.mark.parametrize("command", [
    "git clean -fd", "git reset --hard", "git checkout -- src/app.py", "git restore README.md",
    "git rm data.csv", "git rm -r src", "git stash drop", "git branch -D feature", "git worktree remove --force src",
])
def test_git_deletes_ask(command, project):
    (project.repo / "src" / "app.py").write_text("print('uncommitted')\n")          # something to lose
    git(project.repo, "stash", "push", "-q", "-m", "s")                              # a stash to drop
    (project.repo / "src" / "app.py").write_text("print('uncommitted')\n")
    (project.repo / "README.md").write_text("changed\n")
    git(project.repo, "checkout", "-q", "feature")
    (project.repo / "feature.txt").write_text("f")
    git(project.repo, "add", "feature.txt")
    git(project.repo, "commit", "-q", "-m", "feature work")
    git(project.repo, "checkout", "-q", "main")
    (project.repo / "src" / "app.py").write_text("print('uncommitted')\n")
    assert asks(command, project.env), command


@pytest.mark.parametrize("code", [
    "import os\nos.remove('data.csv')", "import os\nos.unlink('notes.txt')", "import os\nos.rmdir('empty_dir')",
    "import shutil\nshutil.rmtree('src')", "from pathlib import Path\nPath('notes.txt').unlink()",
    "from pathlib import Path\nPath('empty_dir').rmdir()", "from send2trash import send2trash\nsend2trash('notes.txt')",
    "import shutil, tempfile\nshutil.move('data.csv', '/dev/null')",
    "import subprocess\nsubprocess.run(['rm', '-f', 'data.csv'])", "import os\nos.system('rm notes.txt')",
])
def test_python_deletes_ask(code, project):
    assert asks_python(code, project.env), code


def test_chat_outputs_and_temp_files_are_users(project):
    assert asks(f"rm {project.workspace}/outputs/report.pdf", project.env)
    assert asks(f"rm -rf {project.workspace}/outputs", project.env)
    temp = Path(tempfile.gettempdir())
    finding = dg.assess_shell(f"rm {temp}/users_tmp_file.txt", project.env).blocking[0]
    assert finding.severity == dg.SEVERITY_LIGHT                                   # explicit, lighter wording


def test_carlegids_own_files_do_not_ask(project):
    env = project.env
    assert not asks(f"rm -rf {project.workspace}/scratch/probe.py", env)
    assert not asks(f"rm {project.workspace}/scripts/run.py", env)
    assert not asks("rm missing-file.txt", env)                                   # nothing to lose
    assert not asks("echo x > src/app.py", env)                                    # an edit with content (tracked)
    assert not asks("mv notes.txt src/notes.txt", env)                             # a move inside the project
    assert not asks("echo hello >> notes.txt", env)


def test_files_created_by_carlegid_this_turn_are_its_own(services, project):
    env = dataclasses.replace(project.env, services=services, conversation_id="chat-1")
    made = project.repo / "tmp_made.txt"
    made.write_text("CarlEgid wrote this in this turn")
    assert asks(f"rm {made}", env)
    user_files.note_created(services, "chat-1", [made])
    assert not asks(f"rm {made}", env)
    services.checkpoints.begin("chat-1", "next turn")                              # a new turn: delivered = user's
    assert asks(f"rm {made}", env)


def test_data_folder_is_carlegids_except_the_users_parts(services, project):
    data = Path(services.settings.paths.data_dir)
    (data / "cache").mkdir(parents=True, exist_ok=True)
    (data / "cache" / "x.bin").write_bytes(b"1")
    (data / "trash" / "2026-01-01").mkdir(parents=True, exist_ok=True)
    (data / "files" / "chat").mkdir(parents=True, exist_ok=True)
    (data / "files" / "chat" / "upload.png").write_bytes(b"1")
    env = dataclasses.replace(project.env, services=services)
    assert not asks(f"rm {data}/cache/x.bin", env)
    assert asks(f"rm {data}/files/chat/upload.png", env)
    assert asks(f"rm -rf {data}/trash", env)


def test_guard_off_restores_the_earlier_rules(project):
    old = dataclasses.replace(project.env, deletion_guard=False)
    assert not asks("rm data.csv", old)
    assert not asks(f"rm {project.workspace}/outputs/report.pdf", old)
    assert asks("rm -rf src", old)                                                 # unchanged: recursive in project


def test_confirmed_assessment_approves_exactly_its_paths(project):
    assessment = dg.assess_shell("rm data.csv notes.txt", project.env)
    approved = dg.approved_of(assessment)
    assert not approved.everything
    assert approved.covers(project.repo / "data.csv") and approved.covers(project.repo / "notes.txt")
    assert not approved.covers(project.repo / "README.md")
    assert dg.approved_of(dg.assess_shell("git clean -fd", project.env)).everything      # targets not listed
    unknown = dg.approved_of(dg.assess_shell("rm $UNKNOWN_VARIABLE_X", project.env))
    assert unknown.everything
