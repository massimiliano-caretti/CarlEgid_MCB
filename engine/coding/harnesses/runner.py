"""
One delegated run: write the harness's config into CarlEgid's state folder, run it in the workspace through an
executor (the tool passes the sandboxed one; plain_executor streams the lines of an unsandboxed run), and return what
happened: exit, final message, the files it changed and their diff (git, else a file snapshot), tokens, steps, time.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.harnesses.base import Endpoint, Harness
from engine.core import foreign_dirs

# (argv, cwd, env, timeout_s) -> (exit code, combined output, timed out)
Executor = Callable[[list[str], Path, dict[str, str], float], Awaitable[tuple[int, str, bool]]]
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache", "dist", "build"}
SNAPSHOT_LIMIT = 20000                    # files hashed at most in a folder that is not a git repository
UNTRACKED_DIFFS = 50                      # new files shown in the diff at most (all are listed as changed)


# --------------------------------------------------------------------------- #
# The result
# --------------------------------------------------------------------------- #

@dataclass
class HarnessResult:
    harness: str
    model: str
    workspace: str
    exit_code: int
    timed_out: bool
    final: str
    files_changed: list[str] = field(default_factory=list)
    diff: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    steps: int | None = None
    duration_s: float = 0.0
    output_tail: str = ""

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    def summary(self) -> str:
        state = "timed out" if self.timed_out else ("finished" if self.exit_code == 0 else f"failed (exit {self.exit_code})")
        counts = [f"{len(self.files_changed)} file(s) changed", f"{self.duration_s:.0f} s"]
        if self.steps is not None:
            counts.append(f"{self.steps} steps")
        if self.input_tokens is not None or self.output_tokens is not None:
            counts.append(f"tokens in {self.input_tokens or 0} / out {self.output_tokens or 0}")
        return f"{self.harness} ({self.model}) {state} in {self.workspace}: " + ", ".join(counts)


# --------------------------------------------------------------------------- #
# What changed in the workspace
# --------------------------------------------------------------------------- #

def _git(workspace: Path, *args: str) -> tuple[int, str]:
    try:
        done = subprocess.run(["git", "-C", str(workspace), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return 1, ""
    return done.returncode, done.stdout


def _digest(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _snapshot(workspace: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for folder, dirs, names in foreign_dirs.walk(workspace):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            path = Path(folder) / name
            files[str(path.relative_to(workspace))] = f"{path.stat().st_size}:{_digest(path)}"
            if len(files) >= SNAPSHOT_LIMIT:
                return files
    return files


@dataclass
class Before:
    head: str = ""                         # the git HEAD at the start ("" = not a git repository)
    dirty: dict[str, str] = field(default_factory=dict)      # uncommitted files at the start -> their digest
    files: dict[str, str] = field(default_factory=dict)      # snapshot of a folder without git
    root: str = ""                         # the repository's top folder (git paths are relative to it)


def _porcelain_paths(repo: Path) -> list[str]:
    code, text = _git(repo, "status", "--porcelain", "--untracked-files=all")
    return [line[3:].split(" -> ")[-1].strip('"') for line in text.splitlines() if len(line) > 3] if code == 0 else []


def before_run(workspace: Path) -> Before:
    code, head = _git(workspace, "rev-parse", "HEAD")
    _, top = _git(workspace, "rev-parse", "--show-toplevel")
    if code != 0 or not top.strip():
        return Before(files=_snapshot(workspace))
    repo = Path(top.strip())               # a workspace inside a repository: porcelain paths start at its top
    return Before(head.strip(), {path: _digest(repo / path) for path in _porcelain_paths(repo)}, root=str(repo))


def changes(workspace: Path, before: Before, diff_chars: int) -> tuple[list[str], str]:
    """(files the run changed, their diff cut at diff_chars). Files already dirty and untouched are left out."""
    if not before.head:
        after = _snapshot(workspace)
        changed = sorted(path for path in set(after) | set(before.files) if after.get(path) != before.files.get(path))
        return changed, ""
    repo = Path(before.root or workspace)
    _, committed = _git(repo, "diff", "--name-only", before.head, "HEAD")
    touched = {path for path in _porcelain_paths(repo) if before.dirty.get(path) != _digest(repo / path)}
    gone = {path for path in before.dirty if not (repo / path).exists()}
    changed = sorted(touched | gone | {line for line in committed.splitlines() if line})
    if not changed:
        return [], ""
    _, diff = _git(repo, "diff", before.head, "--", *changed)
    _, untracked = _git(repo, "ls-files", "--others", "--exclude-standard", "--", *changed)
    for path in foreign_dirs.outside_foreign(repo, [line for line in untracked.splitlines() if line])[:UNTRACKED_DIFFS]:
        _, added = _git(repo, "diff", "--no-index", "--", os.devnull, path)    # a new file as an added diff
        diff += added
        if len(diff) > diff_chars:
            break
    return changed, diff if len(diff) <= diff_chars else diff[:diff_chars] + "\n… (diff cut)"


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #

def write_files(files: dict[Path, str]) -> None:
    """The harness's config files, readable by the owner only (they hold the endpoint, never a key)."""
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        os.chmod(path, 0o600)


async def run_harness(harness: Harness, binary: str, task: str, endpoint: Endpoint, workspace: Path, state: Path, *,
                      executor: Executor, timeout_s: float, max_steps: int = 100, diff_chars: int = 12000,
                      extra_env: dict[str, str] | None = None) -> HarnessResult:
    launch = harness.launch(binary, task, endpoint, state, max_steps)
    write_files(launch.files)
    before = await asyncio.to_thread(before_run, workspace)
    started = time.monotonic()
    code, output, timed_out = await executor(launch.argv, workspace, {**launch.env, **(extra_env or {})}, timeout_s)
    duration = time.monotonic() - started
    parsed = harness.parse(output)
    changed, diff = await asyncio.to_thread(changes, workspace, before, diff_chars)
    return HarnessResult(harness.name, endpoint.model, str(workspace), code, timed_out, parsed.final, changed, diff,
                         parsed.input_tokens, parsed.output_tokens, parsed.steps, round(duration, 1), output[-3000:])


def plain_executor(on_line: Callable[[str], Awaitable[None]] | None = None) -> Executor:
    """An unsandboxed executor that streams each output line to on_line and kills the process group on timeout."""
    async def execute(argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float) -> tuple[int, str, bool]:
        from engine.core.platform import spawn
        from engine.core.platform.os_support import new_session_options
        from engine.core.platform.processes import terminate_process_group

        process = await spawn.start(*argv, cwd=str(cwd), env={**os.environ, **env},      # off the loop (PERF1)
                                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                    stderr=asyncio.subprocess.STDOUT, **new_session_options())
        lines: list[str] = []

        async def pump() -> None:
            assert process.stdout is not None
            async for raw in process.stdout:
                line = raw.decode(errors="replace")
                lines.append(line)
                if on_line is not None:
                    await on_line(line.rstrip("\n"))
            await process.wait()

        try:
            await asyncio.wait_for(pump(), timeout=timeout_s)
        except asyncio.TimeoutError:
            await terminate_process_group(process)
            return -9, "".join(lines), True
        return int(process.returncode or 0), "".join(lines), False
    return execute
