"""
CarlEgid's updates from its own GitHub repository (the owner, 2026-11-29; docs/UPDATES.md): Settings > Updates asks
GitHub what is new and, on a click, updates this copy (engine/app/update_apply.py does it). This module is the check:
it never changes a file of the project.

  check(data_dir, root)    `git fetch origin main`, then what the update brings and what blocks it; saved as the last
                           check (<data_dir>/run/update_check.json)
  last_check(data_dir)     the saved one ({} before the first), no network
  inspect(root, fetch)     the same without saving (fetch=False: the origin/main this copy already has)
  NoticeCheck(settings)    updates.notify (off by default, FEAT-2): check() in the background at most once a day
  notice(data_dir, ver)    what the interface's update notice shows, from the saved check (no network)

The answer: state (up_to_date | available | ahead | diverged | unavailable), version and remote_version, head and
remote_head, behind / ahead (commits), commits (the new ones, newest first), notes (CHANGELOG.md's sections newer than
this version: what is new and the "Action:" lines the owner must do), requirements (the requirement files the update
changes; the engine's new or changed requirements this environment does not satisfy), blockers (why it cannot be
applied now) and can_update. rewritten: true when GitHub's history was rewritten and this copy can follow it
(engine/app/updates_rewrite.py): state available, ahead 0, behind and commits counted from the head's rewritten
commit, rewrite {counterpart, replaced, removed, removed_count} and rewrite_note.

Only the remote `origin` pointing at a CarlEgid_MCB repository, only its branch `main`, only a fast-forward, or the
move onto GitHub's rewritten history when every commit of this copy is in it (docs/UPDATES.md, "A rewritten
history"): a local commit or change is never lost, the source repositories are never contacted.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

from engine.app import release_signature
from engine.core.i18n import msg

ROOT = Path(__file__).resolve().parents[2]
REMOTE, BRANCH = "origin", "main"
REPOSITORY = "CarlEgid_MCB"                     # the last part of origin's URL (.git optional)
CHECK_FILE = "update_check.json"
FETCH_TIMEOUT_S, GIT_TIMEOUT_S = 90.0, 20.0
MAX_COMMITS, MAX_NOTES, MAX_NOTE_LINES = 60, 30, 40
NOTICE_INTERVAL_S = 24 * 3600                   # updates.notify: GitHub asked at most once a day (looked at every
                                                # 15 minutes: engine/app/main.py UPDATE_NOTICE_TICK_S)
UP_TO_DATE, AVAILABLE, AHEAD, DIVERGED, UNAVAILABLE = "up_to_date", "available", "ahead", "diverged", "unavailable"
ENGINE_REQUIREMENTS = "requirements/engine.txt"   # the environment this engine runs in (the others: listed only)
NOTE_HEADING = re.compile(r"^## +(G:\d{3}\.\d{4})\b[\s\u2014\u2013-]*(.*)$")
# git never asks for a password here (a missing sign-in is an error, not a prompt that hangs the engine)
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_MERGE_AUTOEDIT": "no", "LC_ALL": "C"}


def git(root: Path, *args: str, timeout: float = GIT_TIMEOUT_S) -> tuple[int, str]:
    """(exit code, stdout or stderr) of one git command in root; (-1, reason) when git cannot run."""
    command = ["git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", "-c", "credential.interactive=never",
               "-C", str(root), *args]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              env={**os.environ, **GIT_ENV})
    except FileNotFoundError:
        return -1, "git is not installed"
    except subprocess.TimeoutExpired:
        return -1, f"git {args[0]} took longer than {int(timeout)} s"
    except OSError as exc:
        return -1, str(exc)
    return done.returncode, (done.stdout if done.returncode == 0 else (done.stderr or done.stdout)).strip()


def said(text) -> dict:
    """A msg() text as the answer carries it: {text (English), key (the template), params}; the page translates it."""
    return {"text": str(text), "key": getattr(text, "key", str(text)), "params": getattr(text, "params", {})}


def _out(root: Path, *args: str) -> str:
    code, text = git(root, *args)
    return text if code == 0 else ""


def check_path(data_dir: Path) -> Path:
    return Path(data_dir) / "run" / CHECK_FILE


# --------------------------------------------------------------------------- #
# What the update brings
# --------------------------------------------------------------------------- #

def notes(changelog: str, after: str) -> list[dict]:
    """CHANGELOG.md's sections of the versions newer than `after`, newest first: {version, title, lines, actions}."""
    from engine.core import version

    sections: list[dict] = []
    for line in changelog.splitlines():
        heading = NOTE_HEADING.match(line.strip())
        if heading:
            sections.append({"version": heading.group(1), "title": heading.group(2).strip(), "lines": [],
                             "actions": []})
        elif sections and line.strip().startswith(("-", "*")):
            text = line.strip()[1:].strip()
            if text.lower().startswith("action:"):
                sections[-1]["actions"].append(text[7:].strip())
            elif len(sections[-1]["lines"]) < MAX_NOTE_LINES:
                sections[-1]["lines"].append(text)
        elif sections and line.startswith("  ") and sections[-1]["lines"] and line.strip():
            sections[-1]["lines"][-1] += " " + line.strip()          # a bullet continued on the next line
    try:
        newer = [s for s in sections if not after or version.newer(s["version"], after)]
    except ValueError:
        newer = sections
    return sorted(newer, key=lambda s: version.parse(s["version"]), reverse=True)[:MAX_NOTES]


