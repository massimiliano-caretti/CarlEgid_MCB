"""
What a remote agent task posts back to its thread (engine/integrations/channels/agent_tasks.py): the live progress,
the final report shortened for the channel, and the branch / pull-request link when the task changed code.

The pull-request link only OPENS the forge's "new pull request" form (GitHub compare, GitLab new merge request):
nothing is created, opening it stays the owner's click.
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

from engine.core import persons
from engine.core.i18n import localized, msg
from engine.integrations.channels.outbound import REPLICA_EDIT_EVERY_S, REPLICA_MAX_STEPS

logger = logging.getLogger(__name__)

GIT_TIMEOUT_S = 10
MAX_LISTED_FILES = 8


# --------------------------------------------------------------------------- #
# Live progress of a task
# --------------------------------------------------------------------------- #

class TaskProgress:
    """
    One status message edited while the task runs (channels with supports_edit), otherwise a short progress message
    at most every `every_s` seconds when new steps were taken (0 = none until the report).
    """

    def __init__(self, adapter: Any, address: Any, every_s: float, language: str | None = None, answerer: str = ""):
        self._adapter = adapter
        self._address = address
        self._every_s = every_s
        self._language = language
        self._steps: list[str] = []
        self._current = ""
        self._handle: Any = None
        self._sent = False
        self._last = time.monotonic()
        self._last_edit = 0.0
        self._posted_steps = 0
        self._started = time.monotonic()
        self._answerer = answerer or persons.name()          # who answers in the task's chat (CHS-2: its side)

    def _board(self, final: bool = False, ok: bool = True) -> str:
        seconds = int(time.monotonic() - self._started)
        head = (msg("✅ Done in {seconds} s", seconds=seconds) if final and ok
                else msg("❌ Stopped after {seconds} s", seconds=seconds) if final
                else msg("⏳ {assistant} is working…", assistant=self._answerer))
        hidden = len(self._steps) - REPLICA_MAX_STEPS
        lines = ([msg("… {count} earlier steps", count=hidden)] if hidden > 0 else []) + self._steps[-REPLICA_MAX_STEPS:]
        if self._current and not final:
            lines.append(self._current)
        return "\n".join(localized(line, self._language) for line in [head, *lines])

    def current(self, text: str) -> None:
        self._current = f"… {text}"[:200] if text else ""

    async def step(self, line: str) -> None:
        self._steps.append(line)
        self._current = ""
        try:
            if self._adapter.supports_edit:
                if time.monotonic() - self._last_edit < REPLICA_EDIT_EVERY_S and self._sent:
                    return
                self._last_edit = time.monotonic()
                if not self._sent:
                    self._handle, self._sent = await self._adapter.send_status(self._address, self._board()), True
                elif self._handle is not None:
                    await self._adapter.edit_status(self._address, self._handle, self._board())
            elif self._every_s and time.monotonic() - self._last >= self._every_s:
                self._last = time.monotonic()
                fresh = self._steps[self._posted_steps:][-REPLICA_MAX_STEPS:]
                self._posted_steps = len(self._steps)
                await self._adapter.send(self._address, "\n".join(
                    [localized(msg("⏳ Still working ({count} steps so far):", count=len(self._steps)), self._language),
                     *fresh]))
        except Exception as exc:                          # the progress never disturbs the task
            logger.debug("%s task: progress not posted: %s", self._adapter.label, exc)

    async def finish(self, ok: bool) -> None:
        if self._sent and self._handle is not None:
            try:
                await self._adapter.edit_status(self._address, self._handle, self._board(final=True, ok=ok))
            except Exception as exc:
                logger.debug("%s task: final status not shown: %s", self._adapter.label, exc)


# --------------------------------------------------------------------------- #
# The report
# --------------------------------------------------------------------------- #

def shorten_report(text: str, limit: int, title: str) -> str:
    """The report as is when it fits; else its first paragraphs under the limit and where the whole report is."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    note = "\n\n" + msg("… (shortened: the whole report is in CarlEgid, chat \"{title}\")", title=title)
    room = max(0, limit - len(note))
    kept = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{kept}\n\n{paragraph}" if kept else paragraph
        if len(candidate) > room:
            break
        kept = candidate
    if not kept:                                          # one very long paragraph: cut at a line or a word
        cut = text.rfind("\n", 0, room)
        cut = cut if cut > room // 2 else text.rfind(" ", 0, room)
        kept = text[:cut if cut > room // 2 else room].rstrip()
    if kept.count("```") % 2:                             # a code block cut open is closed again
        kept += "\n```"
    return kept + note


# --------------------------------------------------------------------------- #
# Code changes: the branch and the pull-request link
# --------------------------------------------------------------------------- #

def _git(folder: Path, *args: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                              check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git %s not run: %s", args[0], exc)
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def pull_request_link(remote: str, branch: str, base: str) -> str:
    """The forge's "new pull request" form for this branch (GitHub, GitLab); "" for an unknown host."""
    match = re.match(r"^(?:https://|ssh://git@|git@)([^/:]+)[/:](.+?)(?:\.git)?/?$", (remote or "").strip())
    if not match or not branch:
        return ""
    host, path = match.group(1).lower(), match.group(2)
    if host == "github.com":
        return f"https://github.com/{path}/compare/{quote(base)}...{quote(branch)}?expand=1"
    if "gitlab" in host:
        return (f"https://{host}/{path}/-/merge_requests/new?merge_request%5Bsource_branch%5D={quote(branch)}"
                f"&merge_request%5Btarget_branch%5D={quote(base)}")
    return ""


def change_summary(folder: Path | None) -> str:
    """
    What the task left in the project's git repository: the branch, the changed files and the link that opens the
    pull-request form ("" when there is no repository or nothing changed). Read-only git commands only.
    """
    if folder is None or not _git(folder, "rev-parse", "--is-inside-work-tree"):
        return ""
    branch = _git(folder, "rev-parse", "--abbrev-ref", "HEAD")
    changed = [line[3:] for line in _git(folder, "status", "--porcelain").splitlines() if len(line) > 3]
    base = (_git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").removeprefix("origin/")
            or ("main" if _git(folder, "rev-parse", "--verify", "--quiet", "main") else "master"))
    ahead = _git(folder, "rev-list", "--count", f"{base}..HEAD") if branch and branch != base else ""
    if not changed and not (ahead and ahead != "0"):
        return ""
    lines = [msg("Code changes are on branch {branch} in {folder}.", branch=branch or "?", folder=folder)]
    if changed:
        shown = ", ".join(changed[:MAX_LISTED_FILES]) + (" …" if len(changed) > MAX_LISTED_FILES else "")
        lines.append(msg("Not committed yet ({count} files): {files}", count=len(changed), files=shown))
    link = pull_request_link(_git(folder, "remote", "get-url", "origin"), branch, base) \
        if branch and branch != base and ahead and ahead != "0" else ""
    if link:
        lines.append(msg("Open the draft pull request yourself: {url}", url=link))
    else:
        lines.append(msg("Review the changes in CarlEgid; opening a pull request stays your decision."))
    return "\n".join(lines)
