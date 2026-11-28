"""
Ignored files in the command snapshot of a git project (engine/coding/workspace/ignored_snapshot.py): individually
ignored files are copied beside the git snapshot and come back after undo when a command changed or deleted them;
whole ignored folders, sensitive files and links are never copied; ignored files created since are never removed;
beyond the caps nothing is copied and the git snapshot works as before; dropping a snapshot drops its copy.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from engine.coding.workspace import command_snapshot as cs
from engine.coding.workspace import ignored_snapshot as ig
from engine.tools.framework.base import ToolContext

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": "/usr/bin:/bin"}


def git_project(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    env = {**GIT_ENV, "HOME": str(root)}
    (root / ".gitignore").write_text("local.yaml\n*.log\nbuild/\n.env\ndata/\n", encoding="utf-8")
    (root / "a.txt").write_text("a0\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
    subprocess.run(["git", "add", "."], cwd=root, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True, env=env)
    (root / "local.yaml").write_text("port: 8000\n", encoding="utf-8")
    (root / "run.log").write_text("started\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
    (root / "build").mkdir()
    (root / "build" / "out.bin").write_bytes(b"\0" * 10)
    return root


def context(services, root: Path):
    async def emit(event):
        pass
    chat = services.conversations.create_conversation()
    services.checkpoints.begin(chat["id"], "turn")
    return ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit, project_root=root)


def test_ignored_files_come_back_after_undo(services, tmp_path):
    root = git_project(tmp_path)
    snapshot = cs.snapshot_before_commands(context(services, root))
    copy = snapshot["ignored"]
    assert ig.saved_paths(copy) == {"local.yaml", "run.log"}                 # no .env, no build/ folder
    assert Path(copy["dir"]).name.endswith(ig.FOLDER_SUFFIX)
    # the commands of the turn
    (root / "local.yaml").write_text("port: 9999\n", encoding="utf-8")
    (root / "run.log").unlink()
    (root / "a.txt").write_text("a1\n", encoding="utf-8")
    (root / "new.log").write_text("made by the turn\n", encoding="utf-8")
    (root / ".env").write_text("TOKEN=changed\n", encoding="utf-8")
    rows = cs.differences(snapshot)
    assert rows == [("M", "a.txt"), ("M", "local.yaml"), ("D", "run.log")]
    cs.restore(snapshot, rows)
    assert (root / "local.yaml").read_text(encoding="utf-8") == "port: 8000\n"
    assert (root / "run.log").read_text(encoding="utf-8") == "started\n"
    assert (root / "a.txt").read_text(encoding="utf-8") == "a0\n"
    assert (root / "new.log").exists()                                       # an ignored file made since stays
    assert (root / ".env").read_text(encoding="utf-8") == "TOKEN=changed\n"  # sensitive: never duplicated
    assert cs.differences(snapshot) == []


def test_caps_and_folders(tmp_path):
    root = git_project(tmp_path)
    folder = tmp_path / "copy"
    skipped = ig.take_ignored_copy(cs._git, root, ".", folder, cs._ignored_dirs(), max_mb=20, max_files=1)
    assert skipped and "skipped" in skipped and not folder.exists()
    assert ig.take_ignored_copy(cs._git, root, ".", folder, cs._ignored_dirs(), max_mb=0) is None
    (root / "data").mkdir()
    (root / "data" / "big.csv").write_text("x\n", encoding="utf-8")
    copy = ig.take_ignored_copy(cs._git, root, ".", folder, cs._ignored_dirs())
    assert ig.saved_paths(copy) == {"local.yaml", "run.log"}                 # data/ is a whole ignored folder
    assert ig.take_ignored_copy(cs._git, root, ".", folder, cs._ignored_dirs()) is None   # once per turn
    (root / "local.yaml").unlink()
    (root / "local.yaml").mkdir()                                            # a folder now: never removed for it
    assert ig.ignored_restore(copy, root, ["local.yaml"]) == [] and (root / "local.yaml").is_dir()
    ig.drop_ignored_copy(copy)
    assert not folder.exists()


def test_a_project_without_ignored_files_keeps_the_plain_git_snapshot(services, tmp_path):
    root = tmp_path / "plain"
    root.mkdir()
    env = {**GIT_ENV, "HOME": str(root)}
    (root / "a.txt").write_text("a0\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=env)
    subprocess.run(["git", "add", "."], cwd=root, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True, env=env)
    snapshot = cs.snapshot_before_commands(context(services, root))
    assert snapshot and "ignored" not in snapshot
    (root / "a.txt").write_text("a1\n", encoding="utf-8")
    assert cs.differences(snapshot) == [("M", "a.txt")]
