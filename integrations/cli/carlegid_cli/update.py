"""
FEAT-2: `carlegid update [--check] [--yes]`: the engine folder brought up to date with the branch it follows, safely.

  --check          fetch, then say how many commits are new, which, whether the requirements changed and whether the
                   release signature verifies (or that it is not checked, while config/allowed_signers lists no
                   release key); nothing changes
  (none)           the same, then asks; --yes does not ask
  --allow-unsigned the way out of the release signature check, for one update the owner trusts
The update itself, in a git checkout only (a packaged install updates with its package manager):
  - refused when tracked files have local changes, when the branch has commits of its own (it is never merged: only a
    fast-forward), when it follows no branch, when the engine folder's config/allowed_signers lists release keys
    (SEC-4, docs/UPDATES.md "Signed releases") and the new head is not signed by one of them (checked by the folder's
    own engine/app/release_signature.py), or (update.require_signed in ~/.config/carlegid/cli.json) when the new
    head's signature does not verify with git's own configuration (git verify-commit);
  - the exact commit that was checked is the one fast-forwarded to;
  - with CarlEgid running, the engine does it as Settings > Updates does (update_engine.py): safety backup, wait
    until nobody chats, restart, undone when the new version does not start;
  - otherwise (stopped, not reachable, --allow-unsigned) the folder is updated here: a stop refused because a chat or
    job runs refuses the update (the code never changes under a running engine), `git merge --ff-only`, start again,
    and back to the previous commit when the new version does not stay up;
  - the packages are NEVER installed by it: when the requirements changed, the command that installs them is named
    (the Python environments may be shared with other programs, and an install is the owner's choice).

Exit codes: 0 up to date or updated (--check: 0 up to date, 10 an update is available), 1 refused or failed.
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
from pathlib import Path
from typing import Callable, Mapping, TextIO

EXIT_OK, EXIT_ERROR, EXIT_AVAILABLE = 0, 1, 10
STOP_BUSY = 3                             # the launchers' answer when a chat or a job is running (engine/app/stop_guard.py)
MAX_LISTED = 15
# the line printed while config/allowed_signers lists no release key (as engine/app/release_signature.NOT_CHECKED: the
# CLI may serve an engine folder older than that constant)
NOT_CHECKED = ("Release signature: not checked (config/allowed_signers has no release key yet; docs/UPDATES.md, "
               "Signed releases)")
Runner = Callable[[list[str], Path], subprocess.CompletedProcess]


def add_parser(commands) -> None:
    update = commands.add_parser("update", help="bring the engine folder up to date with the branch it follows",
                                 description="Fetch the branch this engine folder follows and fast-forward to it "
                                             "(never a merge, never with local changes): the engine is stopped "
                                             "and started again; packages are never installed by it.")
    update.add_argument("--check", action="store_true", help="only say whether an update is available")
    update.add_argument("--yes", action="store_true", help="update without asking")
    update.add_argument("--allow-unsigned", action="store_true",
                        help="update even when the new version is not signed with a release key of "
                             "config/allowed_signers (only a version you trust)")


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
    target = git(["rev-parse", "@{u}"], folder).stdout.strip()
    return {"branch": current, "upstream": upstream_name, "behind": count("HEAD..@{u}"), "ahead": count("@{u}..HEAD"),
            "dirty": bool(dirty), "incoming": incoming, "requirements": changed, "target": target}


def _signature_checker(folder: Path):
    """The engine folder's own engine/app/release_signature.py (its trust: this copy, never the incoming one); None
    in an engine folder older than SEC-4."""
    path = folder / "engine" / "app" / "release_signature.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("carlegid_release_signature", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception:                                     # a broken file: the check below fails closed
        return None
    return module


def signature(state: dict, folder: Path) -> dict | None:
    """The release signature of the checked head (SEC-4), None while config/allowed_signers lists no key."""
    signers = folder / "config" / "allowed_signers"
    try:
        listed = any(line.strip() and not line.strip().startswith("#")
                     for line in signers.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeDecodeError):
        listed = False
    if not listed:
        return None
    checker = _signature_checker(folder)
    if checker is None:
        return {"required": True, "verified": False, "reason": "error", "fingerprint": "",
                "detail": "engine/app/release_signature.py of this engine folder could not be loaded"}
    return checker.verify(folder, state.get("target") or "@{u}")


def describe_signature(verdict: dict | None, stdout: TextIO) -> None:
    """The release signature in one line; None (no key listed): said as not checked, never silent."""
    if verdict is None:
        stdout.write(f"{NOT_CHECKED}\n")
        return
    if verdict.get("verified"):
        stdout.write(f"Release signature: verified ({verdict.get('principal')}, {verdict.get('fingerprint')})\n")
    else:
        detail = verdict.get("detail") or verdict.get("fingerprint") or ""
        stdout.write(f"Release signature: NOT verified ({verdict.get('reason')}{f': {detail}' if detail else ''})\n")


def refusal(state: dict, require_signed: bool, folder: Path, git: Runner = _git, verdict: dict | None = None,
            allow_unsigned: bool = False) -> str:
    if state.get("error"):
        return state["error"]
    if state["dirty"]:
        return "tracked files have local changes: commit or stash them first (nothing is ever overwritten)"
    if state["ahead"]:
        return (f"{state['branch']} has {state['ahead']} commit(s) of its own that {state['upstream']} does not: "
                "the update only fast-forwards, it never merges (when GitHub's history was rewritten, Settings > "
                "Updates follows it: docs/UPDATES.md, A rewritten history)")
    if allow_unsigned:
        return ""
    if verdict is not None and not verdict.get("verified"):
        reasons = {"unsigned": "carries no release signature",
                   "unknown_key": "is signed with a key that is not in config/allowed_signers "
                                  f"({verdict.get('fingerprint') or '-'})",
                   "error": f"could not be checked ({verdict.get('detail') or '-'}; it needs git 2.34+ and "
                            "ssh-keygen from OpenSSH 8.2+)"}
        reason = reasons.get(verdict.get("reason"),
                             f"has a signature that does not verify ({verdict.get('detail') or '-'})")
        return (f"the new head {str(state.get('target') or '')[:12]} of {state['upstream']} {reason}: not updated. "
                "Ask for a signed release (docs/UPDATES.md, Signed releases); if you trust this version: "
                "carlegid update --allow-unsigned")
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
               config: Mapping | None = None, client=None) -> int:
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
    verdict = signature(state, folder)
    describe_signature(verdict, stdout)
    if args.check:
        return EXIT_AVAILABLE
    allow_unsigned = bool(getattr(args, "allow_unsigned", False))
    why = refusal(state, bool(settings.get("require_signed")), folder, git, verdict=verdict,
                  allow_unsigned=allow_unsigned)
    if why:
        stderr.write(f"error: not updated: {why}\n")
        return EXIT_ERROR
    if allow_unsigned and verdict is not None and not verdict.get("verified"):
        stderr.write("warning: updating WITHOUT a verified release signature (--allow-unsigned)\n")
    if not args.yes and ask("Update now? The engine stops and starts again. [y/N] ").strip().lower() not in ("y", "yes"):
        stdout.write("Not updated\n")
        return EXIT_OK
    if launch is None:
        from carlegid_cli.update_engine import folder_client
        launch, client = _launcher(folder), client or folder_client(folder)
    was_running = launch("status") == 0
    previous = git(["rev-parse", "HEAD"], folder).stdout.strip()
    if was_running and client is not None and not allow_unsigned:      # the engine's own check wants the signature
        from carlegid_cli.update_engine import hand_over
        done = hand_over(client, previous, state.get("target") or "", stdout, stderr)
        if done is not None:
            return done
    # also when status says "not running": it says so with the engine up and only the interface down
    if launch("stop") == STOP_BUSY or (was_running and launch("status") == 0):
        stderr.write("error: not updated: CarlEgid did not stop (a chat or a job is running); nothing was changed. "
                     "Try again when it is free\n")
        return EXIT_ERROR
    merged = git(["merge", "--ff-only", state.get("target") or "@{u}"], folder)
    if merged.returncode != 0:
        stderr.write(f"error: the fast-forward failed: {(merged.stderr or '').strip()[:300]}\n")
        if was_running:
            launch("start")
        return EXIT_ERROR
    stdout.write(f"Updated to {state['upstream']} ({state['behind']} commit(s))\n")
    stdout.write(f"The commit before: {previous}\n")
    if not was_running:
        return EXIT_OK
    launch("start")
    if launch("status") == 0:
        stdout.write("The engine started again\n")
        return EXIT_OK
    launch("stop")
    back = git(["reset", "--keep", previous], folder)
    launch("start")
    stderr.write("error: the new version did not start: " + (
        f"back at {previous[:12]}, started again (see data/logs/engine.log)\n" if back.returncode == 0 else
        f"and going back failed too (git reset --keep {previous[:12]}: {(back.stderr or '').strip()[:300]})\n"))
    return EXIT_ERROR


__all__ = ["NOT_CHECKED", "add_parser", "cmd_update", "describe", "describe_signature", "facts", "refusal",
           "signature"]
