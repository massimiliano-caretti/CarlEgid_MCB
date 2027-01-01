"""
The doctor's common blockers (launch report point 5): why a chat waits, why a tool was refused, why an update does
not install. Each row says in one plain line what happens and what to do (group "blockers", Settings > Health).

  gpu_busy_checks   the GPU taken: an image / video / music generation holding the GPU (GpuCoordinator.generation_busy),
                    a training run holding a preemptible lease (GpuCoordinator.background_holders), or other programs
                    holding most of the VRAM (nvidia-smi's compute apps, minus CarlEgid's own processes and its Ollama:
                    engine/llm/residency/contention.py). Named when known, never stopped
  denials_check     the tool calls refused in the last 24 hours (the audit log, outcome "denied", including the
                    refusals of the per-turn denial memory), counted per tool and per decision, with where the rules
                    are changed (Settings > Folder permissions, the chat's permission mode)
  update_check      the saved update check and the last update's state (engine/app/updates.py last_check,
                    engine/app/update_apply.py status; no network): a failed update with its reason, an available
                    version with what blocks it
  signature_check   the release signature: INFO while config/allowed_signers lists no release key (said, never a
                    warning by itself), OK when the updates are checked against a key

The row of the file watches used up (engine/maintenance/doctor_file_watches.py), the row of an earlier version's data and the accounts' folder row (engine/maintenance/doctor_legacy_data.py, group "system")
run with these quick checks.

The fourth blocker, a configured model that is not installed, is the "models" row of doctor.py: it names each missing
model with its role and the exact `ollama pull` (copied by the owner, never run here).

Read-only and quick: no model is asked, nothing is downloaded, stopped or changed.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage, EngineHealth, ModelAccess, SettingsView
from engine.maintenance.doctor import INFO, OK, WARN, check

GROUP = "blockers"
BUSY_SHARE = 0.5                 # other programs holding at least half of the VRAM: "most of it"
DENIAL_WINDOW_H = 24
MAX_NAMES = 5


def _top(counter: Counter) -> str:
    """"write_file 3, run_command 1" (the most frequent first, at most MAX_NAMES, then +N)."""
    shown = [f"{name} {count}" for name, count in counter.most_common(MAX_NAMES)]
    more = len(counter) - MAX_NAMES
    return ", ".join(shown) + (f", +{more}" if more > 0 else "")


# --------------------------------------------------------------------------- #
# GPU busy
# --------------------------------------------------------------------------- #

def _program_name(pid: int, name: str) -> str:
    """The program's name; "ComfyUI" for a ComfyUI that is not CarlEgid's own (its name is only "python")."""
    try:
        import psutil
        if "comfyui" in " ".join(psutil.Process(pid).cmdline()).lower():
            return "ComfyUI"
    except Exception:                                  # noqa: BLE001  (no psutil, process gone, no access)
        pass
    return os.path.basename(name) or "?"


async def gpu_programs() -> list[tuple[str, int, int]]:
    """(name, pid, MB) of the GPU programs that are not CarlEgid's nor its Ollama's; [] without nvidia-smi."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.llm.residency import contention

    text = await contention.run_command([nvidia_smi(), "--query-compute-apps=pid,process_name,used_memory",
                                         "--format=csv,noheader,nounits"])
    foreign = contention.foreign_programs(contention.parse_compute_apps(text), contention.own_pids())
    return [(_program_name(p.pid, p.name), p.pid, p.used_mb) for p in foreign]


