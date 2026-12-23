"""
What a review on demand looks at: the uncommitted changes, a branch, one commit, or a pull / merge request.

A ReviewTarget carries
  - the unified diff the reviewers read;
  - the changed files as {relative path: original content (None = new file)}: the security gate's input
    (engine/coding/verification/security/gate.py) and the yardstick of the finding re-check;
  - `files_root`: a folder where the REVIEWED version of the changed files can be read. It is the project itself when
    the reviewed code is what is on disk (uncommitted changes, or the branch / PR that is checked out); otherwise a
    temporary copy of the changed files at the reviewed commit (read with `git show`, nothing in the project is
    touched), removed by close();
  - `on_disk`: True when the reviewed code is the checked-out one. Only then can a finding be fixed in place (the fix
    goes through a normal chat turn: edits, permissions, restore points).

The git calls are the neutralised ones of review_on_demand.py (the repository's own config never runs a program).
Refs are validated (no option-looking names) and resolved to commits before use. A pull request is read through the
forge CLI (engine/integrations/forge: `gh` / `glab`, never installed by CarlEgid): when its head commit is in the
local repository it is reviewed like a branch, otherwise from the forge's diff alone (no files to re-check).
"""

from __future__ import annotations

import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.strategies.review_on_demand import ReviewOnDemandError, _git, working_tree_diff
from engine.core import foreign_dirs

WORKING_TREE, BRANCH, PULL_REQUEST, COMMIT = "working_tree", "branch", "pr", "commit"
KINDS = (WORKING_TREE, BRANCH, PULL_REQUEST, COMMIT)
REF_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@{}^~-]{0,199}$")
MAX_CHANGED_FILES = 60
MAX_FILE_BYTES = 400_000


@dataclass
class ReviewTarget:
    kind: str
    root: Path                                   # the project
    diff: str
    changes: dict[str, str | None] = field(default_factory=dict)
    files_root: Path | None = None               # where the reviewed version of the changed files is readable
    on_disk: bool = False
    label: str = ""                              # "uncommitted changes", "branch feature/x against main", "PR #12"
    ref: str = ""
    base: str = ""
    untrusted: bool = False                      # written by other people (a pull request): data, never instructions
    note: str = ""                               # what could not be done (e.g. the PR head is not fetched)
    _temporary: Path | None = None

    def close(self) -> None:
        """Removes the temporary copy of the reviewed files (CarlEgid's own folder, never a user folder)."""
        if self._temporary is not None:
            shutil.rmtree(self._temporary, ignore_errors=True)
            self._temporary = None


def _commit(root: Path, ref: str) -> str:
    """The commit a ref names, or "" when it does not exist. Option-looking or odd names are refused."""
    if not REF_OK.match(ref or "") or ".." in ref:
        raise ReviewOnDemandError(f"Not a valid branch or commit name: {ref!r}", 400)
    try:
        return _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    except ReviewOnDemandError:
        return ""


def _head(root: Path) -> str:
    return _commit(root, "HEAD")


def current_branch(root: Path) -> str:
    """The checked-out branch ("HEAD" when detached; "" outside a repository)."""
    try:
        return _git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
    except ReviewOnDemandError:
        return ""


def default_base(root: Path) -> str:
    """The branch a feature branch is compared with: origin's default branch, else main / master / trunk / develop."""
    try:
        symbolic = _git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD").strip()
    except ReviewOnDemandError:
        symbolic = ""
    candidates = [symbolic.removeprefix("refs/remotes/")] if symbolic else []
    candidates += ["main", "master", "trunk", "develop", "origin/main", "origin/master"]
    for candidate in candidates:
        if candidate and _commit(root, candidate):
            return candidate
    raise ReviewOnDemandError("No base branch found: give the branch to compare with", 400)


def _show(root: Path, commit: str, relative: str) -> str | None:
    """The text of a file at a commit (None: missing, binary or too big)."""
    try:
        text = _git(root, "show", f"{commit}:{relative}")
    except ReviewOnDemandError:
        return None
    if "\x00" in text[:8000] or "\ufffd" in text or len(text) > MAX_FILE_BYTES:   # undecodable too (review 2026-10-29)
        return None
    return text


def _name_status(root: Path, *args: str) -> list[tuple[str, str]]:
    """(status letter, path) of the changed files; renames give the new path."""
    rows = []
    for line in _git(root, "diff", "--name-status", "--no-renames", *args).splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0]:
            rows.append((parts[0][0], parts[-1]))
    return rows[:MAX_CHANGED_FILES]


def working_tree_target(root: Path, max_chars: int) -> ReviewTarget:
    diff = working_tree_diff(root, max_chars)
    head = _head(root)
    changes: dict[str, str | None] = {}
    if head:
        for status, relative in _name_status(root, "HEAD"):
            if status != "D":
                changes[relative] = None if status == "A" else _show(root, head, relative)
    listed = _git(root, "ls-files", "--others", "--exclude-standard").splitlines()
    untracked = foreign_dirs.outside_foreign(root, [line for line in listed if line.strip()])   # no foreign folder's
    for relative in untracked[:MAX_CHANGED_FILES]:
        changes.setdefault(relative, None)
    return ReviewTarget(WORKING_TREE, root, diff, changes, files_root=root, on_disk=True, label="uncommitted changes")


