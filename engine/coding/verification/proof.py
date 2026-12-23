"""
CA-3: the proof of a coding turn, bound to the exact tree it was proven on.

The evidence of a turn is already gathered by the verification card (engine/agents/review/card.py): the test runs,
red -> green, regressions against the baseline, the checks, what was skipped. What it did not say is WHICH files
the checks ran on: anything run after the card (best-of-N, the expert review, the user's own edits, a later turn)
changed the tree without a trace. The proof block is that evidence in one structure, with the identity of the
tree, so a reader (the delivery report, the run API, the CLI, the SDK) can tell whether it still holds.

  tree_id(root)          "git:<sha1>" from HEAD, the diff of the work tree against it (binary, no external diff
                         driver, no textconv) and the untracked files' contents; "files:<sha1>" from the contents
                         without git (history.content_hash); "" when it cannot be told (too many files, an error).
                         About 60 ms on a 8,000-file repository with git, against 0.8 s for the content walk.
  build(card, session, root)   the proof: tree, verified_at, status, commands (command, exit code, passed /
                         failed, after the last edit), red_green (proven / ineffective / unproven), regressions,
                         pre_existing, unchecked (skipped steps, uncovered lines, unmet requirements, property checks
                         not run), properties (the request's property checks, LAB-3: held / failed / not checked)
  check(proof, root)     the proof with "state": current (the tree is the one proven), stale (it changed since),
                         unknown (no identity to compare)
  recheck(proof, root)   the same comparison when the proof is READ (the Run API, the IDE, the CLI, the SDK): the state
                         at delivery stays in "delivered_state", "state" is the tree now, "rechecked" marks it. A file
                         edited after the turn (by hand, by a partial accept, by a later turn) no longer inherits the
                         green of the delivered tree. The root comes from the run part "proof_root", never served.
  served_view(view)      the Run view with its proofs (view, report, state) rechecked and "proof_root" dropped, and
                         its "delivery" (delivery_state.of_turn: the state every client shows, PC-8.13)
  rerun_of(proof)        the checks to run again once the proof is stale ("rerun" of recheck): its test and check
                         commands and the red -> green tests (after a rebase, an edit by hand, a diff accepted in part)

A proof can also be bound to FILES instead of a whole tree (PC-8 A4: a project's team patch, a commit of a pull
request): bind({path: text}) keeps a digest per file, and files_state(binding, read) tells which of them no longer
hold the content the checks ran on, read from the folder (folder_reader) or from a commit (commit_reader).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from engine.core import foreign_dirs

logger = logging.getLogger(__name__)
GIT_TIMEOUT_S = 10.0
MAX_UNTRACKED = 2000
LARGE_FILE_BYTES = 5 * 1024 * 1024
MAX_COMMANDS = 12
MAX_ITEMS = 20
CURRENT, STALE, UNKNOWN = "current", "stale", "unknown"
RERUN_KINDS = ("test", "check", "lint", "typecheck", "build")


def _git(root: Path, *args: str) -> bytes | None:
    command = ["git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", "-C", str(root), *args]
    try:
        done = subprocess.run(command, capture_output=True, timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def _git_tree_id(root: Path) -> str:
    top = _git(root, "rev-parse", "--show-toplevel")
    head = _git(root, "rev-parse", "HEAD")
    if top is None or head is None or Path(top.decode().strip()).resolve() != root.resolve():
        return ""                               # not the top of a repository with a commit: the content walk
    diff = _git(root, "diff", "--binary", "--no-ext-diff", "--no-textconv", "HEAD")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if diff is None or untracked is None:
        return ""
    digest = hashlib.sha1(head + b"\0" + diff)
    names = sorted(foreign_dirs.outside_foreign(root, [name for name in untracked.decode("utf-8", "replace").split("\0")
                                                       if name]))             # never a foreign folder's files
    if len(names) > MAX_UNTRACKED:
        return ""
    for name in names:
        path = root / name
        try:
            stat = path.stat()
            if stat.st_size > LARGE_FILE_BYTES:
                fingerprint = f"size={stat.st_size},mtime={stat.st_mtime_ns}".encode()
            else:
                fingerprint = hashlib.sha1(path.read_bytes()).digest()
        except OSError:
            continue
        digest.update(name.encode() + b"\0" + fingerprint)
    return "git:" + digest.hexdigest()


def tree_id(root: Path | str | None) -> str:
    if not root:
        return ""
    root = Path(root)
    if not root.is_dir():
        return ""
    found = _git_tree_id(root) if (root / ".git").exists() else ""
    if found:
        return found
    from engine.coding.verification.history import content_hash
    try:
        digest = content_hash(root)
    except OSError:
        return ""
    return f"files:{digest}" if digest else ""


def _commands(session: Any) -> list[dict]:
    evidence = getattr(session, "evidence", None)
    if evidence is None:
        return []
    generation = getattr(session, "generation", 0)
    rows = []
    for record in evidence.runs(kind=None):
        if not record.command:
            continue
        rows.append({"command": record.command[:300], "kind": record.kind, "source": record.source,
                     "exit_code": record.exit_code, "passed": len(record.passed) or int(record.counts.get("passed", 0)),
                     "failed": len(record.failing()) or int(record.counts.get("failed", 0)),
                     "timed_out": record.timed_out, "in_copy": record.in_copy, "cached": record.cached,
                     "after_last_edit": record.edit_generation >= generation})
    return rows[-MAX_COMMANDS:]


def _red_green(card: dict, session: Any) -> dict:
    report = getattr(session, "last_report", None)
    proofs: dict[str, list] = {}
    for item in getattr(report, "proofs", None) or []:        # one {"effective", "ineffective", "unproven"} per run
        if isinstance(item, dict):
            for key in ("effective", "ineffective", "unproven"):
                proofs.setdefault(key, []).extend(item.get(key) or [])
    rows = card.get("red_green") or []
    return {"proven": [r["test"] for r in rows if r.get("status") == "proven"][:MAX_ITEMS] or
            list(proofs.get("effective") or [])[:MAX_ITEMS],
            "ineffective": [r["test"] for r in rows if r.get("status") == "ineffective"][:MAX_ITEMS] or
            list(proofs.get("ineffective") or [])[:MAX_ITEMS],
            "unproven": list(proofs.get("unproven") or [])[:MAX_ITEMS]}


def build(card: dict, session: Any, root: Path | str | None) -> dict:
    """The proof block of the turn (see the module docstring); pure reading plus the tree identity."""
    tests = card.get("tests") or {}
    unchecked = [str(row.get("text") or row.get("what") or "")[:200] for row in card.get("skipped") or []]
    unchecked += [f"lines no test ran: {span}" for span in (card.get("uncovered") or [])[:8]]
    unchecked += [f"requirement not met: {row.get('text', '')[:160]}" for row in card.get("requirements") or []
                  if row.get("status") == "unmet"]
    unchecked += [f"not checked: {row.get('text', '')[:160]}" for row in card.get("requirements") or []
                  if row.get("kind") == "property" and row.get("status") == "unchecked"]
    return {"tree": tree_id(root), "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": card.get("status", ""), "level": card.get("level", ""),
            "tests": {"ran": bool(tests.get("ran")), "after_last_change": bool(tests.get("after_last_change")),
                      "passed": tests.get("passed", 0), "failed": tests.get("failed", 0),
                      "full_suite": tests.get("full_suite", "")},
            "commands": _commands(session), "red_green": _red_green(card, session),
            "regressions": list(tests.get("regressions") or [])[:MAX_ITEMS],
            "pre_existing": list(tests.get("pre_existing") or [])[:MAX_ITEMS],
            "unchecked": [text for text in unchecked if text][:MAX_ITEMS], "properties": _properties(card),
            "state": CURRENT}


def _properties(card: dict) -> dict:
    """The request's property checks of the card (kind "property" rows): what held, failed, was not checked."""
    rows = [row for row in card.get("requirements") or [] if row.get("kind") == "property"]
    named = {status: [f"{row.get('text', '')[:160]} ({row.get('function', '')})" for row in rows
                      if row.get("status") == status][:MAX_ITEMS] for status in ("met", "unmet", "unchecked")}
    return {"held": named["met"], "failed": named["unmet"], "not_checked": named["unchecked"]}


