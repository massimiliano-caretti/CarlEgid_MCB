"""
DESK-16: the desktop agent checks what the coding agent built. With desktop_agent.enabled and
desktop_agent.visual_handoff on (off by default) and a project that declares its window, the final verification of a
coding turn (session_checks._final_visual_check) hands the app to the desktop agent once its tests pass:

  1. the coding side starts the app (the verification's own launcher, the chat's sandbox in a turn)
  2. it hands over a VisualRequest (data: the window, the checks, the mode), never a handle or a callable
  3. the desktop side (engine/tools/desktop/visual_run.py) reads that window in simulation or background mode, read
     only, and answers with a VisualVerdict: each defect with its region and its description; frames stay in memory
  4. the coding side stops the app; each defect becomes a blocking finding, so the coding agent gets it as its task
     (the fix round of loop_hooks.turn_end_gate); after its next edit and its tests, the check runs again
  5. the item is DONE only when the tests pass AND the visual check passes (HandoffItem.done). A check that could not
     decide (no window, no frame, a covered window, a refused mode) keeps the item OPEN, reported, never a pass

The declaration, in the project's CarlEgid.md front matter:

    verification:
      visual:
        command: "python3 app.py"     # how the app starts ("" = it is already running)
        window: "Invoice form"         # its window's title, or a part of it
        mode: background               # simulation (default: desktop_agent.visual_handoff_mode) | background
        wait_s: 10                     # how long its window may take to appear
        checks:                        # none: every named control and text, visible and readable
          - visible: "Save"
          - readable: "Total due"
            min_contrast: 4.5

Privileges never grow (engine/tools/desktop/sides.py): the coding turn is the CODING side (no desktop input, no
desktop input tool), the check runs as the DESKTOP side (no command, no program through the engine's spawn, no tool
that runs commands or writes files). No model-facing tool and no tool schema changes: this is a step of the
verification, not something the model calls.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.coding.verification import findings as F
from engine.core.i18n import msg
from engine.tools.desktop import sides
from engine.tools.desktop import visual_check as vc

logger = logging.getLogger(__name__)

Port = Callable[[vc.VisualRequest], Awaitable[vc.VisualVerdict]]
MODES = (vc.SIMULATION, vc.BACKGROUND)
MAX_LOG_CHARS = 600


@dataclass(frozen=True)
class VisualSpec:
    command: str
    request: vc.VisualRequest


def declared(root: Path) -> VisualSpec | None:
    """The project's `verification: {visual: {...}}` (None when it declares no window)."""
    try:
        from engine.coding.workspace.project_hooks import HOOKS_FILE, _front_matter

        notes = Path(root) / HOOKS_FILE
        front = _front_matter(notes.read_text(encoding="utf-8", errors="replace")[:20000]) if notes.is_file() else {}
    except Exception:
        return None
    visual = ((front.get("verification") or {}) if isinstance(front.get("verification"), dict) else {}).get("visual")
    if not isinstance(visual, dict) or not str(visual.get("window") or "").strip():
        return None
    try:
        wait_s = max(0.0, min(60.0, float(visual.get("wait_s") or 10)))
    except (TypeError, ValueError):
        wait_s = 10.0
    mode = str(visual.get("mode") or "").strip().lower()
    request = vc.VisualRequest(window=str(visual["window"]).strip(), checks=vc.parse_checks(visual.get("checks")),
                               mode=mode, wait_s=wait_s)
    return VisualSpec(str(visual.get("command") or "").strip(), request)


def choose_mode(declared_mode: str, setting: str) -> str:
    """simulation or background, never anything else (direct and guide are not modes of a visual check)."""
    for mode in (declared_mode, setting):
        if mode in MODES:
            return mode
    return vc.SIMULATION


@dataclass
class HandoffItem:
    """The coding item behind the check: done only with both proofs."""
    task: str = ""
    tests_passed: bool | None = None
    verdict: vc.VisualVerdict | None = None
    rounds: int = 0
    history: list[dict] = field(default_factory=list)

    @property
    def done(self) -> bool:
        return self.tests_passed is True and self.verdict is not None and self.verdict.passed

    @property
    def status(self) -> str:
        return "done" if self.done else "open"

    def reasons(self) -> list[str]:
        """Why it is still open ([] when done)."""
        if self.done:
            return []
        if self.tests_passed is None:
            return ["no automatic tests ran: the tests cannot confirm it"]
        if self.tests_passed is not True:
            return ["the tests do not pass yet"]
        if self.verdict is None:
            return ["the visual check has not run"]
        return [self.verdict.why or f"{len(self.verdict.findings)} visual defect(s)"]


