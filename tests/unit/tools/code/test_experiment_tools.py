"""
F114: the experimental debugging tools on reproducible bugs (no model, no GPU, no network).

Every experiment must DISCRIMINATE (its result says which hypothesis holds, or says plainly that it cannot) and must
leave the user's repository exactly as it was: HEAD, branch, index, working tree, untracked and ignored files,
stash, refs and the worktree list.

    git_bisect        run_bisect on a 7-commit repository, clean and dirty, with commands that write files, cannot
                      run, time out, or do not reproduce the bug; cancelled midway; a stale user worktree kept
    minimize_failure  a real process reduces a failing input to the two lines that trigger it
    trace_execution   the tracer shows the value that tells two hypotheses apart, repository untouched
    localize          a traceback ranks the guilty function over its innocent neighbour (deterministic picks)
"""

from __future__ import annotations

import asyncio
import hashlib
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from engine.tools.code.debugging import run_bisect

BUG_AT = 4                                         # commit number (1-based) that introduces the bug
COMMITS = 7


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org",
                           "-c", "init.defaultBranch=main", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def snapshot(repo: Path) -> dict:
    """Everything a debugging experiment must not change in the user's repository."""
    files = {}
    for path in sorted(repo.rglob("*")):
        if path.is_file() and ".git" not in path.relative_to(repo).parts:
            files[str(path.relative_to(repo))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "head": git(repo, "rev-parse", "HEAD"),
        "branch": git(repo, "symbolic-ref", "-q", "HEAD"),
        "status": git(repo, "status", "--porcelain", "--untracked-files=all", "--ignored"),
        "index": git(repo, "ls-files", "--stage"),
        "staged": git(repo, "diff", "--cached"),
        "unstaged": git(repo, "diff"),
        "stash": git(repo, "stash", "list", "--format=%H %gs"),
        "refs": git(repo, "for-each-ref", "--format=%(refname) %(objectname)"),
        "worktrees": git(repo, "worktree", "list", "--porcelain"),
        "bisect_log": (repo / ".git" / "BISECT_LOG").exists(),
        "files": files,
    }


def make_repo(root: Path) -> tuple[Path, list[str]]:
    """value.py returns the right total up to commit BUG_AT - 1; from BUG_AT on it drops the last item."""
    repo = root / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / ".gitignore").write_text("build/\n", encoding="utf-8")
    shas = []
    for number in range(1, COMMITS + 1):
        body = "items[:-1]" if number >= BUG_AT else "items"
        (repo / "value.py").write_text(f"def total(items):\n    return sum({body})\n", encoding="utf-8")
        (repo / "notes.txt").write_text(f"revision {number}\n", encoding="utf-8")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", f"commit {number}")
        shas.append(git(repo, "rev-parse", "HEAD"))
    return repo, shas


def reproduction(root: Path, extra: str = "") -> str:
    """A reproduction script OUTSIDE the repository (the temporary worktree sees only committed code)."""
    script = root / "repro.py"
    script.write_text("import sys\nsys.path.insert(0, '.')\n" + extra +
                      "from value import total\nsys.exit(0 if total([1, 2, 3]) == 6 else 1)\n", encoding="utf-8")
    return f"{sys.executable} {script}"


def make_dirty(repo: Path) -> None:
    """A stash entry, a staged change, an unstaged change, an untracked and an ignored file."""
    (repo / "notes.txt").write_text("stashed work\n", encoding="utf-8")
    git(repo, "stash", "push", "-q", "-m", "user stash")
    (repo / "staged.txt").write_text("staged\n", encoding="utf-8")
    git(repo, "add", "staged.txt")
    (repo / "value.py").write_text("def total(items):\n    return sum(items)  # local fix in progress\n",
                                   encoding="utf-8")
    (repo / "untracked.txt").write_text("not committed\n", encoding="utf-8")
    (repo / "build").mkdir()
    (repo / "build" / "out.bin").write_bytes(b"\x00ignored")


def bisect(repo: Path, shas: list[str], command: str, **kwargs):
    return asyncio.run(run_bisect(repo, shas[0], "HEAD", command, **kwargs))


# --------------------------------------------------------------------------- #
# git_bisect
# --------------------------------------------------------------------------- #

def test_bisect_names_exactly_the_commit_that_introduced_the_bug(tmp_path):
    repo, shas = make_repo(tmp_path)
    before = snapshot(repo)
    result = bisect(repo, shas, reproduction(tmp_path), step_timeout_s=30)
    assert result.ok, result.describe()
    assert result.first_bad == shas[BUG_AT - 1] and f"commit {BUG_AT}" in result.summary
    assert [verdict for _, verdict, _ in result.steps[:2]] == ["bad (bad end)", "good (good end)"]
    assert snapshot(repo) == before


