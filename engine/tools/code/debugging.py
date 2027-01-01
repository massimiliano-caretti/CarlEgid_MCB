"""
Tools of the structured debugging mode (engine/agents/modes/debug_mode.py).

  start_debugging   turns the debugging protocol on for this turn (when it was not detected automatically),
                    records the observed failure and the hypotheses; read-only (changes no file)
  git_bisect        finds the commit that introduced a regression: runs a test command on the commits between
                    a good and a bad one (git bisect), bounded in steps and time, in a TEMPORARY worktree so the
                    user's working tree, uncommitted changes and branch are never touched. The command must first
                    fail at bad and pass at good (else the range proves nothing and nothing is named); a command
                    that cannot run (exit 126/127) stops the search; the temporary tree is reset after every run

The bisect helper (run_bisect) is plain async code with an injectable command runner, tested on a tiny repo.
"""

from __future__ import annotations

import asyncio
import math
import re
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.tools.framework.base import PATH_SCOPE_SHELL, Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import SettingsView

# --------------------------------------------------------------------------- #
# start_debugging
# --------------------------------------------------------------------------- #


class StartDebuggingTool(Tool):
    name = "start_debugging"
    group = "code"
    read_only = True
    description = (
        "Starts the debugging protocol for a bug, failing test or traceback: reproduce -> 2-3 hypotheses -> instrument "
        "(DEBUG prints, git_bisect) -> fix the root cause -> verify -> remove the instrumentation. Call it again to "
        "record the failure or hypotheses. Edits no file."
    )
    annotations = ToolAnnotations(idempotent_hint=False, open_world_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "symptom": {"type": "string", "description": "The bug in one sentence"},
            "failure": {"type": "string", "description": "Exact failure observed"},
            "hypotheses": {"type": "array", "items": {"type": "string"},
                           "description": "2-3 causes, each with how to test it"},
        },
    }

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.modes import debug_mode

        session = debug_mode.session_for(context)
        if session is None or context.agent_label:
            return ToolResult(debug_mode.PROTOCOL_NOTE)          # specialists / plan turns: the method as text
        protocol = session.protocol
        started = debug_mode.activate(None, session, str(arguments.get("symptom") or ""))
        notes: list[str] = []
        failure = str(arguments.get("failure") or "").strip()
        if failure:
            notes += protocol.record_failure(failure, "reported failure", "")
        hypotheses = arguments.get("hypotheses")
        if isinstance(hypotheses, list) and hypotheses:
            notes += protocol.record_hypotheses([str(h) for h in hypotheses])
        debug_mode._after_change(session)
        session.card_due = False
        detail, _ = protocol.activity_detail()
        text = (debug_mode.PROTOCOL_NOTE + "\n\n" if started else "") + f"Current stage: {detail}."
        if notes:
            text += "\n" + "\n".join(notes)
        return ToolResult(text, cards=[debug_mode.todos_card_for(session)])


# --------------------------------------------------------------------------- #
# git bisect (bounded, in a temporary worktree)
# --------------------------------------------------------------------------- #

BISECT_STEP_TIMEOUT_S = 120
BISECT_TOTAL_TIMEOUT_S = 900
BISECT_MAX_COMMITS = 4096                 # ~12 steps
SKIP_EXIT_CODE = 125                      # git convention: the commit cannot be tested
NOT_RUNNABLE = (126, 127)                 # shell: not executable / not found: the command is broken, not the commit
FIRST_BAD = re.compile(r"^([0-9a-f]{7,40}) is the first '?bad'? commit", re.MULTILINE)   # git >= 2.47 quotes 'bad'
ONLY_SKIPPED = re.compile(r"only '?skip'?ped commits", re.IGNORECASE)                   # git >= 2.47 quotes 'skip'
CANDIDATE = re.compile(r"^([0-9a-f]{40})$", re.MULTILINE)
REVISION = re.compile(r"^(?!-)[\w./~^@{}-]{1,100}$")      # never a leading "-": git would read it as an option
# Folder the destructive guard judges the test command from: the temporary worktree of each step (a copy of the
# repository under the temp folder), never the repository itself
BISECT_GUARD_CWD = Path(tempfile.gettempdir()) / "carlegid-bisect-worktree"

