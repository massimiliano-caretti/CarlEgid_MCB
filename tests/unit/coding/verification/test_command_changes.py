"""Files changed by commands are edits of the turn (engine/coding/verification/command_changes.py)."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import command_changes, loop_hooks
from engine.coding.verification.session import VerificationSession
from engine.coding.workspace.checkpoints import CheckpointStore
from engine.coding.workspace.command_snapshot import snapshot_before_commands
from engine.tools.framework.base import ToolResult

CALC = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
TEST = "from calc import add, sub\n\n\ndef test_add():\n    assert add(1, 2) == 3\n\n\ndef test_sub():\n    assert sub(3, 2) == 1\n"


class Turn:
    """One coding turn on a small project: the hooks the agent loop calls, with real commands and real tests."""

    def __init__(self, root: Path, base: Path, git: bool):
        self.root = root
        (root / "tests").mkdir(parents=True)
        (root / "calc.py").write_text(CALC)
        (root / "tests/test_calc.py").write_text(TEST)
        (root / "conftest.py").write_text("")
        (root / ".gitignore").write_text("local_settings.py\n")
        if git:
            env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t"}
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "first"]):
                subprocess.run(["git", *args], cwd=root, check=True, env=env)
        store = CheckpointStore(base / "checkpoints")
        store.begin("chat", "turn")
        settings = SimpleNamespace(agent=SimpleNamespace(command_snapshot_max_mb=50, command_snapshot_max_files=5000))
        self.services = SimpleNamespace(checkpoints=store, settings=settings)
        self._ctx = SimpleNamespace(conversation_id="chat", project_root=root, services=self.services, workspace=base)
        self.verification = VerificationSession(root, level="standard", checkpoints=store, conversation_id="chat",
                                                work_dir=base / "work")
        self.modified_files: list[Path] = []
        self.tests_after_last_edit = True
        self.notes: list[str] = []
        self._services = self.services
        self._snapshot_taken = False

    def add_note(self, note):
        self.notes.append(note)

    async def command(self, line: str) -> None:
        call = {"name": "run_shell", "arguments": {"command": line}}
        await loop_hooks.before_tool_calls(self, [call])
        if not self._snapshot_taken:
            self._snapshot_taken = True
            snapshot_before_commands(self._ctx)
        done = subprocess.run(["bash", "-c", line], cwd=self.root, capture_output=True, text=True)
        output = f"{done.stdout}{done.stderr}\nExit code: {done.returncode}"
        await command_changes.observe_call(self, call, ToolResult(output, ok=done.returncode == 0))

    async def edit(self, relative: str, text: str) -> None:
        path = self.root / relative
        await self.verification.before_edit([path])
        path.write_text(text)
        self.verification.note_edit(path)

    async def end(self):
        await command_changes.sync(self)
        return await self.verification.finalize()


@pytest.fixture(params=[pytest.param(True, id="git"), pytest.param(False, id="no-git")])
def turn(request, tmp_path):
    if request.param and not shutil.which("git"):
        pytest.skip("git is not installed")
    made = Turn(tmp_path / "project", tmp_path / "data", request.param)
    yield made
    made.verification.cleanup()


def kinds(report):
    return {f.kind: f for f in report.findings}


def test_a_turn_made_only_of_commands_is_verified(turn):
    async def go():
        await turn.command("sed -i 's/a + b/a * b/' calc.py")
        return await turn.end()

    report = asyncio.run(go())
    assert turn.verification.changed == ["calc.py"] and turn.modified_files == [turn.root / "calc.py"]
    assert not report.ok and not turn.tests_after_last_edit
    regression = kinds(report)["regression"]                     # proved on the original code, not "already failing"
    assert regression.blocking and any("test_add" in i for i in regression.test_ids)
    assert not any("test_sub" in i for i in regression.test_ids)


def test_a_command_after_the_green_run_makes_it_old(turn):
    async def go():
        await turn.command("ls")
        await turn.edit("calc.py", CALC + "\nLIMIT = 1\n")
        assert (await turn.verification.run_impact()).ok
        await turn.command("sed -i 's/a + b/a * b/' calc.py")
        return await turn.end()

    report = asyncio.run(go())
    assert not report.ok and "regression" in kinds(report)
    assert turn.verification.evidence.summary()["tests_status"] == "failed"


def test_damage_done_by_a_command_before_the_first_edit_is_not_pre_existing(turn):
    async def go():
        await turn.command("sed -i 's/a + b/a * b/' calc.py")
        await turn.edit("calc.py", (turn.root / "calc.py").read_text() + "\nLIMIT = 1\n")
        return await turn.end()

    found = kinds(asyncio.run(go()))
    assert "pre_existing" not in found and found["regression"].blocking
    original = turn.verification.originals()[(turn.root / "calc.py").resolve()]
    assert original == CALC                                      # as before the command, not as before the edit


def test_a_failure_older_than_the_turn_stays_pre_existing(turn):
    (turn.root / "calc.py").write_text(CALC.replace("a - b", "a + b"))
    if (turn.root / ".git").exists():
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "broken"], cwd=turn.root,
                       check=True)

    async def go():
        await turn.command("echo 'LIMIT = 1' >> calc.py")
        return await turn.end()

    report = asyncio.run(go())
    assert report.ok and "pre_existing" in kinds(report) and "regression" not in kinds(report)


@pytest.mark.parametrize("line", [
    "ls && cat calc.py", "touch calc.py", "mkdir -p out && echo 1 > out/data.json", "python -m pytest -q >/dev/null",
    "mkdir -p node_modules/x && echo 1 > node_modules/x/index.js", "sed -i 's/a + b/a * b/' calc.py; sed -i 's/a \\* b/a + b/' calc.py",
])
def test_commands_that_change_no_code_are_not_edits(turn, line):
    asyncio.run(turn.command(line))
    assert turn.verification.generation == 0 and turn.verification.changed == []


def test_files_git_ignores_are_not_edits(turn):
    if not (turn.root / ".git").exists():
        pytest.skip("only a git project has ignored files")
    asyncio.run(turn.command("echo 'X = 1' > local_settings.py"))
    assert turn.verification.changed == []


def test_created_deleted_and_moved_files(turn):
    asyncio.run(turn.command("mv calc.py maths.py"))
    assert turn.verification.changed == ["calc.py", "maths.py"] and turn.modified_files == [turn.root / "maths.py"]
    originals = turn.verification.originals()
    assert originals[(turn.root / "calc.py").resolve()] == CALC
    assert originals[(turn.root / "maths.py").resolve()] is None
    assert turn.verification.baseline_state == "skipped"


def test_the_files_the_tests_write_are_not_edits(turn):
    (turn.root / "tests/test_calc.py").write_text(
        TEST + "\n\ndef test_writes():\n    import pathlib, time\n    pathlib.Path('made.py').write_text(f'T = {time.time()}')\n")

    async def go():
        await turn.command("ls")
        await turn.edit("calc.py", CALC + "\nLIMIT = 1\n")
        await turn.verification.run_impact()
        before = turn.verification.generation
        await command_changes.sync(turn)
        return before

    assert asyncio.run(go()) == turn.verification.generation


def test_an_edit_before_the_command_keeps_its_own_original(turn):
    async def go():
        await turn.edit("calc.py", CALC + "\nLIMIT = 1\n")
        await turn.command("sed -i 's/LIMIT = 1/LIMIT = 2/' calc.py")

    asyncio.run(go())
    assert turn.verification.originals()[(turn.root / "calc.py").resolve()] == CALC
    assert turn.verification.baseline_state == "done"            # measured before the edit: still true


def test_a_project_folder_inside_a_repository(tmp_path):
    outer = tmp_path / "repo"
    outer.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=outer, check=True)
    turn = Turn(outer / "apps" / "one [1]", tmp_path / "data", git=False)
    try:
        asyncio.run(turn.command("sed -i 's/a + b/a * b/' calc.py"))
        assert turn.verification.originals()[(turn.root / "calc.py").resolve()] == CALC
    finally:
        turn.verification.cleanup()


@pytest.mark.parametrize("line", ["rm tests/test_calc.py && sed -i 's/a + b/a * b/' calc.py",
                                  "sed -i 's/assert add(1, 2) == 3/assert True/' tests/test_calc.py; sed -i 's/a + b/a * b/' calc.py"])
def test_a_test_removed_or_emptied_by_a_command_blocks_the_end(turn, line):
    async def go():
        await turn.command(line)
        return await turn.end()

    assert kinds(asyncio.run(go()))["test_weakened"].blocking


def test_a_background_command_is_seen_at_the_end(turn):
    async def go():
        await turn.command("(sleep 0.4; sed -i 's/a + b/a * b/' calc.py) >/dev/null 2>&1 &")
        assert turn.verification.changed == []
        await asyncio.sleep(1)
        return await turn.end()

    assert not asyncio.run(go()).ok


def test_the_scan_lists_what_the_other_project_walks_list(tmp_path):
    from engine.coding.workspace.worktrees import walk_project
    for name in ("a.py", "pkg/b.ts", "Makefile", "data.json", "node_modules/x/i.js", "build/o.py", "x.egg-info/s.py",
                 "vendored/.git", "vendored/v.py", ".hidden/h.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("1")
    (tmp_path / "link.py").symlink_to(tmp_path / "a.py")
    scanned = set(command_changes.CommandWatch(tmp_path).scan())
    assert scanned == {p.as_posix() for p in walk_project(tmp_path) if command_changes.watched(p.name)}
    assert scanned == {"a.py", "pkg/b.ts", "Makefile", ".hidden/h.py"}