def check(proof: dict, root: Path | str | None) -> dict:
    """The proof with its state now: current, stale (the tree changed after it) or unknown."""
    checked = dict(proof)
    before = proof.get("tree") or ""
    now = tree_id(root) if before else ""
    checked["state"] = UNKNOWN if not (before and now) else CURRENT if now == before else STALE
    checked["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return checked


def recheck(proof: dict | None, root: Path | str | None) -> dict | None:
    """The proof as it stands now (see the module docstring); no root (a run recorded before 0622) = unknown."""
    if not proof:
        return proof
    checked = dict(proof)
    checked["delivered_state"] = proof.get("delivered_state") or proof.get("state") or UNKNOWN
    before = proof.get("tree") or ""
    now = tree_id(root) if before and root and Path(root).is_dir() else ""
    checked["state"] = UNKNOWN if not (before and now) else CURRENT if now == before else STALE
    checked["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    checked["rechecked"] = True
    checked["rerun"] = rerun_of(proof) if checked["state"] == STALE else []
    return checked


def served_view(view: dict, conversation_id: str = "") -> dict:
    """The Run view with every copy of the proof rechecked once against the tree now (git: call it off the loop), and
    its "delivery" (delivery_state.py: the one state the web, VS Code and the terminal show)."""
    from engine.coding.verification import delivery_state

    state = dict(view.get("state") or {})
    root = state.pop("proof_root", None)
    proof = recheck(view.get("proof"), root)
    if proof and state.get("proof"):
        state["proof"] = proof
    report = view.get("report")
    if proof and isinstance(report, dict) and report.get("proof"):
        report = {**report, "proof": proof}
        if isinstance(state.get("report"), dict):
            state["report"] = report
    served = {**view, "state": state, "proof": proof, "report": report}
    return {**served, "delivery": delivery_state.of_turn({**served, "conversation_id": conversation_id})}


def rerun_of(proof: dict | None) -> list[str]:
    """The checks that must run again on a changed tree: the test and check commands that ran and the tests proven
    red -> green (each once, in order)."""
    if not proof:
        return []
    found = [str(row.get("command") or "") for row in proof.get("commands") or []
             if str(row.get("kind") or "test") in RERUN_KINDS]
    found += [f"red -> green: {test}" for test in (proof.get("red_green") or {}).get("proven") or []]
    properties = proof.get("properties") or {}
    found += [f"property check: {text}" for text in (properties.get("held") or []) + (properties.get("failed") or [])]
    return list(dict.fromkeys(item for item in found if item))[:MAX_ITEMS]


def _digest(data: bytes | None) -> str:
    return "" if data is None else hashlib.sha1(data).hexdigest()


def bind(files: dict[str, str | None]) -> dict[str, str]:
    """{path: sha1 of the text the checks ran on, "" = the file absent} (see the module docstring)."""
    return {str(path): _digest(None if text is None else text.encode("utf-8")) for path, text in files.items()}


def folder_reader(root: Path | str) -> Callable[[str], bytes | None]:
    """read(path): the bytes of root/path now, None when absent or unreadable."""
    base = Path(root)

    def read(path: str) -> bytes | None:
        try:
            return (base / path).read_bytes() if (base / path).is_file() else None
        except OSError:
            return None
    return read


def commit_reader(root: Path | str, commit: str) -> Callable[[str], bytes | None]:
    """read(path): the bytes of path at `commit` of the repository at root, None when absent there."""
    def read(path: str) -> bytes | None:
        return _git(Path(root), "cat-file", "blob", f"{commit}:{path}")
    return read


def files_state(binding: dict[str, str] | None, read: Callable[[str], bytes | None]) -> dict:
    """{"state": current | stale | unknown, "changed": [paths not holding the content the checks ran on]}."""
    if not binding:
        return {"state": UNKNOWN, "changed": []}
    changed = [path for path, digest in sorted(binding.items()) if _digest(read(path)) != digest]
    return {"state": STALE if changed else CURRENT, "changed": changed[:MAX_ITEMS * 2]}


async def attach_to_card(card: dict, session: Any, context: Any, loop: Any) -> None:
    """The coordinator's step: card["proof"] built off the event loop, and the run part "proof"; a failure leaves the
    card as it was (the proof is an extra)."""
    root = getattr(context, "project_root", None) or getattr(context, "code_root", None)
    try:
        card["proof"] = await asyncio.to_thread(build, card, session, root)
    except Exception as exc:
        logger.warning("Proof block not built: %s", exc, exc_info=True)
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None and card.get("proof"):
        recorder.set_part("proof", card["proof"])
        recorder.set_part("proof_root", str(root) if root else "")


__all__ = ["CURRENT", "STALE", "UNKNOWN", "attach_to_card", "bind", "build", "check", "commit_reader", "files_state",
           "folder_reader", "recheck", "rerun_of", "served_view", "tree_id"]