async def gpu_busy_checks(services: ModelAccess) -> list[dict]:
    """One WARN row per cause holding the GPU now, or one OK row; [] without a GPU and with nothing holding it."""
    coordinator = getattr(services.ollama, "gpu", None)
    rows: list[dict] = []
    if coordinator is not None and getattr(coordinator, "generation_busy", False):
        rows.append(check("gpu_busy_generation", GROUP, WARN, msg("GPU busy"),
                          msg("An image, video or music generation holds the GPU now ({count} running or waiting): "
                              "the chats wait until it ends.", count=int(getattr(coordinator, "queued_generations", 1))),
                          msg("Wait for it to finish, or stop it from the page that started it")))
    holders = list(getattr(coordinator, "background_holders", None) or []) if coordinator is not None else []
    if holders:
        rows.append(check("gpu_busy_training", GROUP, WARN, msg("GPU busy"),
                          msg("A training run holds the GPU ({holders}): a chat pauses it when it needs the VRAM, so "
                              "its first answer waits for the run's checkpoint.", holders=", ".join(holders)),
                          msg("Wait for the run to end, or pause it from the Training page")))
    gpu = await services.memory_planner.gpu()          # the reading of the "GPU" row a moment ago (cached)
    if not gpu.available:
        return rows
    programs = await gpu_programs()
    used = sum(mb for _, _, mb in programs)
    listed = ", ".join(f"{name} (pid {pid}, {mb} MB)" for name, pid, mb in programs[:MAX_NAMES])
    if programs and gpu.total_mb and used >= gpu.total_mb * BUSY_SHARE:
        rows.append(check("gpu_busy_programs", GROUP, WARN, msg("GPU busy"),
                          msg("Other programs hold {used} MB of the {total} MB of video memory: {programs}. The chat "
                              "models then run partly on the processor, much slower.", used=used, total=gpu.total_mb,
                              programs=listed),
                          msg("Close the other program if you do not need it now (CarlEgid never stops it)")))
    if rows:
        return rows
    detail = msg("{free} MB of {total} MB of video memory free; other programs use {used} MB: {programs}",
                 free=gpu.free_mb, total=gpu.total_mb, used=used, programs=listed) if programs else \
        msg("{free} MB of {total} MB of video memory free; no generation, training run or other program holds the GPU",
            free=gpu.free_mb, total=gpu.total_mb)
    return [check("gpu_busy", GROUP, OK, msg("GPU busy"), detail)]


# --------------------------------------------------------------------------- #
# Permissions denied
# --------------------------------------------------------------------------- #

def denials_check(services: ConversationStorage, now: datetime | None = None) -> dict | None:
    """The tool calls refused in the last DENIAL_WINDOW_H hours, per tool and per decision (who or which rule)."""
    from engine.maintenance.audit_log import LEGACY_OUTCOMES, OUTCOME_DENIED
    from engine.security.permissions.denial_memory import AUDIT_LABEL

    database = getattr(services, "database", None)
    if database is None:
        return None
    outcomes = (OUTCOME_DENIED, *[old for old, new in LEGACY_OUTCOMES.items() if new == OUTCOME_DENIED])
    since = ((now or datetime.now(timezone.utc)) - timedelta(hours=DENIAL_WINDOW_H)).isoformat(timespec="seconds")
    try:
        rows = database.query(f"SELECT tool, decided_by FROM audit_log WHERE outcome IN ({', '.join('?' * len(outcomes))})"
                              " AND created_at >= ?", (*outcomes, since))
    except sqlite3.Error as exc:
        return check("permission_denials", GROUP, INFO, msg("Permissions denied"),
                     msg("Not checked: {error}", error=str(exc)[:120]))
    if not rows:
        return check("permission_denials", GROUP, OK, msg("Permissions denied"),
                     msg("No tool call refused in the last {hours} hours", hours=DENIAL_WINDOW_H))
    tools = Counter(str(row["tool"] or "?") for row in rows)
    deciders = Counter(str(row["decided_by"] or "user") for row in rows)
    repeated = deciders.get(AUDIT_LABEL, 0)
    detail = msg("{count} tool calls refused in the last {hours} hours: {tools}. Decided by: {deciders}.",
                 count=len(rows), hours=DENIAL_WINDOW_H, tools=_top(tools), deciders=_top(deciders))
    if repeated:
        detail = msg("{count} tool calls refused in the last {hours} hours: {tools}. Decided by: {deciders}. {repeated} "
                     "of them repeated a refusal given earlier in the same turn.", count=len(rows),
                     hours=DENIAL_WINDOW_H, tools=_top(tools), deciders=_top(deciders), repeated=repeated)
    return check("permission_denials", GROUP, WARN, msg("Permissions denied"), detail,
                 msg("To allow them, change the rules in Settings > Folder permissions or the chat's permission mode"))


# --------------------------------------------------------------------------- #
# Update blocked
# --------------------------------------------------------------------------- #

