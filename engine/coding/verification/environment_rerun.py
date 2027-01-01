"""
PC-8.11: the same check run again in the same environment, from its record (environment_record.py).

  availability(record, settings)   the reasons the recorded environment is no longer the one of this computer
                                   ([] = available): the project folder, the sandbox kind (bubblewrap / container /
                                   session container / limits only), the container image (present, same id), the
                                   interpreter (path, version), the lock files (same hashes), the key packages, a
                                   remote (SSH) folder (run again from its chat, never from here). Read only.
  rerun(record, context)           the recorded commands, in order, through the verification's own sandboxed
                                   executor (loop_hooks.sandboxed_executor: the project and a fresh work folder
                                   writable, nothing else), their reports in <data>/verification/reruns/<id>; refused
                                   (EnvironmentChanged) with the reasons when the environment is not the same.
                                   Changed project files are not a refusal: the result says the files are not the
                                   ones of the record (the tree identity of proof.py).

Only the commands CarlEgid's verification chose and ran itself without a dialog are recorded (environment_record
RERUNNABLE_SOURCES); the route that calls rerun is the owner's, after a confirmation.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Any

from engine.coding.verification import environment_record as records
from engine.core.i18n import msg
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

RERUN_TIMEOUT_S = 900.0
MAX_OUTPUT_CHARS = 3000
MAX_PACKAGE_CHANGES = 4


class EnvironmentChanged(Exception):
    """The recorded environment is not available: the reasons, ready for the person."""

    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


def _sandbox_now(record: dict, settings: Any) -> dict[str, Any]:
    """What would isolate the re-run now, on the record's own terms (a session container is asked for as such)."""
    kind = (record.get("sandbox") or {}).get("kind")
    if kind == records.SESSION_CONTAINER:
        from engine.sandbox.core.container import engine_for, image_of
        from engine.sandbox.session import binding
        from engine.sandbox.session.declared import declaration
        from engine.sandbox.session.manager import MANAGER

        engine = engine_for(settings.agent) or ""
        image = declaration(Path(record["project"]), image_of(settings.agent), list).image
        if binding.enabled(settings) and engine and MANAGER.image_present(engine, image):
            return {"kind": records.SESSION_CONTAINER,
                    "container": {"image": image, "image_id": records._image_id(engine, image)}}
        return records.local_sandbox(settings)
    return records.local_sandbox(settings)


def _package_changes(before: dict, now: dict) -> list[str]:
    changes = []
    for language, items in (before or {}).items():
        current = set((now or {}).get(language) or [])
        changes += [item for item in items if item not in current]
    return changes


def availability(record: dict, settings: Any) -> list[str]:
    """The reasons the recorded environment is not this computer's any more ([] = the same, as far as recorded)."""
    sandbox = record.get("sandbox") or {}
    if sandbox.get("kind") == records.SSH_REMOTE:
        return [msg("This check ran on the remote folder {url}: run it again from its chat",
                    url=sandbox.get("url", ""))]
    project = Path(str(record.get("project") or ""))
    if not record.get("project") or not project.is_dir():
        return [msg("The project folder {path} no longer exists", path=str(project))]
    reasons: list[str] = []
    if not record.get("commands"):
        reasons.append(msg("No command of this check can be run again"))
    now = _sandbox_now(record, settings)
    if now.get("kind") != sandbox.get("kind") or now.get("kind") == "refused":
        reasons.append(msg("The check ran in the {before} sandbox; here it would now run in {now}",
                           before=sandbox.get("kind") or "?", now=now.get("kind") or "?"))
    before_image = sandbox.get("container") or {}
    now_image = now.get("container") or {}
    if before_image.get("image") and now.get("kind") == sandbox.get("kind"):
        if not now_image.get("image_id") or now_image.get("image") != before_image.get("image"):
            reasons.append(msg("The container image {image} is no longer on this computer",
                               image=before_image["image"]))
        elif before_image.get("image_id") and now_image["image_id"] != before_image["image_id"]:
            reasons.append(msg("The container image {image} changed since the check", image=before_image["image"]))
    runtime = records.runtime_facts(project) if record.get("python") or record.get("dependencies") else {}
    python, python_now = record.get("python") or {}, runtime.get("python") or {}
    if python.get("path") and (not Path(python["path"]).exists() or python_now.get("path") != python["path"]
                               or python_now.get("version") != python.get("version")):
        reasons.append(msg("The interpreter changed: {before} then, {now} now",
                           before=f"{python['path']} {python.get('version', '')}".strip(),
                           now=f"{python_now.get('path', '-')} {python_now.get('version', '')}".strip()))
    locks_now = records.lock_hashes(project)
    for name, digest in (record.get("lock_files") or {}).items():
        if locks_now.get(name) != digest:
            reasons.append(msg("{file} changed since the check", file=name))
    changed = _package_changes(record.get("dependencies") or {}, runtime.get("dependencies") or {})
    if changed and not any(locks_now.get(name) != digest for name, digest in (record.get("lock_files") or {}).items()):
        reasons.append(msg("Installed packages changed: {packages}", packages=", ".join(changed[:MAX_PACKAGE_CHANGES])))
    return reasons


def _work_folder(data_dir: Path, record_id: str) -> Path:
    folder = Path(data_dir) / "verification" / "reruns" / record_id
    shutil.rmtree(folder, ignore_errors=True)               # each re-run starts from an empty work folder
    folder.mkdir(parents=True, exist_ok=True)
    return folder


async def rerun(record: dict, context: Any) -> dict[str, Any]:
    """Runs the recorded commands again (EnvironmentChanged when the environment is not the same)."""
    from engine.coding.verification.loop_hooks import sandboxed_executor
    from engine.coding.verification.proof import tree_id
    from engine.coding.verification.run_counts import run_counts

    view: SettingsView = context.services
    settings = view.settings
    reasons = await asyncio.to_thread(availability, record, settings)
    if reasons:
        raise EnvironmentChanged(reasons)
    project = Path(record["project"])
    work = await asyncio.to_thread(_work_folder, Path(settings.paths.data_dir), str(record["id"]))
    execute = sandboxed_executor(context, [project, work])
    results, started = [], time.monotonic()
    for command in record.get("commands") or []:
        argv = [str(arg).replace(records.WORK_PLACEHOLDER, str(work)) for arg in command.get("argv") or []]
        if not argv:
            continue
        code, output = await execute(argv, project, RERUN_TIMEOUT_S, {})
        counts = run_counts(output)
        results.append({"command": command.get("command") or " ".join(argv), "exit_code": code,
                        "ok": code == 0,                   # pytest's 5 (no test ran) proves nothing: not a pass
                        "passed": int(counts.get("passed", 0)), "failed": int(counts.get("failed", 0)),
                        "errors": int(counts.get("errors", 0)), "output": output[-MAX_OUTPUT_CHARS:]})
    tree_now = await asyncio.to_thread(tree_id, project)
    same_files = bool(record.get("tree")) and tree_now == record.get("tree")
    return {"record_id": record["id"], "ok": bool(results) and all(r["ok"] for r in results), "results": results,
            "same_files": same_files, "seconds": round(time.monotonic() - started, 1),
            "environment": records.summary(record)}


__all__ = ["EnvironmentChanged", "availability", "rerun"]