class VisualHandoff:
    def __init__(self, root: Path, spec: VisualSpec, port: Port, *, launcher=None, mode: str = vc.SIMULATION,
                 log_dir: Path | None = None, env: dict[str, str] | None = None,
                 clock: Callable[[], float] = time.perf_counter):
        self.root, self.spec, self.port = Path(root), spec, port
        self.launcher, self.env, self.clock = launcher, dict(env or {}), clock
        self.mode = choose_mode(spec.request.mode, mode)
        self.log_dir = Path(log_dir) if log_dir else None   # None: a temporary folder per round, removed after it
        self.item = HandoffItem(task=spec.request.task)
        self.last_ms: float = 0.0
        self._app_log = ""

    async def _start(self, folder: Path):
        if not self.spec.command:
            return None
        from engine.coding.verification.app_check.launch import launch_local

        launch = self.launcher or launch_local
        log = folder / f"visual_app_{int(time.time() * 1000)}.log"
        return await launch(self.spec.command, self.root, self.env, log)

    async def run(self, tests_passed: bool | None, task: str = "") -> vc.VisualVerdict | None:
        """One round: the check only after the tests pass (None: the project has no tests to wait for). Returns the
        verdict (None: it waited for the tests)."""
        self.item.tests_passed, self.item.rounds = tests_passed, self.item.rounds + 1
        self.item.task = task or self.item.task
        if tests_passed is False:
            self.item.verdict = None
            self.item.history.append({"round": self.item.rounds, "tests": False, "visual": "waiting"})
            return None
        started = self.clock()
        scratch = None if self.log_dir is not None else tempfile.mkdtemp(prefix="carlegid-visual-")
        with sides.as_side(sides.CODING):                 # the coding side starts the app: its own privilege
            try:
                app = await self._start(self.log_dir or Path(scratch))
            except BaseException:
                if scratch:
                    shutil.rmtree(scratch, ignore_errors=True)
                raise
        try:
            pid = getattr(getattr(app, "process", None), "pid", None)
            request = replace(self.spec.request, mode=self.mode, pid=pid, task=self.item.task[:200])
            verdict = await self.port(request)            # the desktop side: data in, data out
            # an app that ended before its window was read: its output tells the coding agent why
            self._app_log = app.log_text(MAX_LOG_CHARS) if app is not None and app.returncode is not None else ""
        finally:
            if app is not None:
                with sides.as_side(sides.CODING):
                    await app.stop()
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
        self.last_ms = round((self.clock() - started) * 1000, 1)
        self.item.verdict = verdict
        self.item.history.append({"round": self.item.rounds, "tests": True, "visual": verdict.status,
                                  "defects": len(verdict.findings), "ms": self.last_ms})
        return verdict

    def findings(self) -> list[F.Finding]:
        """Each defect a blocking finding (the coding agent's task); an undecided check a reported, open item."""
        verdict = self.item.verdict
        if verdict is None:                               # waiting for the tests: their own findings block
            return []
        if verdict.status == vc.DEFECTS:
            details = (verdict.for_model() + "\nThe automatic tests pass, but this is what the window shows. Fix "
                       "the code; after your tests pass the desktop agent checks the window again (the item is "
                       "done only when both pass).")
            return [F.Finding(F.APP_ERROR, msg("Visual defect found by the desktop agent: {what}",
                                               what=f"{finding.element}: {finding.description}"),
                              details=details if index == 0 else "", block=True)
                    for index, finding in enumerate(verdict.findings[:vc.MAX_FINDINGS])]
        if verdict.status in (vc.NOT_VERIFIED, vc.REFUSED):
            details = verdict.for_model() + (f"\nThe app's output: {self._app_log}" if self._app_log else "")
            return [F.Finding(F.NOT_RUN, msg("Visual check by the desktop agent not verified: {why}",
                                             why=verdict.why[:200]),
                              details=details + "\nThe item stays open: say so in your answer.", block=False)]
        return []


def attach(session: Any, settings: Any, context: Any = None, port: Port | None = None) -> VisualHandoff | None:
    """The handoff of a coding turn on a project that declares its window (None otherwise: nothing changes)."""
    spec = declared(session.root)
    if spec is None:
        return None
    if port is None:
        from engine.tools.desktop.visual_run import port as desktop_port

        port = desktop_port(settings)
    section = getattr(settings, "desktop_agent", None)
    handoff = VisualHandoff(session.root, spec, port, launcher=getattr(session, "launcher", None),
                            mode=str(getattr(section, "visual_handoff_mode", vc.SIMULATION) or vc.SIMULATION),
                            log_dir=Path(session.work_dir) / "visual-logs")
    session.visual_handoff = handoff
    if context is not None:
        try:
            context.agent_side = sides.CODING             # the coding turn's tools: no desktop input tool
        except (AttributeError, TypeError):
            logger.info("The coding turn's context cannot carry its side: the tool check uses the context variable")
    return handoff