def test_bisect_on_a_dirty_tree_works_on_a_copy_and_loses_nothing(tmp_path):
    repo, shas = make_repo(tmp_path)
    make_dirty(repo)
    before = snapshot(repo)
    # The uncommitted local fix is invisible to the bisect: it judges the committed history only
    result = bisect(repo, shas, reproduction(tmp_path), step_timeout_s=30)
    assert result.ok and result.first_bad == shas[BUG_AT - 1], result.describe()
    assert snapshot(repo) == before
    assert "user stash" in before["stash"] and "local fix" in (repo / "value.py").read_text(encoding="utf-8")


def test_a_command_that_writes_files_does_not_break_the_search(tmp_path):
    """Before F114 the next checkout failed on the files the test run had changed in the temporary tree."""
    repo, shas = make_repo(tmp_path)
    make_dirty(repo)
    before = snapshot(repo)
    writes = ("open('notes.txt', 'w').write('changed by the test')\n"
              "open('generated.txt', 'w').write('x')\nimport os\nos.makedirs('build', exist_ok=True)\n")
    result = bisect(repo, shas, reproduction(tmp_path, writes), step_timeout_s=30)
    assert result.ok and result.first_bad == shas[BUG_AT - 1], result.describe()
    assert snapshot(repo) == before


def test_a_command_that_cannot_run_names_no_commit(tmp_path):
    """Before F114 exit 127 at every step read as "bad" and the first commit after good was named."""
    repo, shas = make_repo(tmp_path)
    before = snapshot(repo)
    result = bisect(repo, shas, "no-such-command-f114 --check", step_timeout_s=30)
    assert not result.ok and not result.first_bad
    assert "could not run" in result.error and "127" in result.error
    assert snapshot(repo) == before


def test_a_range_that_does_not_reproduce_names_no_commit(tmp_path):
    repo, shas = make_repo(tmp_path)
    before = snapshot(repo)
    always_fails = bisect(repo, shas, "false", step_timeout_s=30)
    assert not always_fails.ok and "at the good revision" in always_fails.error
    never_fails = bisect(repo, shas, "true", step_timeout_s=30)
    assert not never_fails.ok and "at the bad revision" in never_fails.error
    assert not always_fails.first_bad and not never_fails.first_bad
    assert snapshot(repo) == before


def test_a_timeout_midway_is_a_skip_and_the_answer_says_it_is_inconclusive(tmp_path):
    repo, shas = make_repo(tmp_path)
    before = snapshot(repo)
    # The step at the bug's parent hangs: the culprit can no longer be told apart from it
    hang = (f"if open('notes.txt').read() == 'revision {BUG_AT - 1}\\n':\n"
            "    import time\n    time.sleep(30)\n")
    result = bisect(repo, shas, reproduction(tmp_path, hang), step_timeout_s=2)
    if result.ok:                                 # the search did not need the hanging commit
        assert result.first_bad == shas[BUG_AT - 1]
    else:
        assert "inconclusive" in result.error
        assert shas[BUG_AT - 1][:10] in result.error and shas[BUG_AT - 2][:10] in result.error
    assert any(verdict == "skip" and code == -1 for _, verdict, code in result.steps)
    assert snapshot(repo) == before


def test_the_total_budget_stops_the_search_and_restores_everything(tmp_path):
    repo, shas = make_repo(tmp_path)
    make_dirty(repo)
    before = snapshot(repo)
    slow = "import time\ntime.sleep(1.0)\n"
    result = bisect(repo, shas, reproduction(tmp_path, slow), step_timeout_s=30, total_timeout_s=1.5)
    assert not result.ok and not result.first_bad and result.error
    assert snapshot(repo) == before


def test_a_cancelled_bisect_removes_its_worktree(tmp_path):
    repo, shas = make_repo(tmp_path)
    make_dirty(repo)
    before = snapshot(repo)
    started = asyncio.Event()

    async def hanging(command, cwd, timeout):
        started.set()
        await asyncio.sleep(60)
        return 0, ""

    async def scenario():
        task = asyncio.create_task(run_bisect(repo, shas[0], "HEAD", "true", runner=hanging))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert snapshot(repo) == before


def test_a_stale_worktree_of_the_user_is_never_pruned(tmp_path):
    """Before F114 the clean-up ran `git worktree prune`, dropping the user's worktree on an unmounted disk."""
    repo, shas = make_repo(tmp_path)
    elsewhere = tmp_path / "usb-disk" / "feature"
    git(repo, "worktree", "add", "-q", "-b", "feature", str(elsewhere), shas[2])
    import shutil
    shutil.rmtree(tmp_path / "usb-disk")                 # the disk is unplugged: the folder is missing
    before = snapshot(repo)
    result = bisect(repo, shas, reproduction(tmp_path), step_timeout_s=30)
    assert result.ok and result.first_bad == shas[BUG_AT - 1]
    assert snapshot(repo) == before and str(elsewhere) in before["worktrees"]


