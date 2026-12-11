"""
GitHub's history rewritten (docs/UPDATES.md, "A rewritten history"): after a one-off rewrite of main (files removed
from every commit, words replaced in contents and messages, the owner's e-mail changed; author names and dates
kept) every commit has a new
id, and an installed copy sees "diverged". This module tells such a rewrite from work of this copy's own, with no
network:

  rewrite(root, head, target)   {counterpart, replaced, behind, removed, removed_count} when target's history holds a
                                rewritten copy of EVERY commit head has and target has not (so following it loses
                                nothing of this copy); None otherwise (a fast-forward, or commits of this copy's own)
  follow(root, head, target)    keeps the old history reachable (SAFETY_REFS + the head's short id), then
                                `git reset --keep target` (it refuses when a tracked local change would be lost)

The rule. The commits only this copy has (`git log head --not target`) are matched one by one with the commits only
GitHub has (`git log target --not head`). A commit's counterpart is a GitHub commit
  - with the same author date (%at), author name (%an) and committer date (%ct), to the second: a rewrite keeps them,
    while an amend, a rebase or a cherry-pick changes the committer date (the e-mail is not compared: the owner's
    commits moved to the e-mail of his GitHub account, 2026-12-11);
  - that changes no file the local commit does not change (`--name-only`): a rewrite can only drop files from a
    commit (a file removed from history, a change that was only a replaced word), never add one;
  - used by no other local commit.
The subject is not required to be equal (a rewrite may replace words in it): among several candidates it chooses the
one with the same subject. The history counts as rewritten when the head has exactly one counterpart and every
other local-only commit has one too, among GitHub's commits up to the head's counterpart. One commit of this copy
without a counterpart (its own work, or a commit the rewrite dropped), or a history longer than MAX_COMPARED, and it
is not a rewrite: "diverged" stays, with its blockers. The update (engine/app/update_apply.py) reads the rule again
on the very commits it moves between.
"""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

from engine.app.updates import git

MAX_COMPARED = 50_000          # commits per side; more: not compared (diverged), never a slow or partial answer
MAX_REMOVED = 20
SAFETY_REFS = "refs/carlegid/before-rewrite/"
LOG_FORMAT = "--format=%x01%H%x00%at%x00%an%x00%ct%x00%s"
REWRITE_TIMEOUT_S = 60.0


class Commit(NamedTuple):
    sha: str
    key: tuple[str, str, str]          # author date, author name, committer date
    subject: str
    paths: frozenset[str]              # the files it changes (none for a merge)


def _commits(root: Path, *spec: str) -> list[Commit] | None:
    """The commits of `git log <spec>` with their files; None when git fails or there are more than MAX_COMPARED."""
    code, text = git(root, "log", f"--max-count={MAX_COMPARED + 1}", "--no-renames", "--name-only", LOG_FORMAT,
                     *spec, "--", timeout=REWRITE_TIMEOUT_S)
    if code != 0:
        return None
    found = []
    for block in text.split("\x01")[1:]:
        header, _, names = block.partition("\n")
        parts = header.split("\x00")
        if len(parts) != 5:
            return None
        sha, author_date, author, committer_date, subject = parts
        found.append(Commit(sha, (author_date, author.strip().lower(), committer_date), subject,
                            frozenset(name for name in names.splitlines() if name)))
    return found if len(found) <= MAX_COMPARED else None


def _by_key(commits: list[Commit]) -> dict[tuple[str, str, str], list[Commit]]:
    index: dict[tuple[str, str, str], list[Commit]] = {}
    for commit in commits:
        index.setdefault(commit.key, []).append(commit)
    return index


def _candidates(commit: Commit, remote: dict, used: set[str]) -> list[Commit]:
    """The GitHub commits (remote: _by_key) that can be this commit rewritten, the ones with its subject first."""
    found = [other for other in remote.get(commit.key, ()) if other.sha not in used and other.paths <= commit.paths]
    return sorted(found, key=lambda other: other.subject != commit.subject)


def rewrite(root: Path, head: str, target: str) -> dict | None:
    """When target's history is head's history rewritten (the rule of the module docstring): {counterpart (the
    head's rewritten commit), replaced (this copy's commits target holds rewritten), behind (target's commits after
    the counterpart), removed (the tracked files following it removes, at most MAX_REMOVED), removed_count}."""
    root = Path(root)
    local = _commits(root, head, "--not", target)
    if not local:                                  # head is in target's history: a fast-forward, not a rewrite
        return None
    remote = _commits(root, target, "--not", head)
    own = next((commit for commit in local if commit.sha == head), None)
    if not remote or own is None:
        return None
    candidates = _candidates(own, _by_key(remote), set())
    if len(candidates) > 1:                        # the same second twice: the subject must tell them apart
        candidates = [other for other in candidates if other.subject == own.subject]
    if len(candidates) != 1:
        return None
    counterpart = candidates[0].sha
    before = _by_key(_commits(root, counterpart, "--not", head) or [])   # target's history up to the counterpart
    used = {counterpart}
    for commit in local:
        if commit.sha == head:
            continue
        found = _candidates(commit, before, used)
        if not found:
            return None                            # a commit GitHub does not hold: this copy's own, never lost
        used.add(found[0].sha)
    code, count = git(root, "rev-list", "--count", f"{counterpart}..{target}")
    removed_code, removed = git(root, "diff", "--name-only", "--diff-filter=D", "--no-renames", head, target)
    if code != 0 or removed_code != 0:
        return None
    files = [name for name in removed.splitlines() if name]
    return {"counterpart": counterpart, "replaced": len(local), "behind": int(count or 0),
            "removed": files[:MAX_REMOVED], "removed_count": len(files)}


def safety_ref(head: str) -> str:
    return SAFETY_REFS + head[:12]


def follow(root: Path, head: str, target: str) -> tuple[int, str]:
    """Moves this copy from head (the old history) to target (the rewritten one): (0, the safety ref) or (code, why).
    The old history stays reachable under the safety ref, written first: nothing moves when it cannot be."""
    root, ref = Path(root), safety_ref(head)
    code, found = git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if code != 0 or found != head:
        # "" as the old value: a ref of that name pointing elsewhere is never moved (the call fails instead)
        code, text = git(root, "update-ref", "-m", "CarlEgid: the history before following GitHub's rewrite", ref,
                         head, "")
        if code != 0:
            return code, text
    code, text = git(root, "reset", "--keep", target, timeout=120.0)
    return (0, ref) if code == 0 else (code, text)


__all__ = ["MAX_COMPARED", "SAFETY_REFS", "follow", "rewrite", "safety_ref"]