Runner = Callable[[str, Path, float], Awaitable[tuple[int, str]]]


@dataclass
class BisectResult:
    ok: bool
    first_bad: str = ""                   # full sha of the first bad commit
    summary: str = ""                     # `git show --stat` of that commit
    steps: list[tuple[str, str, int]] = field(default_factory=list)   # (sha, verdict, exit code)
    error: str = ""

    def describe(self) -> str:
        lines = [f"- {sha[:10]}: {verdict} (exit {code})" for sha, verdict, code in self.steps]
        if not self.ok:
            return f"git bisect did not finish: {self.error}\nSteps:\n" + ("\n".join(lines) or "- none")
        return (f"First bad commit: {self.first_bad}\n{self.summary.strip()}\n\nSteps ({len(self.steps)}):\n"
                + "\n".join(lines))


async def _git(repo: Path, *args: str, timeout: float = 60) -> tuple[int, str]:
    from engine.tools.code.execution import run_process
    from engine.sandbox.git_safety import git_argv_async   # the repository's own config never runs programs
    return await run_process(await git_argv_async(repo, *args), repo, timeout,
                             extra_env={"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true", "LC_ALL": "C", "LANGUAGE": ""})


async def _default_runner(command: str, cwd: Path, timeout: float) -> tuple[int, str]:
    from engine.tools.code.execution import run_process
    return await run_process(command, cwd, timeout, shell=True)


def _verdict(exit_code: int) -> str:
    return "good" if exit_code == 0 else ("skip" if exit_code in (SKIP_EXIT_CODE, -1) else "bad")


def _not_runnable(sha: str, exit_code: int) -> str:
    return (f"the command could not run at {sha[:10]} (exit {exit_code}: not found or not executable); "
            "no commit was judged: fix the command")


async def _reset(worktree: Path) -> None:
    """Undoes what a test run wrote in the temporary tree, so the next checkout cannot fail on it."""
    await _git(worktree, "reset", "-q", "--hard")
    await _git(worktree, "clean", "-q", "-ffdx")


async def _check_endpoints(worktree: Path, good_sha: str, bad_sha: str, command: str, runner: Runner,
                           timeout: Callable[[], float], result: BisectResult) -> str:
    """'' when the command fails at bad and passes at good; otherwise why this range cannot show the regression."""
    for sha, expected in ((bad_sha, "bad"), (good_sha, "good")):
        code, output = await _git(worktree, "checkout", "-q", "--detach", sha)
        if code != 0:
            return f"checkout of {sha[:10]} failed: {output.strip()[:300]}"
        exit_code, _ = await runner(command, worktree, timeout())
        await _reset(worktree)
        verdict = _verdict(exit_code)
        result.steps.append((sha, f"{verdict} ({expected} end)", exit_code))
        if exit_code in NOT_RUNNABLE:
            return _not_runnable(sha, exit_code)
        if verdict != expected:
            return (f"the command is {verdict} (exit {exit_code}) at the {expected} revision {sha[:10]}, expected "
                    f"{expected}: this range does not reproduce the regression (wrong revisions, a flaky or "
                    "non-reproducing command, or a bug outside the committed code)")
    return ""


