"""
Shared shapes of the forge integration (GitHub / GitLab) and the runner of their command-line clients.

The forge CLIs (`gh`, `glab`) are DETECTED, never installed: when the one a repository needs is missing the
tools say so and plain git keeps working. They run without a shell (separate arguments), without prompts
(GH_PROMPT_DISABLED, GLAB_NO_PROMPT, GIT_TERMINAL_PROMPT=0), without pagers and colors; bodies of PRs and
comments go through stdin, never through the command line.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from engine.core.platform import spawn

CLI_TIMEOUT_S = 90
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
NO_PROMPT_ENV = {"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "GLAB_NO_PROMPT": "1", "NO_PROMPT": "1",
                 "GIT_TERMINAL_PROMPT": "0", "NO_COLOR": "1", "CLICOLOR": "0", "PAGER": "cat", "GH_PAGER": "cat",
                 "GLAB_PAGER": "cat", "TERM": "dumb"}
AUTH_FAILURE = re.compile(r"auth login|not logged in|authentication (required|failed)|HTTP 401|bad credentials|"
                          r"no token|could not authenticate|To get started with GitHub CLI", re.IGNORECASE)

# Check states, normalised (GitHub "bucket", GitLab job/pipeline status)
PASS, FAIL, PENDING, SKIPPED, CANCELLED = "pass", "fail", "pending", "skipped", "cancelled"


class ForgeError(Exception):
    """A forge operation failed (message ready for the model)."""


class ForgeUnavailable(ForgeError):
    """No usable forge client for this repository (CLI missing, unknown host, not signed in)."""


@dataclass
class Issue:
    number: int
    title: str
    body: str = ""
    state: str = ""
    url: str = ""
    author: str = ""
    labels: list[str] = field(default_factory=list)
    comments: list[dict] = field(default_factory=list)       # {"author", "body", "created"}
    linked_prs: list[dict] = field(default_factory=list)     # {"number", "url", "state", "title"}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PullRequest:
    number: int
    url: str = ""
    title: str = ""
    state: str = ""
    draft: bool = False
    head: str = ""
    base: str = ""
    head_sha: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Check:
    name: str
    state: str                       # pass | fail | pending | skipped | cancelled
    workflow: str = ""
    link: str = ""
    run_id: str = ""
    job_id: str = ""
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewThread:
    id: str
    path: str = ""
    line: int | None = None
    resolved: bool = False
    outdated: bool = False
    comments: list[dict] = field(default_factory=list)       # {"id", "author", "body", "url"}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def clean(text: str) -> str:
    """Output without ANSI escapes and carriage returns."""
    return ANSI.sub("", text or "").replace("\r\n", "\n").replace("\r", "\n")


async def run_cli(command: list[str], cwd: Path, timeout_s: float = CLI_TIMEOUT_S, stdin: str | None = None) -> tuple[int, str, str]:
    """Runs a forge CLI: (exit code, stdout, stderr). Never raises for a failing command; a missing program -> 127."""
    from engine.sandbox.git_safety import safe_git_env

    # gh/glab run git in the repository themselves: same neutralised repository config as CarlEgid's own git calls
    env = await asyncio.to_thread(safe_git_env, cwd, {**os.environ, **NO_PROMPT_ENV})
    try:
        process = await spawn.start(
            *command, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=True)
    except (FileNotFoundError, PermissionError) as exc:
        return 127, "", str(exc)
    try:
        out, err = await asyncio.wait_for(process.communicate(stdin.encode() if stdin is not None else None), timeout_s)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return -1, "", f"timed out after {timeout_s:.0f} s"
    except asyncio.CancelledError:
        process.kill()
        raise
    return process.returncode or 0, clean(out.decode(errors="replace")), clean(err.decode(errors="replace"))


def parse_json(text: str) -> Any:
    """JSON of a CLI output (tolerates text before the document); None when there is none."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    for opener in ("{", "["):
        start = text.find(opener)
        if start >= 0:
            try:
                return json.loads(text[start:])
            except ValueError:
                continue
    return None


def failure_message(cli: str, args: list[str], code: int, out: str, err: str) -> str:
    detail = (err or out).strip().splitlines()
    text = " ".join(detail[-4:])[:600] or f"exit code {code}"
    if code == 127:
        return f"`{cli}` is not available on this computer ({text})"
    if AUTH_FAILURE.search(text):
        return (f"`{cli}` is not signed in to the forge ({text}). Ask the user to run `{cli} auth login` in a terminal "
                "(CarlEgid never signs in for them).")
    return f"`{cli} {' '.join(args[:3])}` failed: {text}"


class ForgeClient:
    """Base of the GitHub / GitLab clients: one repository, one CLI."""
    kind = ""
    cli_name = ""
    closing_keyword = "Fixes"
    pr_word = "PR"

    def __init__(self, repo: Path, cli_path: str, host: str = ""):
        self.repo = Path(repo)
        self.cli_path = cli_path
        self.host = host

    async def run(self, *args: str, stdin: str | None = None, ok_codes: tuple[int, ...] = (0,),
                  timeout_s: float = CLI_TIMEOUT_S) -> str:
        code, out, err = await run_cli([self.cli_path, *args], self.repo, timeout_s, stdin)
        if code not in ok_codes:
            raise ForgeError(failure_message(self.cli_name, list(args), code, out, err))
        return out

    async def run_json(self, *args: str, ok_codes: tuple[int, ...] = (0,), stdin: str | None = None) -> Any:
        out = await self.run(*args, ok_codes=ok_codes, stdin=stdin)
        data = parse_json(out)
        if data is None:
            raise ForgeError(f"`{self.cli_name} {' '.join(args[:3])}` returned no JSON: {out.strip()[:300]}")
        return data

    # The operations (implemented by the subclasses)
    async def issue(self, number: int) -> Issue: raise NotImplementedError
    async def pr_for_branch(self, branch: str) -> PullRequest | None: raise NotImplementedError
    async def pr_view(self, number: int) -> PullRequest: raise NotImplementedError
    async def pr_diff(self, number: int) -> str: raise NotImplementedError        # unified diff (review on demand)
    async def pr_create(self, title: str, body: str, base: str, head: str, draft: bool) -> PullRequest: raise NotImplementedError
    async def pr_edit(self, number: int, title: str | None, body: str | None) -> None: raise NotImplementedError
    async def pr_comment(self, number: int, body: str) -> str: raise NotImplementedError
    async def checks(self, number: int) -> list[Check]: raise NotImplementedError
    async def failed_log(self, check: Check) -> str: raise NotImplementedError
    async def review_threads(self, number: int) -> tuple[list[ReviewThread], list[dict]]: raise NotImplementedError
    async def reply_thread(self, number: int, thread: ReviewThread, body: str) -> None: raise NotImplementedError
    async def resolve_thread(self, number: int, thread: ReviewThread) -> None: raise NotImplementedError
    # head_sha: the merge is refused by the forge when the branch's head is no longer that commit (merge by policy)
    async def merge(self, number: int, method: str, head_sha: str = "") -> str: raise NotImplementedError
    async def pr_list_open(self, limit: int) -> list[PullRequest]: raise NotImplementedError   # forge watcher
    # one review with line comments ({path, line, body}, lines of the new side present in the diff); the forge
    # watcher calls it only after the user's explicit confirmation. Returns the review's link (or "")
    async def pr_review(self, number: int, body: str, comments: list[dict], commit_sha: str) -> str: raise NotImplementedError
    # Event polling (engine/integrations/forge/events.py: triggers and the @carlegid bot, no webhook): the signed-in
    # account, the issue / PR comments since an ISO time ({id, number, is_pr, author, body, url, created}), the open
    # PRs asking the account for a review, the CI runs of a branch ({id, state, sha, name, url}), the open issues
    # with a label
    async def current_login(self) -> str: raise NotImplementedError
    async def comments_since(self, since: str, limit: int) -> list[dict]: raise NotImplementedError
    async def review_requested(self, limit: int) -> list[PullRequest]: raise NotImplementedError
    async def branch_runs(self, branch: str, limit: int) -> list[dict]: raise NotImplementedError
    async def issues_labeled(self, label: str, limit: int) -> list[Issue]: raise NotImplementedError
    async def issue_comment(self, number: int, body: str) -> str: raise NotImplementedError    # the bot's reply (a click)
    # PC-8.15: the checks of one commit (the base branch's head: did a failing check already fail there?) and a draft
    # PR / MR marked ready for review (forge_pr action=ready, outward: it asks like every publishing action)
    async def commit_checks(self, sha: str) -> list[Check]: raise NotImplementedError
    async def pr_ready(self, number: int) -> None: raise NotImplementedError

    async def force_pushed(self, number: int) -> bool | None:
        """RG-6: whether the PR's branch was force-pushed (None = this forge cannot tell: a merge by policy asks)."""
        return None
