"""
PC-3.1 reduced (scripts/trials/trial_container_ab.py): the session container (sandbox.session_container) against
bubblewrap on the six Python tasks of eval/plans/pc3-session-container.yaml, with NO model: the commands an agent runs
on such a task are replayed through the engine's own sandbox path (sb.plan_for + sb.run_sandboxed, the real Podman
and the real bubblewrap), in each arm, on a fresh copy of the task's repository:

    1 the visible tests before the fix        python -m pytest -q          (tests)
    2 a script                                python -c "..."              (script)
    3 the reference solution copied in (the model's edit, made on the host as the edit tools do)
    4 the visible tests after the fix         python -m pytest -q          (tests)
    5 the task's hidden checks                python -m pytest -q hidden_checks   (tests: resolved when it passes)
    6 a shell line                            ls -la                       (shell)

Each (task, repetition) runs both arms back to back, the order alternating; a session = a new chat, so the container
arm pays its container's start in its first command (reported apart). Written to the trial's report: per command its
exit code, seconds and the sandbox that ran it. The verdict is the trial module's (adopt / keep_off).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
TASKS = ("01_invoice_rounding", "02_report_dates", "03_inventory_reservations", "04_library_late_fees",
         "05_agenda_tags", "11_failing_test_slug")
ARMS = ("bubblewrap", "container")


def _switch(services, arm: str, image: str) -> None:
    services.settings.sandbox.session_container = arm == "container"
    for key, value in {"sandbox": "task", "sandbox_backend": "bubblewrap", "sandbox_container_image": image,
                       "sandbox_container_engine": "podman"}.items():
        setattr(services.settings.agent, key, value)


def _context(services, project: Path):
    from engine.tools.framework.base import ToolContext

    conversation = services.conversations.create_conversation()

    async def ignore(event):
        pass

    return ToolContext(conversation_id=conversation["id"], model_name="trial", services=services, emit=ignore,
                       project_root=project, restricted=False, computer_access=True)


def _session(services, task: str, arm: str, folder: Path) -> list[dict]:
    from engine.sandbox import core as sb

    source = ROOT / "bench" / "suite_v2" / task
    project = folder / f"{task}-{arm}"
    shutil.copytree(source / "repo", project)
    context = _context(services, project)
    steps = [("tests", sb.PURPOSE_TESTS, [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]),
             ("script", sb.PURPOSE_SCRIPT, [sys.executable, "-c", "import sys; print(sys.version_info[:2])"]),
             ("fix", None, None),
             ("tests", sb.PURPOSE_TESTS, [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]),
             ("hidden", sb.PURPOSE_TESTS, [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                           "hidden_checks"]),
             ("shell", sb.PURPOSE_SHELL, "ls -la")]
    rows = []
    for name, purpose, command in steps:
        if purpose is None:
            shutil.copytree(source / "solution", project, dirs_exist_ok=True)
            shutil.copytree(source / "hidden", project / "hidden_checks")
            continue
        plan = sb.plan_for(context, purpose=purpose)
        plan.net_context = None                      # no deletion snapshot: the replay deletes nothing
        started = time.perf_counter()
        done = asyncio.run(sb.run_sandboxed(plan, command, project, 300, workspace=project, label=f"trial {name}"))
        rows.append({"step": name, "code": done.code, "seconds": round(time.perf_counter() - started, 3),
                     "mechanisms": list(plan.mechanisms), "output": (done.output or "")[-300:]})
    return rows


def test_session_container_against_bubblewrap(standin, services, tmp_path):
    from engine.sandbox.session.manager import MANAGER

    if not shutil.which("bwrap"):
        pytest.skip("bubblewrap is not installed: no baseline arm")
    repetitions = int(standin.get("repetitions") or 2)
    tasks = tuple(standin.get("tasks") or TASKS)             # a harness smoke may name fewer
    sessions = []
    try:
        for repetition in range(repetitions):
            for number, task in enumerate(tasks):
                order = ARMS if (number + repetition) % 2 == 0 else ARMS[::-1]
                for arm in order:
                    _switch(services, arm, standin["image"])
                    rows = _session(services, task, arm, tmp_path / f"r{repetition}")
                    MANAGER.close_all()                  # the session ends: its container goes
                    sessions.append({"task": task, "arm": arm, "repetition": repetition, "commands": rows})
    finally:
        MANAGER.close_all()
        Path(standin["report"]).write_text(json.dumps({"sessions": sessions, "image": standin["image"]}, indent=1),
                                           encoding="utf-8")
    assert len(sessions) == repetitions * len(tasks) * len(ARMS)