def _requirement_lines(text: str) -> set[str]:
    lines = set()
    for line in text.splitlines():
        line = line.split(" #")[0].strip()
        if line and not line.startswith(("#", "-")):
            lines.add(" ".join(line.split()))
    return lines


def unmet(requirements: list[str]) -> list[str]:
    """The requirements (PEP 508 lines) this Python environment does not satisfy."""
    from importlib import metadata

    from packaging.requirements import InvalidRequirement, Requirement

    missing = []
    for line in requirements:
        try:
            wanted = Requirement(line)
        except InvalidRequirement:
            continue
        if wanted.marker is not None and not wanted.marker.evaluate():
            continue
        try:
            installed = metadata.version(wanted.name)
        except metadata.PackageNotFoundError:
            missing.append(line)
            continue
        if wanted.specifier and not wanted.specifier.contains(installed, prereleases=True):
            missing.append(f"{line} (installed: {installed})")
    return missing


def requirements(root: Path, head: str, target: str) -> dict:
    """{changed: the requirement files the update changes, missing: the engine's new requirements not satisfied}."""
    changed = [name for name in _out(root, "diff", "--name-only", head, target, "--", "requirements/").splitlines()
               if name]
    missing: list[str] = []
    if ENGINE_REQUIREMENTS in changed:
        before = _requirement_lines(_out(root, "show", f"{head}:{ENGINE_REQUIREMENTS}"))
        after = _requirement_lines(_out(root, "show", f"{target}:{ENGINE_REQUIREMENTS}"))
        missing = unmet(sorted(after - before))
    return {"changed": changed, "missing": missing}


def _commits(root: Path, head: str, target: str) -> list[dict]:
    text = _out(root, "log", f"--max-count={MAX_COMMITS}", "--format=%H%x1f%s%x1f%cI", f"{head}..{target}")
    rows = []
    for line in text.splitlines():
        sha, subject, date = (line.split("\x1f") + ["", ""])[:3]
        rows.append({"sha": sha[:12], "subject": subject[:200], "date": date})
    return rows


# --------------------------------------------------------------------------- #
# What blocks it
# --------------------------------------------------------------------------- #

def _remote_problem(root: Path):
    url = _out(root, "remote", "get-url", REMOTE)
    if not url:
        return msg("This copy has no remote '{remote}': it was not installed with git clone from GitHub.",
                   remote=REMOTE)
    name = url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1].removesuffix(".git")
    if name != REPOSITORY or "://" not in url and "@" not in url:
        return msg("The remote '{remote}' ({url}) is not CarlEgid's GitHub repository {repository}.", remote=REMOTE,
                   url=url, repository=REPOSITORY)
    return ""


