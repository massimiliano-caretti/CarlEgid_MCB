"""
Setup of the isolated copies (engine/coding/workspace/copy_setup.py): copy_include of ignored files and a setup command
declared in the front matter of CarlEgid.md, applied by WorktreeManager.create(context=...) before the baseline;
the same permission as the project hooks; never written in the user's project; nothing declared = the copy is made
exactly as before; the chat worktree mode runs the setup at its first turn.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess

import pytest
from tests.unit.coding.workspace.test_agent_web_hooks import FakePermissions, make_context

FRONT = """---
copy_include:
  - .env.test
  - generated/
  - "conf/*.json"
setup:
  - printf 'built\\n' > built.txt
setup_timeout: 30
---
# Project
"""


def _git_project(tmp_path, front: str | None = FRONT):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = tmp_path / "proj"
    root.mkdir(parents=True)
    (root / ".gitignore").write_text(".env*\ngenerated/\nconf/\nsecrets/\n", encoding="utf-8")
    (root / "main.py").write_text("print('hi')\n", encoding="utf-8")
    if front is not None:
        (root / "CarlEgid.md").write_text(front, encoding="utf-8")
    (root / ".env.test").write_text("A=1\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=never\n", encoding="utf-8")
    (root / "generated").mkdir()
    (root / "generated" / "api.py").write_text("X = 1\n", encoding="utf-8")
    (root / "generated" / "token.txt").write_text("no\n", encoding="utf-8")
    (root / "conf").mkdir()
    (root / "conf" / "a.json").write_text("{}", encoding="utf-8")
    (root / "conf" / "credentials.json").write_text("{}", encoding="utf-8")
    for command in (["init", "-q"], ["add", "-A"], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"]):
        subprocess.run(["git", *command], cwd=root, check=True, capture_output=True)
    return root


def test_parse_front_matter_and_nothing_declared():
    from engine.coding.workspace.copy_setup import parse_copy_setup

    config = parse_copy_setup(FRONT)
    assert config.copy_include == (".env.test", "generated/", "conf/*.json")
    assert config.setup == ("printf 'built\\n' > built.txt",) and config.timeout_s == 30
    assert not parse_copy_setup("# no front matter\n").declared
    assert not parse_copy_setup("---\nhooks:\n  before_finish: [pytest]\n---\n").declared
    assert parse_copy_setup("---\nsetup: npm ci\nsetup_timeout: 99999\n---\n").timeout_s == 1800


def test_included_files_rules(tmp_path):
    from engine.coding.workspace.copy_setup import included_files

    root = _git_project(tmp_path)
    (root / "outside").symlink_to(tmp_path)
    found = {p.as_posix() for p in included_files(root, [".env.test", "generated/", "conf/*.json", "../x", "/etc/passwd",
                                                         "outside", ".git/config"])}
    # Explicitly named secret-looking file: copied; globs and folders never bring secret-looking files
    assert found == {".env.test", "generated/api.py", "conf/a.json"}
    assert {p.as_posix() for p in included_files(root, ["*"])} >= {"main.py"}
    assert ".env" not in {p.as_posix() for p in included_files(root, [".env*", "*"])}
    assert ".env" in {p.as_posix() for p in included_files(root, [".env"])}


def test_nothing_declared_copy_is_unchanged(services, tmp_path):
    from engine.coding.workspace.worktrees import WorktreeManager

    root = _git_project(tmp_path, front=None)
    manager = WorktreeManager(tmp_path / "wt")
    context, events = make_context(services, project_root=root)
    services.permissions = FakePermissions(services.permissions)
    plain = asyncio.run(manager.create(root, "g1", 1))
    with_context = asyncio.run(manager.create(root, "g2", 1, context=context))
    assert plain.setup == with_context.setup == ""
    assert plain.baseline == with_context.baseline
    assert not (with_context.path / ".env.test").exists()                 # ignored files: as before
    assert services.permissions.requests == [] and events == []
    asyncio.run(manager.remove_group("g1"))
    asyncio.run(manager.remove_group("g2"))


def test_copy_include_and_setup_in_the_copy_only(services, tmp_path):
    from engine.coding.workspace.worktrees import WorktreeManager

    root = _git_project(tmp_path)
    manager = WorktreeManager(tmp_path / "wt")
    context, _ = make_context(services, project_root=root)
    services.permissions = FakePermissions(services.permissions)
    worktree = asyncio.run(manager.create(root, "g", 1, context=context))
    assert worktree.kind == "git" and worktree.setup == "ok"
    tree = worktree.path
    assert (tree / ".env.test").read_text(encoding="utf-8") == "A=1\n"
    assert (tree / "generated" / "api.py").exists() and (tree / "conf" / "a.json").exists()
    assert not (tree / ".env").exists() and not (tree / "generated" / "token.txt").exists()
    assert not (tree / "conf" / "credentials.json").exists()
    assert (tree / "built.txt").read_text(encoding="utf-8") == "built\n"
    assert not (root / "built.txt").exists()                              # never in the user's project
    # Same permission path as the hooks: run_shell, the exact command shown, the folder is the project
    request = services.permissions.requests[0]
    assert request["tool"] == "run_shell" and "built.txt" in request["summary"] and request["folder"] == str(root)
    # The setup output and the included files are part of the baseline: not changes of the attempt
    changes, _ = manager.collect_changes(worktree)
    assert changes == []
    # A second copy of the group: no new dialog (approved for the chat)
    second = asyncio.run(manager.create(root, "g", 2, context=context))
    assert second.setup == "ok" and len(services.permissions.requests) == 1
    asyncio.run(manager.remove_group("g"))


def test_denied_or_failing_setup_does_not_stop_the_copy_and_is_not_retried(services, tmp_path):
    from engine.coding.workspace.worktrees import WorktreeManager

    root = _git_project(tmp_path, FRONT.replace("printf 'built\\n' > built.txt", "exit 7"))
    manager = WorktreeManager(tmp_path / "wt")
    context, events = make_context(services, project_root=root)
    services.permissions = FakePermissions(services.permissions)
    first = asyncio.run(manager.create(root, "g", 1, context=context))
    assert first.setup == "failed" and first.path.is_dir() and (first.path / ".env.test").exists()
    assert any("exit code 7" in str(getattr(event, "data", event)) for event in events)
    second = asyncio.run(manager.create(root, "g", 2, context=context))
    assert second.setup == "failed" and len(services.permissions.requests) == 1
    asyncio.run(manager.remove_group("g"))
    # Denied: skipped, the copy is still made
    denied_root = _git_project(tmp_path / "d")
    services.permissions = FakePermissions(services.permissions.real, allow=False)
    other, _ = make_context(services, project_root=denied_root)
    worktree = asyncio.run(manager.create(denied_root, "h", 1, context=other))
    assert worktree.setup == "skipped" and not (worktree.path / "built.txt").exists()
    asyncio.run(manager.remove_group("h"))


def test_network_users_get_no_setup(services, tmp_path):
    from engine.coding.workspace.worktrees import WorktreeManager

    root = _git_project(tmp_path)
    manager = WorktreeManager(tmp_path / "wt")
    context, _ = make_context(services, project_root=root, restricted=True)
    services.permissions = FakePermissions(services.permissions)
    worktree = asyncio.run(manager.create(root, "g", 1, context=context))
    assert worktree.setup == "skipped" and not (worktree.path / ".env.test").exists()
    assert services.permissions.requests == []
    asyncio.run(manager.remove_group("g"))


def test_chat_worktree_runs_the_setup_at_the_first_turn(services, tmp_path):
    from engine.agents.chat import turn_hooks
    from engine.coding.workspace import chat_worktree

    root = _git_project(tmp_path)
    conversation = dict(services.conversations.create_conversation(), code_folder=str(root))
    worktree = asyncio.run(chat_worktree.start(services, conversation))
    try:
        assert worktree.setup == "pending" and (worktree.path / ".env.test").exists()
        assert not (worktree.path / "built.txt").exists()
        context, _ = make_context(services, conversation_id=conversation["id"], project_root=worktree.path)
        services.permissions = FakePermissions(services.permissions)
        assert asyncio.run(turn_hooks.at_turn_start(services, context, "hello", True)) == ""
        current = chat_worktree.current(services, conversation["id"])
        assert current.setup == "ok" and (current.path / "built.txt").exists()
        assert not (root / "built.txt").exists()
        assert chat_worktree.changes_of(services, current)[0] == []       # the setup output is not a chat change
        asyncio.run(turn_hooks.at_turn_start(services, context, "again", False))
        assert len(services.permissions.requests) == 1                    # run once
    finally:
        asyncio.run(chat_worktree.manager(services).remove(worktree))