async def run_bisect(repo: Path, good: str, bad: str, command: str, *, runner: Runner | None = None,
                     step_timeout_s: float = BISECT_STEP_TIMEOUT_S, total_timeout_s: float = BISECT_TOTAL_TIMEOUT_S,
                     max_commits: int = BISECT_MAX_COMMITS) -> BisectResult:
    """
    Bisects good..bad with `command` (exit 0 = good, 125 = skip, 126/127 = stop, other = bad; a timeout counts as
    skip) in a temporary detached worktree; the repository's own working tree is never touched. The endpoints are
    tested first (bad must fail, good must pass). Bounded: at most ceil(log2(commits)) + 5 test runs and
    total_timeout_s seconds.
    """
    runner = runner or _default_runner
    repo = Path(repo).resolve()
    for revision in (good, bad):
        if not REVISION.match(revision or ""):
            return BisectResult(False, error=f"invalid revision: {revision!r}")
    code, top = await _git(repo, "rev-parse", "--show-toplevel")
    if code != 0:
        return BisectResult(False, error="not a git repository")
    repo = Path(top.strip())
    resolved = []
    for revision in (good, bad):
        code, sha = await _git(repo, "rev-parse", "--verify", f"{revision}^{{commit}}")
        if code != 0:
            return BisectResult(False, error=f"unknown revision: {revision}")
        resolved.append(sha.strip())
    good_sha, bad_sha = resolved
    code, count = await _git(repo, "rev-list", "--count", f"{good_sha}..{bad_sha}")
    if code != 0 or not count.strip().isdigit() or int(count.strip()) == 0:
        return BisectResult(False, error=f"{good} is not an ancestor of {bad} (nothing to bisect)")
    commits = int(count.strip())
    if commits > max_commits:
        return BisectResult(False, error=f"{commits} commits between good and bad: narrow the range (max {max_commits})")
    max_runs = math.ceil(math.log2(commits + 1)) + 3

    worktree = Path(tempfile.mkdtemp(prefix="carlegid-bisect-"))
    shutil.rmtree(worktree)                                 # git worktree add wants a missing (or empty) folder
    result = BisectResult(False)
    started = time.monotonic()
    admin = None                                            # the temporary worktree's own folder under .git/worktrees

    def remaining() -> float:
        return max(1.0, min(step_timeout_s, total_timeout_s - (time.monotonic() - started)))
    try:
        code, output = await _git(repo, "worktree", "add", "--detach", str(worktree), bad_sha)
        if code != 0:
            return BisectResult(False, error=f"worktree not created: {output.strip()[:300]}")
        code, git_dir = await _git(worktree, "rev-parse", "--absolute-git-dir")
        admin = Path(git_dir.strip()) if code == 0 else None
        problem = await _check_endpoints(worktree, good_sha, bad_sha, command, runner, remaining, result)
        if problem:
            result.error = problem
            return result
        code, output = await _git(worktree, "bisect", "start", bad_sha, good_sha)
        if code != 0:
            return BisectResult(False, error=f"git bisect start failed: {output.strip()[:300]}")
        match = FIRST_BAD.search(output)
        for _ in range(max_runs + 1):
            if match:
                break
            if time.monotonic() - started > total_timeout_s:
                result.error = f"time budget of {total_timeout_s:.0f} s exhausted"
                break
            _, head = await _git(worktree, "rev-parse", "HEAD")
            exit_code, _ = await runner(command, worktree, remaining())
            await _reset(worktree)
            if exit_code in NOT_RUNNABLE:
                result.steps.append((head.strip(), "stop", exit_code))
                result.error = _not_runnable(head, exit_code)
                break
            verdict = _verdict(exit_code)
            result.steps.append((head.strip(), verdict, exit_code))
            code, output = await _git(worktree, "bisect", verdict)
            if ONLY_SKIPPED.search(output):
                candidates = ", ".join(sha[:10] for sha in CANDIDATE.findall(output)) or "unknown"
                result.error = (f"inconclusive: only untestable (skipped or timed out) commits are left; the first "
                                f"bad commit is one of: {candidates}")
                break
            if code != 0:
                result.error = f"git bisect {verdict} failed: {output.strip()[:300]}"
                break
            match = FIRST_BAD.search(output)
        else:
            result.error = result.error or f"step limit of {max_runs} reached"
        if match:
            code, sha = await _git(worktree, "rev-parse", "--verify", f"{match.group(1)}^{{commit}}")
            result.first_bad = sha.strip() if code == 0 else match.group(1)
            _, result.summary = await _git(worktree, "show", "--stat", "--format=%H %an %ad%n%s", result.first_bad)
            result.ok, result.error = True, ""
        elif not result.error:
            result.error = "no first bad commit found"
        return result
    finally:
        try:
            await _git(worktree, "bisect", "reset")
        except Exception:
            pass
        code, _ = await _git(repo, "worktree", "remove", "--force", str(worktree))
        shutil.rmtree(worktree, ignore_errors=True)
        # Only this worktree's own entry: `git worktree prune` would also drop the user's worktrees whose folder is
        # missing right now (an unmounted disk)
        if code != 0 and admin is not None and admin.parent.name == "worktrees" and admin.name.startswith(
                "carlegid-bisect-"):
            shutil.rmtree(admin, ignore_errors=True)


