"""
The same tests run on the code as it was before the turn and as it is now, for the delivery's evidence (PC-8.6 the
bug's reproduction, PC-8.7 the preserved behaviour of a refactor).

    run = await run_tests(session, ["tests/test_repro.py"], original=True)     # the old sources, the current tests
    run = await run_tests(session, ["test_repro.py"], extra={"test_repro.py": text})   # a test kept outside

`original=True` reuses the red/green copy of the verification session (session_final._original_copy: the changed
sources put back, the editable-install check); otherwise the tests run in the project, or, when `extra` files must be
written first (a reproduction test kept in the chat's scratch folder), in a copy of the project as it is now. Every
run goes through the session (its sandboxed executor, its time budget, its evidence log, source `source`); a run the
budget cannot pay for is "not run" with the reason, never a pass. Copies are removed after the run.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

FAILURE_CHARS = 600


@dataclass
class CopyRun:
    ran: bool = False
    ok: bool = False
    passed: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failure: str = ""                   # the essential failure text of the first failing test (or the run's output)
    not_run: str = ""                   # why it did not run
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _write(root: Path, extra: dict[str, str]) -> None:
    for relative, text in extra.items():
        target = (root / relative).resolve()
        if not target.is_relative_to(root.resolve()):
            continue                                 # "../x": never written outside the copy
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


async def _current_copy(session: Any, name: str) -> tuple[Path | None, str]:
    from engine.coding.verification.redgreen import WorktreeError, build_original_copy

    destination = Path(session.work_dir) / name
    try:
        await asyncio.to_thread(build_original_copy, Path(session.root), destination, {})
    except (WorktreeError, OSError) as exc:
        shutil.rmtree(destination, ignore_errors=True)
        return None, f"isolated copy not created: {exc}"
    return destination, ""


async def run_tests(session: Any, files: list[str], *, original: bool = False, extra: dict[str, str] | None = None,
                    source: str = "reproduction", phase: str = "final") -> CopyRun:
    """The test files run before (original) or after the turn's change; see the module docstring. Never raises."""
    if session is None or not getattr(session, "enabled", False):
        return CopyRun(not_run="the verification of coding turns is off")
    files = [f for f in dict.fromkeys(files) if f]
    if not files:
        return CopyRun(not_run="no test to run")
    copy: Path | None = None
    try:
        if original:
            copy, reason = await session._original_copy(session.turn_changes())
            if copy is None:
                return CopyRun(not_run=reason or "no isolated copy of the old code")
        elif extra:
            copy, reason = await _current_copy(session, f"{source}-current")
            if copy is None:
                return CopyRun(not_run=reason)
        if copy is not None and extra:
            await asyncio.to_thread(_write, copy, extra)
        ran = await session._run(phase, source, files=files, cwd=copy)
        if ran is None:
            framework = await session.framework()
            return CopyRun(not_run="no time left in the verification budget" if framework is not None
                           else "no test framework recognised in the project")
        record, outcome, _ = ran
        failing = [*record.failed, *record.errored]
        text = next((outcome.failures.get(test_id, "") for test_id in failing if outcome.failures.get(test_id)), "")
        executed = bool(record.executed)
        return CopyRun(ran=executed, ok=record.ok and executed, passed=list(record.passed), failed=failing,
                       skipped=list(record.skipped), failure=text[-FAILURE_CHARS:], timed_out=record.timed_out,
                       not_run="" if record.executed else "no test of the selection ran")
    except asyncio.CancelledError:
        raise
    except Exception as exc:                         # an extra: the delivery says it was not run, and why
        logger.warning("Tests not run in the copy: %s", exc, exc_info=True)
        return CopyRun(not_run=f"the run failed ({type(exc).__name__}: {exc})"[:300])
    finally:
        if copy is not None:
            shutil.rmtree(copy, ignore_errors=True)


__all__ = ["CopyRun", "run_tests"]