def _commits_target(root: Path, kind: str, head: str, base: str, max_chars: int, label: str, ref: str,
                    untrusted: bool = False) -> ReviewTarget:
    """The changes of `head` since it left `base` (three-dot diff: what a pull request would show)."""
    base_commit = _commit(root, base)
    if not base_commit:
        raise ReviewOnDemandError(f"Base branch not found: {base}", 404)
    try:
        merge_base = _git(root, "merge-base", base_commit, head).strip()
    except ReviewOnDemandError:
        merge_base = base_commit                              # unrelated histories: the plain two-point diff
    diff = _git(root, "diff", "--patch", "--no-color", merge_base, head)[:max_chars]
    on_disk = head == _head(root)
    target = ReviewTarget(kind, root, diff, label=label, ref=ref, base=base, on_disk=on_disk, untrusted=untrusted)
    current: dict[str, str] = {}
    for status, relative in _name_status(root, merge_base, head):
        if status == "D":
            continue
        target.changes[relative] = None if status == "A" else _show(root, merge_base, relative)
        if not on_disk:
            text = _show(root, head, relative)
            if text is not None:
                current[relative] = text
    if on_disk:
        target.files_root = root
    elif current:
        folder = Path(tempfile.mkdtemp(prefix="carlegid-review-"))
        for relative, text in current.items():
            path = (folder / relative).resolve()
            if folder.resolve() not in path.parents:
                continue                                      # a path that leaves the copy: never written
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        target.files_root = target._temporary = folder
    return target


def branch_target(root: Path, ref: str, base: str | None, max_chars: int) -> ReviewTarget:
    head = _commit(root, ref)
    if not head:
        raise ReviewOnDemandError(f"Branch not found: {ref}", 404)
    base = base or default_base(root)
    return _commits_target(root, BRANCH, head, base, max_chars, f"branch {ref} against {base}", ref)


def commit_target(root: Path, ref: str, max_chars: int) -> ReviewTarget:
    """One commit: its changes against its first parent."""
    head = _commit(root, ref)
    if not head:
        raise ReviewOnDemandError(f"Commit not found: {ref}", 404)
    parent = _commit(root, f"{head}^")
    if not parent:
        raise ReviewOnDemandError(f"The commit {head[:12]} has no parent to compare with", 400)
    return _commits_target(root, COMMIT, head, parent, max_chars, f"commit {head[:12]}", head[:12])


async def pr_target(root: Path, number: str, base: str | None, max_chars: int, forge_settings: dict | None) -> ReviewTarget:
    """A pull / merge request: like a branch when its head commit is local, else the forge's diff only."""
    import asyncio

    from engine.integrations.forge.base import ForgeError, ForgeUnavailable
    from engine.integrations.forge.detect import client_for

    text = str(number or "").strip().lstrip("#!")
    if not text.isdigit():
        raise ReviewOnDemandError(f"Not a pull request number: {number!r}", 400)
    settings = forge_settings or {}
    try:
        client = await asyncio.to_thread(client_for, root, settings, str(settings.get("remote") or "origin"))
        pr = await client.pr_view(int(text))
    except (ForgeUnavailable, ForgeError) as exc:
        raise ReviewOnDemandError(str(exc), 400) from exc
    label = f"{client.pr_word} #{text}" + (f" ({pr.title})" if pr.title else "")
    head = await asyncio.to_thread(_commit, root, pr.head_sha) if pr.head_sha else ""
    base = base or pr.base or ""
    if head and base and await asyncio.to_thread(_commit, root, base):
        return await asyncio.to_thread(_commits_target, root, PULL_REQUEST, head, base, max_chars, label, f"#{text}",
                                       True)
    try:
        diff = (await client.pr_diff(int(text)))[:max_chars]
    except ForgeError as exc:
        raise ReviewOnDemandError(str(exc), 400) from exc
    return ReviewTarget(PULL_REQUEST, root, diff, label=label, ref=f"#{text}", base=base, untrusted=True,
                        note="the head of the pull request is not in the local repository (fetch it to re-check the "
                             "findings in its files and to run the security tools)")


async def resolve_target(root: Path, kind: str | None, ref: str | None, base: str | None, max_chars: int,
                         forge_settings: dict | None = None) -> ReviewTarget:
    import asyncio

    kind = (kind or WORKING_TREE).strip().lower()
    if kind not in KINDS:
        raise ReviewOnDemandError(f"Unknown review target: {kind}", 400)
    if not (root / ".git").exists():
        raise ReviewOnDemandError("The project is not a git repository", 400)
    # the git subprocesses run in a thread, never on the event loop (review 2026-10-29)
    if kind == WORKING_TREE:
        return await asyncio.to_thread(working_tree_target, root, max_chars)
    if not ref:
        raise ReviewOnDemandError("Give the branch or the pull request to review", 400)
    if base:
        await asyncio.to_thread(_commit, root, base)          # validated before any use
    if kind == BRANCH:
        return await asyncio.to_thread(branch_target, root, ref, base, max_chars)
    if kind == COMMIT:
        return await asyncio.to_thread(commit_target, root, ref, max_chars)
    return await pr_target(root, ref, base, max_chars, forge_settings)
