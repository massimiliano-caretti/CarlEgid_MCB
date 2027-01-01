"""
The Python and JavaScript checks, run in CarlEgid's code sandbox: the same plan and runner as the agents' scripts
(engine/sandbox/core plan_for + run_sandboxed: the sandbox profile of the settings, network off, the resource
limits, the deletion guard), the owner's page chat as the context (training/page_bridge.py). The engine never runs a
check's code itself.

  python      the engine's own interpreter, isolated (-I, standard library), sandboxed/check_python.py
  javascript  Node.js found on this computer (`node`), sandboxed/check_js.cjs; without it a check_js is refused
              with the reason (nothing is installed)
Rows are checked in BATCHES: the checks of the rows in flight that reach the same block within BATCH_WAIT_S go to one
sandboxed process (at most BATCH_ITEMS rows), so a process start is paid once per batch, not once per row.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable

HELPERS = Path(__file__).with_name("sandboxed")
SCRIPTS = {"python": HELPERS / "check_python.py", "javascript": HELPERS / "check_js.cjs"}
MARKER = "CARLEGID_CHECK_RESULT "
BATCH_ITEMS = 64
BATCH_WAIT_S = 0.005
START_S = 20.0                            # the process start, on top of the rows' own time


class CheckUnavailable(Exception):
    """A check cannot run here (no Node.js, the sandbox refused, no answer): the run stops with the reason."""


def node_program() -> str | None:
    return shutil.which("node") or shutil.which("nodejs")


def unavailable(language: str) -> str:
    """"" when the language's checks can run on this computer, else why not."""
    if language == "javascript" and node_program() is None:
        return "check_js needs Node.js (the node program), not found on this computer: install Node.js to use it"
    return ""


# --------------------------------------------------------------------------- #
# One sandboxed process for a batch
# --------------------------------------------------------------------------- #

class SandboxRunner:
    def __init__(self, context: Callable[[], Awaitable[Any]], scratch: Path) -> None:
        self._context, self.scratch = context, scratch
        self.processes = 0

    def _argv(self, language: str, request: Path) -> tuple[list[str], list[Path]]:
        if language == "javascript":
            node = node_program()
            if node is None:
                raise CheckUnavailable(unavailable("javascript"))
            real = Path(node).resolve()
            return [str(real), str(SCRIPTS[language]), str(request)], [HELPERS, real.parent.parent]
        from engine.tools.code.python_session import python_prefix

        python = Path(sys.executable)
        return [str(python), "-I", str(SCRIPTS[language]), str(request)], [HELPERS, python_prefix(python)]

    async def run(self, language: str, code: str, items: list[dict], timeout_s: float) -> list[dict]:
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        self.scratch.mkdir(parents=True, exist_ok=True)
        request = self.scratch / f"check-{secrets.token_hex(6)}.json"
        request.write_text(json.dumps({"code": code, "items": items, "timeout_s": timeout_s}, ensure_ascii=False,
                                      default=str), encoding="utf-8")
        limit = START_S + timeout_s * len(items)
        try:
            argv, readable = self._argv(language, request)
            context = await self._context()
            plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, writable=[self.scratch],
                            cwd=self.scratch, network=False, include_project=False, timeout_s=limit)
            self.processes += 1
            done = await run_sandboxed(plan, argv, self.scratch, limit, workspace=context.workspace,
                                       label=f"data builder {language} check")
        finally:
            request.unlink(missing_ok=True)                 # the run's own request file
        return _answer(done.output, done.code, len(items))


def _answer(output: str, code: int, count: int) -> list[dict]:
    for line in reversed(output.splitlines()):
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER):])
            if "error" in found:
                return [{"ok": False, "reason": f"the check does not load: {found['error']}"}] * count
            return [{"ok": ok, "reason": reason} for ok, reason in found["results"]]
    raise CheckUnavailable(f"the sandboxed check gave no answer (exit {code}): {output.strip()[-400:]}")


# --------------------------------------------------------------------------- #
# Batching the rows in flight
# --------------------------------------------------------------------------- #

class CheckBatcher:
    def __init__(self, runner: SandboxRunner, max_items: int = BATCH_ITEMS, wait_s: float = BATCH_WAIT_S) -> None:
        self.runner, self.max_items, self.wait_s = runner, max_items, wait_s
        self._waiting: dict[tuple, list[tuple[dict, asyncio.Future]]] = {}
        self._timers: dict[tuple, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task] = set()

    async def check(self, language: str, code: str, timeout_s: float, value: Any, row: dict) -> dict:
        group = (language, code, timeout_s)
        future = asyncio.get_running_loop().create_future()
        self._waiting.setdefault(group, []).append(({"value": value, "row": row}, future))
        if len(self._waiting[group]) >= self.max_items:
            self._flush(group)
        elif group not in self._timers:
            self._timers[group] = asyncio.get_running_loop().call_later(self.wait_s, self._flush, group)
        return await future

    def _flush(self, group: tuple) -> None:
        timer = self._timers.pop(group, None)
        if timer is not None:
            timer.cancel()
        batch = self._waiting.pop(group, [])
        if batch:
            task = asyncio.ensure_future(self._run(group, batch))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _run(self, group: tuple, batch: list[tuple[dict, asyncio.Future]]) -> None:
        language, code, timeout_s = group
        try:
            results = await self.runner.run(language, code, [item for item, _ in batch], timeout_s)
        except BaseException as exc:                        # every row of the batch learns it
            for _, future in batch:
                if not future.done():
                    future.set_exception(exc if isinstance(exc, Exception) else CheckUnavailable(str(exc)))
            if not isinstance(exc, Exception):
                raise
            return
        for (_, future), result in zip(batch, results):
            if not future.done():
                future.set_result(result)
