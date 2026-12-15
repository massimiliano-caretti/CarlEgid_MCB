"""
The deep review at night (TODO_LIST.md RG-7; agent.deep_review, off by default, read at start-up).

Each project of agent.deep_review_projects is reviewed by the review panel (review_panel.py) with the heavy effort and
the adversarial vote (engine/agents/review/adversarial.py: 7 verifiers a finding unless agent.review_verifiers sets N)
when all of these hold:
  - the local time is inside agent.deep_review_window (default 01:00-06:00; batch_jobs.in_window);
  - CarlEgid is idle (no chat turn for residency.idle_seconds) and no benchmark holds the quiet mode;
  - the shared GPU lock file (agent.deep_review_gpu_lock: the file benchmarks and trials take with flock) is free:
    taken without waiting and held for the whole review ("" = no lock file);
  - the project changed since its last deep review (a digest of the reviewed diff, data/deep_review/state.json).
Target: the checked-out branch against its base when that diff is not empty, else the uncommitted changes.
One project per tick (the scheduler's system job is single-flight). The result is kept in data/deep_review/ (the
panel's result as JSON, one file per project, replaced by the next review) and announced by one inbox item; nothing
is changed in the project and no code runs (the reviewers are not offered run_tests).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.core.service_views import ForgeReviews

logger = logging.getLogger(__name__)

TICK_INTERVAL_S = 900
FOLDER = "deep_review"
STATE_FILE = "state.json"
DEEP_EFFORT = "heavy"
MAX_PROJECTS = 20


# --------------------------------------------------------------------------- #
# When it may run
# --------------------------------------------------------------------------- #

def blocked_reason(services: ForgeReviews, now: datetime | None = None) -> str:
    """Why the deep review does not run now ("" = it may)."""
    from engine.assistant.scheduler.batch_jobs import in_window
    from engine.llm.residency import quiet

    agent = services.settings.agent
    if getattr(agent, "deep_review", False) is not True:
        return "off"
    if not list(getattr(agent, "deep_review_projects", None) or []):
        return "no projects"
    try:
        if not in_window(now or datetime.now(), str(getattr(agent, "deep_review_window", "") or "01:00-06:00")):
            return "outside the window"
    except ValueError:
        return "invalid window"
    if quiet.active():
        return "a benchmark holds the quiet mode"
    residency = getattr(services, "residency", None)
    if residency is not None and not residency.is_idle():
        return "CarlEgid is in use"
    return ""


def take_gpu_lock(path: str):
    """(True, handle) when the lock file was free and is now held (handle None: no lock file configured), (False,
    None) when someone else holds it. Never waits."""
    if not path:
        return True, None
    try:
        import fcntl
    except ImportError:                                   # no flock on this system: nothing to share it with
        return True, None
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = target.open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        handle.close()
        return False, None
    return True, handle


# --------------------------------------------------------------------------- #
# What it reviews and what it keeps
# --------------------------------------------------------------------------- #

def folder_of(services: ForgeReviews) -> Path:
    return Path(services.settings.paths.data_dir) / FOLDER


def load_state(folder: Path) -> dict:
    try:
        value = json.loads((folder / STATE_FILE).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_json(path: Path, value: Any) -> None:
    from engine.core.atomic_write import atomic_write

    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=1, default=str))


def result_name(root: Path) -> str:
    digest = hashlib.sha256(str(root).encode("utf-8")).hexdigest()[:10]
    return f"{re.sub(r'[^A-Za-z0-9._-]+', '_', root.name)[:40]}-{digest}.json"


async def choose_target(root: Path) -> tuple[str, str, str]:
    """(target kind, ref, digest of the diff): the branch against its base when that diff is not empty, else the
    uncommitted changes; digest "" = nothing to review."""
    from engine.coding.strategies.code_verifier import MAX_REVIEW_DIFF_CHARS
    from engine.coding.strategies.review_on_demand import ReviewOnDemandError
    from engine.coding.strategies.review_targets import BRANCH, WORKING_TREE, current_branch, resolve_target

    branch = await asyncio.to_thread(current_branch, root)
    candidates = ([(BRANCH, branch)] if branch and branch != "HEAD" else []) + [(WORKING_TREE, "")]
    for kind, ref in candidates:
        try:
            target = await resolve_target(root, kind, ref or None, None, MAX_REVIEW_DIFF_CHARS, {})
        except ReviewOnDemandError:
            continue                                      # no base branch, not a repository...: the next candidate
        try:
            if target.diff.strip():
                return kind, ref, hashlib.sha256(f"{kind}:{ref}\n{target.diff}".encode("utf-8")).hexdigest()[:16]
        finally:
            target.close()
    return WORKING_TREE, "", ""


def summary_line(result: dict) -> str:
    findings = result.get("findings") or []
    voted = result.get("adversarial") or {}
    high = sum(row.get("severity") == "high" for row in findings)
    text = f"{len(findings)} finding(s), {high} high; {len(result.get('dismissed') or [])} dismissed"
    if voted.get("voted"):
        text += f"; {voted['refuted']} of {voted['voted']} refuted by {voted['verifiers']} verifiers each"
    return text


async def review_project(services: ForgeReviews, root: Path, review: Callable | None = None) -> dict | None:
    """The deep review of one project when it changed since the last one; None when there was nothing new."""
    from engine.storage.media_accounts import owner_id

    folder = folder_of(services)
    state = load_state(folder)
    kind, ref, digest = await choose_target(root)
    if not digest or (state.get(str(root)) or {}).get("digest") == digest:
        return None
    if review is None:
        from engine.coding.strategies.review_panel import review_panel as review
    user_id = owner_id()
    result = await review(services, None, str(root), user_id, target_kind=kind, ref=ref or None,
                          hold_queue=True, allow_tests=False, effort=DEEP_EFFORT, adversarial=True)
    name = result_name(root)
    save_json(folder / name, {"project": str(root), "reviewed_at": utc_now_iso(), "digest": digest, "result": result})
    state[str(root)] = {"digest": digest, "reviewed_at": utc_now_iso(), "result": name}
    save_json(folder / STATE_FILE, state)
    from engine.assistant.scheduler.inbox import COMPLETED, FAILED, record
    record(services, user_id, msg("Deep review ready: {project}", project=root.name), "scheduled",
           COMPLETED if result.get("ran") else FAILED, detail=summary_line(result),
           payload={"deep_review": name})
    return result


async def tick(services: ForgeReviews, now: datetime | None = None, review: Callable | None = None) -> dict | None:
    """The scheduler's job: at most one project reviewed per tick, under the GPU lock. Never raises."""
    if blocked_reason(services, now):
        return None
    held, handle = take_gpu_lock(str(getattr(services.settings.agent, "deep_review_gpu_lock", "") or ""))
    if not held:
        logger.info("Deep review: the GPU lock is held by other work, next tick")
        return None
    try:
        for project in list(services.settings.agent.deep_review_projects)[:MAX_PROJECTS]:
            root = Path(str(project)).expanduser()
            if not (root / ".git").exists():
                continue
            try:
                result = await review_project(services, root.resolve(), review)
            except Exception as exc:                      # one project's failure never stops the others
                logger.warning("Deep review of %s failed: %s", root, exc)
                continue
            if result is not None:
                return result                             # one review per tick: the next one at the next tick
        return None
    finally:
        if handle is not None:
            handle.close()                                # closing the file releases the flock
