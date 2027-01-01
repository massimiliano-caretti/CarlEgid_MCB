"""
How the social-science modules run a program (the agent's Python helper, Rscript, PSPP): always in CarlEgid's task
sandbox (engine/sandbox/core/), network off, the input files readable, the chat's working folder writable, a time
limit (socialscience.timeout_s). The result is parsed by the caller; nothing here interprets numbers.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import SettingsView


@dataclass
class ProgramRun:
    code: int
    output: str
    timed_out: bool = False
    note: str = ""


def settings_of(context):
    from engine.core.settings import SocialScienceSettings

    services: SettingsView = context.services
    return getattr(services.settings, "socialscience", None) or SocialScienceSettings()


def r_library_dirs() -> list[Path]:
    """The user's R package folders (the sandbox hides HOME: they are made readable)."""
    home = Path.home()
    candidates = [os.environ.get("R_LIBS_USER", ""), os.environ.get("R_LIBS", ""), str(home / "R"),
                  str(home / ".local" / "lib" / "R"), str(home / "Library" / "R")]
    seen: list[Path] = []
    for raw in candidates:
        for part in str(raw).split(os.pathsep):
            path = Path(os.path.expanduser(part)) if part else None
            if path and path.is_dir() and path not in seen:
                seen.append(path)
    return seen


async def run_program(context, argv: list[str], *, readable: list[Path], label: str, timeout_s: float | None = None,
                      cwd: Path | None = None) -> ProgramRun:
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    timeout = float(timeout_s or settings_of(context).timeout_s)
    workspace = context.workspace
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[p for p in readable if p], cwd=cwd or workspace,
                    network=False, include_project=False, timeout_s=timeout)
    await context.status(msg("Computing: {what}", what=label))
    run = await run_sandboxed(plan, argv, cwd or workspace, timeout, workspace=workspace, label=label)
    return ProgramRun(run.code, run.output or "", run.exit_reason == EXIT_TIMEOUT, run.note() or "")
