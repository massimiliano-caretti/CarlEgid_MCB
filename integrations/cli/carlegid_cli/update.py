"""
FEAT-2: `carlegid update [--check] [--yes]`: the engine folder brought up to date with the branch it follows, safely.

  --check   fetch, then say how many commits are new, which, and whether the requirements changed; nothing changes
  (none)    the same, then asks; --yes does not ask
The update itself, in a git checkout only (a packaged install updates with its package manager):
  - refused when tracked files have local changes, when the branch has commits of its own (it is never merged: only a
    fast-forward), when it follows no branch, or (update.require_signed in ~/.config/carlegid/cli.json) when the new
    head's signature does not verify (git verify-commit);
  - the engine stopped first when it runs, `git merge --ff-only`, then started again;
  - the packages are NEVER installed by it: when the requirements changed, the command that installs them is named
    (the Python environments may be shared with other programs, and an install is the owner's choice).

Exit codes: 0 up to date or updated (--check: 0 up to date, 10 an update is available), 1 refused or failed.
"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Callable, Mapping, TextIO

EXIT_OK, EXIT_ERROR, EXIT_AVAILABLE = 0, 1, 10
MAX_LISTED = 15
Runner = Callable[[list[str], Path], subprocess.CompletedProcess]


def add_parser(commands) -> None:
    update = commands.add_parser("update", help="bring the engine folder up to date with the branch it follows",
                                 description="Fetch the branch this engine folder follows and fast-forward to it "
                                             "(never a merge, never with local changes): the engine is stopped "
                                             "and started again; packages are never installed by it.")
    update.add_argument("--check", action="store_true", help="only say whether an update is available")
    update.add_argument("--yes", action="store_true", help="update without asking")


def _git(command: list[str], folder: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *command], cwd=str(folder), capture_output=True, text=True, timeout=120)


def facts(folder: Path, git: Runner = _git) -> dict:
    """The checkout's state after a fetch: {"error"} or branch, upstream, behind, ahead, dirty, incoming,
    requirements (the changed requirement files)."""
    if not (folder / ".git").exists():
        return {"error": "not a git checkout: a packaged install updates with its package manager "
                         "(brew upgrade carlegid, winget upgrade CarlEgid, a new container image)"}
    upstream = git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], folder)
    if upstream.returncode != 0:
        return {"error": "this branch follows no remote branch (git branch --set-upstream-to=...)"}
    upstream_name = upstream.stdout.strip()
    remote, _, branch = upstream_name.partition("/")
    fetched = git(["fetch", "--quiet", remote, branch], folder)
    if fetched.returncode != 0:
        return {"error": f"git fetch {remote} {branch} failed: {(fetched.stderr or '').strip()[:300]}"}

    def count(span: str) -> int:
        done = git(["rev-list", "--count", span], folder)
        return int(done.stdout.strip() or 0) if done.returncode == 0 else 0

    dirty = git(["status", "--porcelain", "--untracked-files=no"], folder).stdout.strip()
    incoming = git(["log", "--oneline", "--no-decorate", f"-{MAX_LISTED}", "HEAD..@{u}"], folder).stdout.splitlines()
    changed = git(["diff", "--name-only", "HEAD", "@{u}", "--", "requirements"], folder).stdout.split()
    current = git(["rev-parse", "--abbrev-ref", "HEAD"], folder).stdout.strip()
    return {"branch": current, "upstream": upstream_name, "behind": count("HEAD..@{u}"), "ahead": count("@{u}..HEAD"),
            "dirty": bool(dirty), "incoming": incoming, "requirements": changed}


def refusal(state: dict, require_signed: bool, folder: Path, git: Runner = _git) -> str:
    if state.get("error"):
        return state["error"]
    if state["dirty"]:
        return "tracked files have local changes: commit or stash them first (nothing is ever overwritten)"
    if state["ahead"]:
        return (f"{state['branch']} has {state['ahead']} commit(s) of its own that {state['upstream']} does not: "
                "the update only fast-forwards, it never merges")
    if require_signed:
        checked = git(["verify-commit", "@{u}"], folder)
        if checked.returncode != 0:
            return f"the new head of {state['upstream']} carries no signature that verifies (update.require_signed)"
    return ""


def describe(state: dict, stdout: TextIO) -> None:
    stdout.write(f"{state['branch']} follows {state['upstream']}: {state['behind']} new commit(s)\n")
    for line in state["incoming"]:
        stdout.write(f"  {line}\n")
    if state["behind"] > len(state["incoming"]):
        stdout.write(f"  ... and {state['behind'] - len(state['incoming'])} more\n")
    if state["requirements"]:
        stdout.write(f"The requirements changed ({', '.join(state['requirements'])}): after the update, install "
                     "them yourself in the engine's Python, e.g. scripts/install/install_engine.sh (never done "
                     "by the update)\n")


def _launcher(folder: Path) -> Callable[[str], int]:
    """The engine folder's own launchers (status quietly: 0 = the engine and the interface run)."""
    from carlegid_cli.launch import launcher_command

    def launch(command: str) -> int:
        quiet = subprocess.DEVNULL if command == "status" else None
        return subprocess.call(launcher_command(folder, command, []), cwd=str(folder), stdout=quiet, stderr=quiet)
    return launch


def cmd_update(args: argparse.Namespace, folder: Path, stdout: TextIO, stderr: TextIO, *, git: Runner = _git,
               launch: Callable[[str], int] | None = None, ask: Callable[[str], str] = input,
               config: Mapping | None = None) -> int:
    from carlegid_cli.client import load_cli_config

    settings = (config if config is not None else load_cli_config()).get("update") or {}
    state = facts(folder, git)
    if state.get("error"):
        stderr.write(f"error: {state['error']}\n")
        return EXIT_ERROR
    if not state["behind"]:
        stdout.write(f"Up to date: {state['branch']} is at {state['upstream']}\n")
        return EXIT_OK
    describe(state, stdout)
    if args.check:
        return EXIT_AVAILABLE
    why = refusal(state, bool(settings.get("require_signed")), folder, git)
    if why:
        stderr.write(f"error: not updated: {why}\n")
        return EXIT_ERROR
    if not args.yes and ask("Update now? The engine stops and starts again. [y/N] ").strip().lower() not in ("y", "yes"):
        stdout.write("Not updated\n")
        return EXIT_OK
    launch = launch or _launcher(folder)
    was_running = launch("status") == 0
    if was_running:
        launch("stop")
    merged = git(["merge", "--ff-only", "@{u}"], folder)
    if merged.returncode != 0:
        stderr.write(f"error: the fast-forward failed: {(merged.stderr or '').strip()[:300]}\n")
        if was_running:
            launch("start")
        return EXIT_ERROR
    stdout.write(f"Updated to {state['upstream']} ({state['behind']} commit(s))\n")
    if was_running:
        launch("start")
        stdout.write("The engine started again\n")
    return EXIT_OK


__all__ = ["add_parser", "cmd_update", "describe", "facts", "refusal"]
