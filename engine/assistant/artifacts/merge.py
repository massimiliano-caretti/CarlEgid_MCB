"""
Saves based on an older version (docs/ARTIFACTS.md §1 "Saves at the same time"): optimistic concurrency, never
last write wins. Every save says the version it was based on (base_version); when another save came first:

    record, merged_with = publish_merged(store, artifact_id, changes, base_version, force, publish)
        publish(changes, base) -> record     the store's publish of `changes` on version `base`
        merged_with                          the version the save was merged with (None: nothing to merge)

  base_version None   a legacy caller (an old page, a script): published as before, and logged
  force               the user chose "Keep mine": published as given on the current version
  base == current     nothing to merge
  an older base       per file: changed only by this save -> kept; changed only by the other one, or by both
                      alike -> the other one's kept; changed by both, as text -> merged line by line (merge3) when
                      the two changes touch different lines; anything else (the same lines, a binary file, a file
                      removed on one side) -> ArtifactConflict (HTTP 409) naming the files and lines: nothing is
                      published, the caller shows Keep mine / Take theirs / View both
A publish that loses the race between the merge and its commit is merged again (RACE_RETRIES).
"""

from __future__ import annotations

import difflib
import hashlib
import logging
from dataclasses import dataclass
from typing import Any, Callable

from engine.assistant.artifacts.store import ArtifactConflict, FileChange, is_text, not_found
from engine.core.i18n import msg

logger = logging.getLogger(__name__)

RACE_RETRIES = 3
MAX_CONFLICTS = 20


def _hunks(a: list[str], b: list[str]) -> list[tuple[int, int, list[str]]]:
    """(i1, i2, lines): a's lines i1:i2 replaced by `lines` in b, for every change."""
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return [(i1, i2, b[j1:j2]) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal"]


def _side(base: list[str], group: list[tuple], side: int, lo: int, hi: int) -> list[str]:
    """base[lo:hi] with the hunks of one side applied."""
    out, at = [], lo
    for i1, i2, lines, owner in group:
        if owner == side:
            out += base[at:i1] + lines
            at = i2
    return out + base[at:hi]


def merge3(base: str, mine: str, theirs: str) -> tuple[str | None, list[list[int]]]:
    """(the text with both changes, []) when they touch different lines of `base`; (None, [[first, last], ...]) the
    1-based lines of base both changed differently. Changes that touch (one ends where the other starts) conflict."""
    if mine == theirs or base == theirs:
        return mine, []
    if base == mine:
        return theirs, []
    o, a, b = base.splitlines(keepends=True), mine.splitlines(keepends=True), theirs.splitlines(keepends=True)
    hunks = sorted([(i1, i2, lines, 0) for i1, i2, lines in _hunks(o, a)] +
                   [(i1, i2, lines, 1) for i1, i2, lines in _hunks(o, b)], key=lambda hunk: (hunk[0], hunk[1]))
    out: list[str] = []
    conflicts: list[list[int]] = []
    at = index = 0
    while index < len(hunks):
        lo, hi = hunks[index][0], hunks[index][1]
        group = [hunks[index]]
        index += 1
        while index < len(hunks) and hunks[index][0] <= hi:
            hi = max(hi, hunks[index][1])
            group.append(hunks[index])
            index += 1
        out += o[at:lo]
        sides = {hunk[3] for hunk in group}
        mine_part, theirs_part = _side(o, group, 0, lo, hi), _side(o, group, 1, lo, hi)
        if len(sides) == 1 or mine_part == theirs_part:
            out += mine_part if 0 in sides else theirs_part
        else:
            conflicts.append([lo + 1, max(lo + 1, hi)])
        at = hi
    out += o[at:]
    return (None, conflicts) if conflicts else ("".join(out), [])


@dataclass
class Rebased:
    changes: list[FileChange]
    base: int | None                 # the version the changes now apply to (None: no check, legacy or forced)
    merged: int | None               # the version they were merged with


def _sha(entry: dict | None) -> str | None:
    return entry.get("sha256") if entry else None


def _text(store: Any, artifact_id: str, entry: dict) -> str | None:
    if not is_text(entry.get("type", "")):
        return None
    try:
        return store.read_blob(artifact_id, entry["sha256"], entry["size"]).decode("utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def rebase(store: Any, record: dict, changes: list[FileChange], base_version: int | None, force: bool = False,
           who: str = "") -> Rebased:
    """The changes of a save based on `base_version`, made to apply on the record's current version (module doc)."""
    current = int(record["current_version"])
    if base_version is None:
        logger.info("Artifact %s saved by %s without base_version: published on version %s as given (legacy "
                    "caller)", record["id"], who or "a caller", current)
        return Rebased(changes, None, None)
    base = int(base_version)
    if force:
        return Rebased(changes, None, None)
    if base == current:
        return Rebased(changes, current, None)
    if base < 1 or base > current:
        raise ArtifactConflict(msg("It changed meanwhile: version {version} is the current one", version=current),
                               current_version=current)
    old, now = store.manifest(record["id"], base), store.manifest(record["id"], current)
    kept, conflicts = [], []
    for change in changes:
        before, theirs = old.get(change.path), now.get(change.path)
        mine = hashlib.sha256(change.data).hexdigest() if change.data is not None else None
        if _sha(before) == _sha(theirs):
            kept.append(change)                      # nobody else changed this file
            continue
        if mine == _sha(theirs) or mine == _sha(before):
            continue                                 # the same result, or this save left it as it was: theirs stays
        texts = [_text(store, record["id"], entry) if entry else None for entry in (before, theirs)]
        merged, lines = (None, [])
        if change.data is not None and None not in texts:
            try:
                merged, lines = merge3(texts[0], change.data.decode("utf-8"), texts[1])
            except UnicodeDecodeError:
                merged = None
        if merged is None:
            conflicts.append({"path": change.path, "lines": lines})
            continue
        kept.append(FileChange(change.path, merged.encode("utf-8"), change.type))
    if conflicts:
        raise ArtifactConflict(msg("Your changes overlap the changes saved meanwhile in version {version}",
                                   version=current), current_version=current, base_version=base,
                               conflicts=conflicts[:MAX_CONFLICTS])
    logger.info("Artifact %s: a save based on version %s merged with version %s", record["id"], base, current)
    return Rebased(kept, current, current)


def publish_merged(store: Any, artifact_id: str, changes: list[FileChange], base_version: int | None, force: bool,
                   publish: Callable[[list[FileChange], int | None], dict], who: str = "") -> tuple[dict, int | None]:
    """(the new record, the version merged with or None): rebase, then publish; a lost race is merged again."""
    for attempt in range(RACE_RETRIES):
        record = store.get(artifact_id)
        if record is None:
            raise not_found()
        plan = rebase(store, record, changes, base_version, force, who)
        try:
            return publish(plan.changes, plan.base), plan.merged
        except ArtifactConflict:
            if plan.base is None or base_version is None or attempt == RACE_RETRIES - 1:
                raise
    raise AssertionError("unreachable")


__all__ = ["Rebased", "merge3", "publish_merged", "rebase"]