def _in_progress(root: Path):
    folder = Path(_out(root, "rev-parse", "--absolute-git-dir") or root / ".git")
    for name, what in (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
                       ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert")):
        if (folder / name).exists():
            return msg("A git {operation} is in progress in this copy: finish it or abort it first.", operation=what)
    return ""


def signature_problem(verdict: dict):
    """The blocker of a release signature that does not verify ("" when it verifies or is not required)."""
    if not verdict.get("required") or verdict.get("verified"):
        return ""
    commit, reason = str(verdict.get("commit") or "")[:12], verdict.get("reason")
    if reason == "unsigned":
        return msg("The new version on GitHub ({commit}) is not signed with CarlEgid's release key "
                   "(config/allowed_signers), so it is not installed. Ask for a signed release; if you trust this "
                   "version, update by hand with: carlegid update --allow-unsigned", commit=commit)
    if reason == "unknown_key":
        return msg("The new version on GitHub ({commit}) is signed with a key that is not in config/allowed_signers "
                   "({fingerprint}), so it is not installed. Ask for a signed release; if you trust this version, "
                   "update by hand with: carlegid update --allow-unsigned", commit=commit,
                   fingerprint=verdict.get("fingerprint") or "-")
    if reason == "error":
        return msg("The release signature of the new version ({commit}) could not be checked: {detail}. It needs git "
                   "2.34 or newer and ssh-keygen (OpenSSH 8.2 or newer). If you trust this version, update by hand "
                   "with: carlegid update --allow-unsigned", commit=commit, detail=verdict.get("detail") or "-")
    return msg("The release signature of the new version on GitHub ({commit}) does not verify: {detail}. It is not "
               "installed. If you trust this version, update by hand with: carlegid update --allow-unsigned",
               commit=commit, detail=verdict.get("detail") or "-")


def signature_note(root: Path | None = None) -> dict | None:
    """The non-blocking note shown while this copy's config/allowed_signers lists no release key (the signature is not
    checked: said, never silent); None once a key is listed. Blocks nothing (signature_problem does)."""
    if release_signature.required(Path(root or ROOT)):
        return None
    return said(msg("Release signature: not checked (config/allowed_signers has no release key yet; docs/UPDATES.md, "
                    "Signed releases)"))


def local_blockers(root: Path, target: str = "", signature: dict | None = None) -> list[dict]:
    """Why this copy cannot be fast-forwarded to target now (the local part: no network); with a target, its release
    signature too (signature: an already computed release_signature.verify(root, target))."""
    blockers = []
    branch = _out(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if not branch:
        blockers.append(msg("This copy is not on a branch (detached HEAD)."))
    else:
        upstream = _out(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
        if upstream != f"{REMOTE}/{BRANCH}":
            blockers.append(msg("The branch {branch} does not follow {wanted} (it follows: {upstream}).", branch=branch,
                                wanted=f"{REMOTE}/{BRANCH}", upstream=upstream or "-"))
    busy = _in_progress(root)
    if busy:
        blockers.append(busy)
    changed = [name for name in _out(root, "diff", "--name-only", "HEAD").splitlines() if name]   # staged or not
    if changed:
        shown = ", ".join(changed[:8]) + (f" (+{len(changed) - 8})" if len(changed) > 8 else "")
        blockers.append(msg("Files of CarlEgid changed on this computer: {files}. Commit them or put them aside first.",
                            files=shown))
    if target:
        added = _out(root, "diff", "--name-only", "--diff-filter=A", "HEAD", target).splitlines()
        clash = [name for name in added if name and (root / name).exists()]
        if clash:
            blockers.append(msg("The update adds files that already exist here, not tracked by git: {files}. Move "
                                "them away first.", files=", ".join(clash[:8])))
        unsigned = signature_problem(signature or release_signature.verify(root, target))
        if unsigned:
            blockers.append(unsigned)
    return [said(text) for text in blockers]


# --------------------------------------------------------------------------- #
# The check
# --------------------------------------------------------------------------- #

def inspect(root: Path | None = None, fetch: bool = True) -> dict:
    """What an update to origin/main would bring and what blocks it (see the module docstring); saves nothing."""
    from engine.core import version as carlegid_version

    root = Path(root or ROOT)
    answer: dict = {"state": UNAVAILABLE, "error": None, "version": carlegid_version.current(root / "config" / "VERSION"),
                    "remote_version": "", "head": "", "remote_head": "", "branch": "", "behind": 0, "ahead": 0,
                    "commits": [], "notes": [], "requirements": {"changed": [], "missing": []}, "blockers": [],
                    "can_update": False, "checked_at": time.time(), "repository": "", "rewritten": False,
                    "signature": {"required": False, "verified": False, "reason": "off"}}
    if not (root / ".git").exists():
        answer["error"] = said(msg("This copy of CarlEgid was not installed with git: install it again with git "
                                   "clone."))
        return answer
    problem = _remote_problem(root)
    if problem:
        answer["error"] = said(problem)
        return answer
    answer["repository"] = _out(root, "remote", "get-url", REMOTE)
    if fetch:
        code, text = git(root, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", REMOTE,
                         f"+refs/heads/{BRANCH}:refs/remotes/{REMOTE}/{BRANCH}", timeout=FETCH_TIMEOUT_S)
        if code != 0:
            reason = text.splitlines()[-1] if text else "-"
            sign_in = re.search(r"auth|credential|403|401|could not read Username|Repository not found", text, re.I)
            answer["error"] = said(msg("GitHub could not be read: {reason}. If this copy needs credentials (a clone "
                                       "over SSH, a private fork), sign in to GitHub on this computer (gh auth login).",
                                       reason=reason) if sign_in else
                                   msg("GitHub could not be read: {reason}.", reason=reason))
            return answer
    head = _out(root, "rev-parse", "HEAD")
    target = _out(root, "rev-parse", f"refs/remotes/{REMOTE}/{BRANCH}")
    if not head or not target:
        answer["error"] = said(msg("{branch} is not known yet: check again with the network on.",
                                   branch=f"{REMOTE}/{BRANCH}"))
        return answer
    counts = _out(root, "rev-list", "--left-right", "--count", f"HEAD...{target}").split()
    ahead, behind = (int(counts[0]), int(counts[1])) if len(counts) == 2 else (0, 0)
    remote_version = _out(root, "show", f"{target}:config/VERSION").strip()
    answer.update(head=head, remote_head=target, branch=_out(root, "symbolic-ref", "--quiet", "--short", "HEAD"),
                  behind=behind, ahead=ahead, remote_version=remote_version)
    if behind == 0:
        answer["state"] = AHEAD if ahead else UP_TO_DATE
        return answer
    rewritten = None
    if ahead:                                      # GitHub's history rewritten, and this copy has no commit of its own?
        from engine.app import updates_rewrite

        rewritten = updates_rewrite.rewrite(root, head, target)
    if rewritten:
        ahead = 0
        answer.update(ahead=0, behind=rewritten["behind"], rewritten=True, rewrite={key: rewritten[key] for key in (
            "counterpart", "replaced", "removed", "removed_count")},
            rewrite_note=said(msg("GitHub's history was rewritten (the same changes, with new commit ids). This copy "
                                  "has no commit of its own, so it can follow it; its old history stays saved here "
                                  "as {ref}.", ref=updates_rewrite.safety_ref(head))))
    answer["commits"] = _commits(root, rewritten["counterpart"] if rewritten else head, target)
    answer["notes"] = notes(_out(root, "show", f"{target}:CHANGELOG.md"), answer["version"])
    answer["requirements"] = requirements(root, head, target)
    if ahead:
        answer["state"] = DIVERGED
        answer["blockers"] = [said(msg("This copy has {ahead} commits that are not on GitHub, and GitHub has {behind} "
                                       "new ones: CarlEgid only moves forward to GitHub's version, it never merges.",
                                       ahead=ahead, behind=behind))]
        return answer
    answer["state"] = AVAILABLE
    answer["signature"] = release_signature.verify(root, target)
    blockers = local_blockers(root, target, signature=answer["signature"])
    missing = answer["requirements"]["missing"]
    if missing:
        blockers.append(said(msg("The update needs Python packages this environment does not have: {packages}. "
                                 "Install them first, then update.", packages="; ".join(missing))))
    answer["blockers"] = blockers
    answer["can_update"] = not blockers
    return answer


def check(data_dir: Path, root: Path | None = None) -> dict:
    """inspect() with the network, saved as the last check."""
    from engine.core.atomic_write import atomic_write

    answer = inspect(root)
    path = check_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(answer, indent=1))
    return answer


def last_check(data_dir: Path) -> dict:
    try:
        found = json.loads(check_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


# --------------------------------------------------------------------------- #
# The update notice (updates.notify, off by default: it contacts GitHub)
# --------------------------------------------------------------------------- #

def notify_on(settings) -> bool:
    return getattr(getattr(settings, "updates", None), "notify", False) is True


def notice_due(last: dict, now: float, interval_s: float = NOTICE_INTERVAL_S) -> bool:
    """The daily throttle: due when no check was saved yet or the last one (the button's or the notice's, answered
    or failed) is a day old. A check dated in the future (the clock moved back) is due too, once: it is saved again
    with the new time."""
    try:
        checked = float(last.get("checked_at"))
    except (TypeError, ValueError):
        return True
    return not 0 <= now - checked < interval_s


class NoticeCheck:
    """
    The background check of updates.notify, run by a system job of the engine (engine/app/main.py) every
    UPDATE_NOTICE_TICK_S: when on and due, the same check as the button (git fetch origin main, saved as the last check);
    never when the owner's WEB button blocks the Internet. A check that could not even be saved (a full disk) is not
    tried again for a day either: the attempt is remembered in memory.
    """

    def __init__(self, settings, clock=time.time, run=None):
        self.settings, self.clock, self.run = settings, clock, run or check
        self.attempted_at: float | None = None

    def due(self) -> bool:
        if not notify_on(self.settings):
            return False
        now = self.clock()
        if self.attempted_at is not None and 0 <= now - self.attempted_at < NOTICE_INTERVAL_S:
            return False
        return notice_due(last_check(self.settings.paths.data_dir), now)

    def run_if_due(self) -> bool:
        """Blocking (git): called in a worker thread. True when GitHub was asked."""
        if not self.due():
            return False
        from engine.core.platform import net_block

        if net_block.blocked_for(None):                  # the owner blocked the Internet for his CarlEgid
            return False
        self.attempted_at = self.clock()
        self.run(self.settings.paths.data_dir)
        return True


_notice_cache: dict = {}


def notice(data_dir: Path, current_version: str) -> dict | None:
    """What the interface's notice shows (GET /api/config, the owner with updates.notify on), from the saved check,
    no network: {version, head, behind} when GitHub had a newer version for THIS version, else None. The file is read
    again only when it changed."""
    path = check_path(data_dir)
    try:
        stat = path.stat()
    except OSError:
        return None
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if _notice_cache.get("key") != key:
        found = last_check(data_dir)
        _notice_cache.update(key=key, found={k: found.get(k) for k in ("state", "version", "remote_version",
                                                                         "remote_head", "behind")})
    found = _notice_cache["found"]
    if found.get("state") != AVAILABLE or found.get("version") != current_version or not found.get("remote_head"):
        return None
    return {"version": str(found.get("remote_version") or ""), "head": str(found["remote_head"]),
            "behind": int(found.get("behind") or 0)}


__all__ = ["AHEAD", "AVAILABLE", "DIVERGED", "UNAVAILABLE", "UP_TO_DATE", "NoticeCheck", "check", "inspect",
           "last_check", "local_blockers", "notes", "notice", "notice_due", "notify_on", "said",
           "signature_note", "signature_problem", "unmet"]