# --------------------------------------------------------------------------- #
# minimize_failure
# --------------------------------------------------------------------------- #

PARSER = textwrap.dedent("""\
    import sys
    lines = open(sys.argv[1]).read().splitlines()
    if "[open" in lines and "close]" not in lines and any(line.startswith("key=") for line in lines):
        raise ValueError("unbalanced section")
""")


def test_minimize_reduces_a_failing_input_to_the_two_lines_that_trigger_it(tmp_path):
    from engine.coding.assist.minimize import minimize_failure
    from engine.sandbox.core.process import run_process

    repo, _ = make_repo(tmp_path)
    (repo / "parse.py").write_text(PARSER, encoding="utf-8")
    noise = [f"comment {index}" for index in range(40)]
    lines = noise[:13] + ["[open"] + noise[13:29] + ["key=1"] + noise[29:]
    (repo / "input.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "parser")
    make_dirty(repo)
    before = snapshot(repo)

    async def executor(command, cwd, timeout):
        return await run_process(command, cwd, timeout, shell=True, extra_env={"PYTHONDONTWRITEBYTECODE": "1"})

    outcome = asyncio.run(minimize_failure(None, repo, "input.txt", f"{sys.executable} parse.py {{input}}",
                                           executor=executor, work_dir=tmp_path / "scratch"))
    assert outcome.ok and outcome.one_minimal, outcome.text
    assert outcome.minimal == "[open\nkey=1\n"
    assert "ValueError" in outcome.failure and "Kept lines of the original: 14, 31" in outcome.text
    assert snapshot(repo) == before


# --------------------------------------------------------------------------- #
# trace_execution
# --------------------------------------------------------------------------- #

def test_trace_shows_the_value_that_tells_the_hypotheses_apart(services, tmp_path):
    """H1: total() gets fewer items than it was given; H2: sum() adds wrongly. The trace shows items[:-1]."""
    from engine.tools.code.trace import TraceExecutionTool
    from engine.tools.framework.base import ToolContext

    repo, _ = make_repo(tmp_path)
    (repo / "value.py").write_text("def total(items):\n    kept = items[:-1]\n    return sum(kept)\n",
                                   encoding="utf-8")
    git(repo, "commit", "-qam", "explicit slice")
    make_dirty(repo)
    (repo / "value.py").write_text("def total(items):\n    kept = items[:-1]\n    return sum(kept)\n",
                                   encoding="utf-8")
    before = snapshot(repo)
    services.settings.agent.python_executable = sys.executable

    async def emit(event):
        return None

    context = ToolContext(conversation_id="f114-trace", model_name="m", services=services, emit=emit)
    result = asyncio.run(TraceExecutionTool().run({"target": "value:total([1, 2, 3])", "focus": ["total"],
                                                   "path": str(repo)}, context))
    assert result.ok, result.output
    assert "Outcome: returned 3" in result.output                 # 1 + 2: the 3 never reached sum()
    assert "items=list(len=3)" in result.output or "items=[1, 2, 3]" in result.output
    assert "kept=[1, 2]" in result.output or "kept=list(len=2)" in result.output
    assert snapshot(repo) == before


# --------------------------------------------------------------------------- #
# localize (deterministic picks, no model)
# --------------------------------------------------------------------------- #

def test_localize_ranks_the_function_in_the_traceback_over_its_neighbour(tmp_path):
    from engine.coding.analysis import localization

    repo, _ = make_repo(tmp_path)
    (repo / "report.py").write_text(textwrap.dedent("""\
        from value import total


        def header(title):
            return title.upper()


        def render(rows):
            return header("report") + str(total(rows) / len(rows))
    """), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "report")
    make_dirty(repo)
    before = snapshot(repo)
    traceback = textwrap.dedent(f"""\
        render([]) crashes:
        Traceback (most recent call last):
          File "{repo}/report.py", line 9, in render
            return header("report") + str(total(rows) / len(rows))
        ZeroDivisionError: division by zero
    """)
    result = asyncio.run(localization.localize(repo, traceback, ask=None, max_s=10, index_wait_s=0.1))
    assert not result.empty
    assert result.files[0].path == "report.py", [f.path for f in result.files]
    picked = [symbol.name for symbol in result.symbols if symbol.path == "report.py"]
    assert picked and picked[0] == "render", picked
    assert any(r.symbol == "render" and r.start <= 9 <= r.end for r in result.ranges), result.ranges
    assert snapshot(repo) == before