class GitBisectTool(Tool):
    name = "git_bisect"
    group = "code"
    path_scope = PATH_SCOPE_SHELL
    path_arguments = ("repo",)
    default_path = "."
    description = (
        "Finds the commit that introduced a regression (git bisect) by running a command on the commits between good "
        "and bad: exit 0 = good, 125 = skip, else bad. Runs in a temporary worktree (your tree untouched) that sees "
        "only committed code: keep a reproduction script OUTSIDE the repository, called by absolute path."
    )
    annotations = ToolAnnotations(idempotent_hint=False)
    input_schema = {
        "type": "object",
        "properties": {
            "good": {"type": "string", "description": "Revision without the bug"},
            "bad": {"type": "string", "default": "HEAD", "description": "Revision with it"},
            "command": {"type": "string", "description": "Run from the repository root"},
            "repo": {"type": "string", "default": ".", "description": "Repository folder"},
            "step_timeout_s": {"type": "integer", "default": BISECT_STEP_TIMEOUT_S,
                               "description": "Seconds per run, clamped 5-900"},
        },
        "required": ["good", "command"],
    }

    def permission_summary(self, arguments: dict) -> str:
        return (f"git_bisect {arguments.get('good')}..{arguments.get('bad') or 'HEAD'} running: "
                f"{str(arguments.get('command') or '')[:500]}")

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.coding.workspace.paths import resolve_code_path
        from engine.sandbox.core import PURPOSE_TESTS, plan_for

        command = str(arguments.get("command") or "").strip()
        if not command:
            return ToolResult.failure("empty command")
        repo = resolve_code_path(str(arguments.get("repo") or "."), context)
        if not repo.is_dir():
            return ToolResult.failure(f"folder not found: {repo}")
        # The test command is a shell line like run_shell's: the destructive guard confirms what would delete the
        # user's files, and the deletion snapshot protects the user's trees while the steps run (security/)
        from engine.security.guards.deletion_runtime import open_net, settle_into
        from engine.security.guards.destructive_guard import guard_tool_call

        # Its relative paths act in the temporary worktree (a copy), never in the repository: judged from there
        refusal = await guard_tool_call(self, arguments, context, command=command, cwd=BISECT_GUARD_CWD)
        if refusal:
            return refusal
        services: SettingsView = context.services
        settings = services.settings.agent
        try:
            step_timeout = max(5, min(int(arguments.get("step_timeout_s") or BISECT_STEP_TIMEOUT_S), 900))
        except (TypeError, ValueError):
            step_timeout = BISECT_STEP_TIMEOUT_S

        async def sandboxed(text: str, cwd: Path, timeout: float) -> tuple[int, str]:
            # The plan's environment: without bubblewrap (limits only) the secret variables must go too
            plan = plan_for(context, purpose=PURPOSE_TESTS, writable=[cwd], cwd=cwd, include_project=False)
            if plan.refusal:              # the sandbox cannot run: every step's 126 would be read as "bad"
                raise RuntimeError(plan.refusal)
            from engine.sandbox.core.runner import run_sandboxed

            # through run_sandboxed: a timed-out container is removed and its units released
            run = await run_sandboxed(plan, text, cwd, timeout, workspace=context.workspace, label="git bisect")
            return run.code, run.output

        net, refusal = await open_net(self, arguments, context, extra_roots=[repo])
        if refusal:
            return refusal
        await context.status(f"git bisect: {command[:80]}")
        try:
            result = await run_bisect(repo, str(arguments.get("good") or "").strip(),
                                      str(arguments.get("bad") or "HEAD").strip(), command, runner=sandboxed,
                                      step_timeout_s=step_timeout)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return await settle_into(net, ToolResult.failure(f"git bisect failed: {type(exc).__name__}: {exc}"))
        return await settle_into(net, ToolResult(truncate(result.describe(), settings.max_tool_output_chars),
                                                 ok=result.ok))