def _said_text(value) -> str:
    """The English text of an updates.said() dict (or of a plain string)."""
    return str(value.get("text") or "") if isinstance(value, dict) else str(value or "")


def update_check(services: SettingsView, root: Path | None = None) -> dict:
    """The last update and the saved check (no network): failed, blocked, available, never checked or fine."""
    from engine.app import update_apply, updates
    from engine.core import version

    data_dir = Path(services.settings.paths.data_dir)
    root = Path(root or updates.ROOT)
    applied = update_apply.status(data_dir)
    last = updates.last_check(data_dir)
    title, hint = msg("Update blocked"), msg("Open Settings > Updates")
    try:
        checked_at = float(last.get("checked_at") or 0)
    except (TypeError, ValueError):
        checked_at = 0.0
    failed = applied.get("state") in (update_apply.FAILED, update_apply.ROLLED_BACK, update_apply.GAVE_UP)
    fixed_since = last.get("state") == updates.UP_TO_DATE and checked_at > float(applied.get("requested_at") or 0)
    if failed and not fixed_since:
        return check("update_blocked", GROUP, WARN, title,
                     msg("The last update did not install ({state}): {reason}", state=applied["state"],
                         reason=_said_text(applied.get("error")) or "-"), hint)
    if not last:
        return check("update_blocked", GROUP, INFO, title,
                     msg("Not checked yet: Settings > Updates asks GitHub when you choose (nothing is asked here)"))
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(checked_at)) if checked_at else "-"
    if last.get("error"):
        return check("update_blocked", GROUP, INFO, title,
                     msg("The last check ({when}) did not finish: {error}", when=when, error=_said_text(last["error"])))
    current = version.current(root / "config" / "VERSION")
    if current and last.get("version") and last.get("version") != current:
        return check("update_blocked", GROUP, INFO, title,
                     msg("Last checked ({when}) before this version was installed: check again in Settings > Updates",
                         when=when))
    blockers = [_said_text(item) for item in last.get("blockers") or []]
    if blockers and last.get("state") in (updates.AVAILABLE, updates.DIVERGED):
        return check("update_blocked", GROUP, WARN, title,
                     msg("Version {version} is on GitHub but cannot be installed: {reasons}",
                         version=last.get("remote_version") or "?", reasons=" ".join(blockers)), hint)
    if last.get("state") == updates.AVAILABLE:
        return check("update_blocked", GROUP, INFO, title,
                     msg("Version {version} is available and nothing blocks it: install it from Settings > Updates",
                         version=last.get("remote_version") or "?"))
    return check("update_blocked", GROUP, OK, title, msg("Nothing blocks the updates (last checked {when})", when=when))


def signature_check(root: Path | None = None) -> dict:
    """INFO while config/allowed_signers lists no release key (never a warning by itself), else OK."""
    from engine.app import release_signature, updates

    root = Path(root or updates.ROOT)
    if not release_signature.required(root):
        return check("update_signature", GROUP, INFO, msg("Release signature"),
                     msg("Not checked: config/allowed_signers lists no release key yet, so updates are installed "
                         "without a signature check (docs/UPDATES.md, Signed releases)"))
    try:
        keys = len(release_signature.key_lines(release_signature.signers_path(root).read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError):
        keys = 0
    return check("update_signature", GROUP, OK, msg("Release signature"),
                 msg("Every update is checked against {count} release keys before it is installed", count=keys))


# --------------------------------------------------------------------------- #
# All of them
# --------------------------------------------------------------------------- #

def _quick_checks(services: EngineHealth) -> list[dict]:
    from engine.maintenance.doctor_file_watches import file_watches_check
    from engine.maintenance.doctor_legacy_data import accounts_folder_check, legacy_data_check

    found = [file_watches_check(), denials_check(services), update_check(services), signature_check(), legacy_data_check(services),
             accounts_folder_check(services)]           # an earlier version's data, the accounts' folder rename
    return [item for item in found if item is not None]


async def blocker_checks(services: EngineHealth) -> list[dict]:
    return [*await gpu_busy_checks(services), *await asyncio.to_thread(_quick_checks, services)]


__all__ = ["blocker_checks", "denials_check", "gpu_busy_checks", "signature_check", "update_check"]
