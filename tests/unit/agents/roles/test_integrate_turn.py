"""
PC-7 gaps, the standalone patch integrator: in its own chat turn ("@patch-integrator ..." with a ```patches``` block)
it gets the full deterministic integrate() through `arena` action "integrate": a call that always asks for permission
(it writes to the project, like any edit), a restore point first, the patches applied by git in order, the checks
through the sandbox (faked here) and everything rolled back on a failing check. No model.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.roles import integrate_turn, registry
from engine.tools.framework.base import ToolContext
from engine.tools.orchestration.arena import ArenaTool

DIFF = "--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a = 1\n+a = 2\n"


def git(root: Path, *args: str) -> str:
    identity = ("-c", "user.name=T", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", *identity, *args], cwd=root, capture_output=True, text=True, check=True).stdout


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "p"
    (root / "src").mkdir(parents=True)
    (root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "s")
    return root


class Checkpoints:
    def __init__(self):
        self.begun: list[str] = []
        self.saved: dict[str, bytes | None] = {}

    def begin(self, conversation_id, label):
        self.begun.append(label)
        return len(self.begun)

    def save_original(self, conversation_id, path, original):
        self.saved[Path(path).name] = original


def context_for(repo: Path, message: str) -> ToolContext:
    services = SimpleNamespace(
        conversations=SimpleNamespace(get_conversation=lambda cid: {"messages": [
            {"role": "user", "content": message}, {"role": "assistant", "content": "ok"}]}),
        checkpoints=Checkpoints(), file_reads=SimpleNamespace(forget_conversation=lambda cid: None))

    async def emit(event):
        return None

    return ToolContext("c1", "m", services, emit, project_root=repo)  # type: ignore[arg-type]


def message(files=("src/",)) -> str:
    return "@patch-integrator combine\n```patches\n" + json.dumps(
        {"patches": [{"name": "w1", "files": list(files), "diff": DIFF}]}) + "\n```"


@pytest.fixture()
def checks(monkeypatch):
    runs: list[str] = []
    outcome = {"passed": 3, "failed": 0, "errors": 0}

    async def fake_tests(context, root, command, target):
        runs.append(command)
        return dict(outcome)

    monkeypatch.setattr("engine.agents.specialists.arena_runner.run_worktree_tests", fake_tests)
    return runs, outcome


def test_integrate_asks_like_an_edit_and_combines_the_patches_with_a_restore_point(repo, checks):
    runs, _ = checks
    tool = ArenaTool()
    arguments = {"action": "integrate", "test_command": "pytest -q"}
    assert tool.requires_confirmation(arguments, None) and not tool.requires_confirmation({"action": "status"}, None)
    assert "patches" in tool.permission_summary(arguments)
    context = context_for(repo, message())
    result = asyncio.run(tool.run(arguments, context))
    assert result.ok, result.output
    assert "Integration: integrated" in result.output and "Check passed: pytest -q" in result.output
    assert (repo / "src" / "a.py").read_text() == "a = 2\n" and runs == ["pytest -q"]
    checkpoints = context.services.checkpoints
    assert checkpoints.begun == ["Patch integration: w1"] and checkpoints.saved == {"a.py": b"a = 1\n"}


def test_a_failing_check_rolls_everything_back(repo, checks):
    _, outcome = checks
    outcome.update(failed=1)
    result = asyncio.run(ArenaTool().run({"action": "integrate"}, context_for(repo, message())))
    assert not result.ok and "Integration: checks_failed" in result.output and "Rolled back" in result.output
    assert (repo / "src" / "a.py").read_text() == "a = 1\n"


def test_nothing_is_written_without_patches_or_outside_the_files(repo, checks):
    result = asyncio.run(ArenaTool().run({"action": "integrate"}, context_for(repo, "@patch-integrator go")))
    assert not result.ok and "no ```patches``` block" in result.output
    refused = asyncio.run(ArenaTool().run({"action": "integrate"}, context_for(repo, message(files=["docs/"]))))
    assert not refused.ok and "Integration: refused" in refused.output
    context = context_for(repo, message())
    context.project_root = None
    assert "no project open" in asyncio.run(ArenaTool().run({"action": "integrate"}, context)).output
    assert (repo / "src" / "a.py").read_text() == "a = 1\n"


def test_the_role_and_its_turn_facts_point_to_the_real_integration(repo):
    from engine.agents.roles import turn_facts

    role = registry.get("patch-integrator")
    assert "arena" in role.definition.tools and 'action "integrate"' in role.definition.instructions
    facts = turn_facts.with_turn_facts(role.definition, message(), repo).instructions
    assert 'call arena with action "integrate"' in facts and "Applied in a temporary index only" in facts
    assert integrate_turn.last_user_text(context_for(repo, "hello").services, "c1") == "hello"
