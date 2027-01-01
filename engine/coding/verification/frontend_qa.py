"""
PC-8.14: a visual or frontend change is delivered with its behaviour shown: one relevant user path, its outcome, the
console errors, and screenshots before and after the change.

The app check (app_check/) already opens the app after a frontend change and reports what went wrong while the page
rendered. With agent.frontend_qa (off by default), at delivery (delivery_evidence.attach) when the turn changed a
frontend file of a web app the check recognises:

  1. the path    declared      CarlEgid.md front matter `verification: {app: {qa_path: [steps]}}`
                 derived       from the lines the turn added (a new button clicked, new ids and texts expected)
                 frontend_qa   when the derived path only opens the app, the Frontend QA role (engine/agents/roles/
                               builtin/frontend-qa.md, run_role) proposes the steps in its artefact ("steps"); its
                               words are never the outcome, the browser's run is
                 (app_check/user_path.py: open, click, type, press, expect_text, expect, wait)
  2. before      the app of the code as it was (the red/green copy: the changed files put back), started in the
                 sandbox, the path followed in the headless browser, a screenshot
  3. after       the same on the project as it is now
  proof["frontend_qa"] = {"source", "steps", "path", "url", "outcome": passed | failed | not_run, "not_run",
                          "before": side, "after": side}; side = {"ok", "not_run", "failure", "steps": [step + ok,
                          detail], "exceptions", "console_errors", "failed_requests", "title", "screenshot": file}

The browser is the one the app check finds on this computer: nothing is downloaded; no browser = "not_run" with
the reason. The time comes from the verification budget of the turn.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.coding.verification.app_check import user_path

logger = logging.getLogger(__name__)

ROLE = "frontend-qa"
MIN_SIDE_S = 20.0
BRIEF_GOAL = ("Choose the user path that shows this frontend change working: the steps a user takes in the app "
              "(open a page, click, type, press a key, the text or element that must appear). Do not start the app "
              "and do not change files: CarlEgid follows the path itself before and after the change. Put the steps "
              "in the frontend_qa artefact as \"steps\": [{{\"action\": \"open|click|type|press|expect_text|expect\", "
              "\"target\": \"CSS selector or path\", \"text\": \"...\"}}].\nChanged files: {files}\nRequest: {request}")

AppCheck = Callable[..., Awaitable[Any]]
RoleRun = Callable[[str, str, Any], Awaitable[str]]


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "frontend_qa", False))


def declared_path(root: Path) -> list[dict[str, str]]:
    try:
        from engine.coding.workspace.project_hooks import HOOKS_FILE, _front_matter
        notes = Path(root) / HOOKS_FILE
        front = _front_matter(notes.read_text(encoding="utf-8", errors="replace")[:20000]) if notes.is_file() else {}
    except Exception:
        return []
    section = front.get("verification") if isinstance(front, dict) else None
    app = section.get("app") if isinstance(section, dict) else None
    return user_path.normalize(app.get("qa_path")) if isinstance(app, dict) else []


async def role_path(context: Any, files: list[str], request_text: str, run: RoleRun | None = None) -> list[dict]:
    """The steps the Frontend QA role proposes ([] when it gives none or fails)."""
    from engine.agents.projects.handoff import TaskBrief
    from engine.agents.roles import runner

    root = Path(getattr(context, "project_root", "") or ".")
    brief = TaskBrief(task_id="frontend-qa-path", project_id=root.name, role=ROLE,
                      goal=BRIEF_GOAL.format(files=", ".join(files[:12]), request=(request_text or "")[:1000]),
                      files=[], success=["the steps of one user path that shows the change"])
    try:
        result = await runner.run_role(ROLE, brief, context, run=run)
    except asyncio.CancelledError:
        raise
    except Exception as exc:                          # the derived path stays
        logger.info("Frontend QA role gave no path: %s", exc)
        return []
    return user_path.normalize((result.artifact_json("frontend_qa") or {}).get("steps"))


def _side(result: Any, register: Callable[[Path], dict] | None) -> dict[str, Any]:
    page = getattr(result, "page", None)
    side = {"ok": False, "not_run": result.not_run, "failure": result.failure, "steps": [], "exceptions": [],
            "console_errors": [], "failed_requests": [], "title": "", "screenshot": None, "url": result.url}
    if page is not None:
        side.update({"steps": list(getattr(page, "steps", []) or []), "exceptions": page.exceptions,
                     "console_errors": page.console_errors, "failed_requests": page.failed_requests,
                     "title": page.title})
        if page.screenshot is not None and register is not None:
            try:
                side["screenshot"] = register(page.screenshot)
            except Exception as exc:
                logger.info("Screenshot not registered: %s", exc)
    side["ok"] = bool(page) and not result.failure and not result.not_run and not side["exceptions"] and all(
        step.get("ok") for step in side["steps"])
    return side


async def _observe(session: Any, root: Path, steps: list[dict], name: str, check: AppCheck) -> Any:
    shots = Path(getattr(session, "screenshot_dir", None) or Path(session.work_dir) / "app")
    shot = shots / f"frontend_qa_{name}_{time.strftime('%Y%m%d_%H%M%S')}.png"
    allowance = session.budget.allowance("final")
    started = time.monotonic()
    try:
        return await check(root, python=session.python, screenshot_path=shot, budget_s=allowance,
                           launcher=session.launcher, log_dir=Path(session.work_dir) / "app-logs", steps=steps)
    finally:
        session.budget.charge("final", time.monotonic() - started)


def _frontend_changes(session: Any) -> dict[str, tuple[str | None, str]]:
    from engine.coding.verification.app_check import is_frontend_file

    changes = session.turn_changes()
    found = {}
    for relative, original in {**changes.sources, **changes.others}.items():
        path = Path(session.root) / relative
        if is_frontend_file(relative) and path.is_file():
            found[relative] = (original, path.read_text(encoding="utf-8", errors="replace"))
    return found


async def run(session: Any, context: Any, request_text: str = "", *, check: AppCheck | None = None,
              role: RoleRun | None = None) -> dict | None:
    """proof["frontend_qa"] of a turn that changed frontend files (module docstring); None otherwise."""
    from engine.coding.verification.app_check import detect_app, run_app_check

    if session is None or not getattr(session, "enabled", False):
        return None
    changed = await asyncio.to_thread(_frontend_changes, session)
    if not changed:
        return None
    root = Path(session.root)
    data: dict[str, Any] = {"source": "", "steps": [], "path": "", "url": "", "outcome": "not_run", "not_run": "",
                            "before": {}, "after": {}}
    if await asyncio.to_thread(detect_app, root, session.python) is None:
        data["not_run"] = "no web app recognised in the project"
        return data
    steps, source = declared_path(root), "declared"
    if not steps:
        steps, source = user_path.derive(changed), "derived"
        if not user_path.interactive(steps):
            proposed = await role_path(context, list(changed), request_text, run=role)
            if proposed:
                steps, source = proposed, "frontend_qa"
    data.update(source=source, steps=steps, path=user_path.describe(steps))
    from engine.core.i18n import msg
    await session._status(msg("Verification: following a user path in the browser before and after the change"))
    check = check or run_app_check
    register = getattr(session, "register_file", None)
    if session.budget.allowance("final") < MIN_SIDE_S * 2:
        data["not_run"] = "no time left in the verification budget"
        return data
    copy, reason = await session._original_copy(session.turn_changes())
    try:
        if copy is None:
            data["before"] = {"ok": False, "not_run": reason or "no copy of the old code", "steps": []}
        else:
            data["before"] = _side(await _observe(session, copy, steps, "before", check), register)
    finally:
        if copy is not None:
            shutil.rmtree(copy, ignore_errors=True)
    after = await _observe(session, root, steps, "after", check)
    data["after"], data["url"] = _side(after, register), after.url
    if data["after"]["not_run"]:
        data["not_run"] = data["after"]["not_run"]
    else:
        data["outcome"] = "passed" if data["after"]["ok"] else "failed"
    return data


async def attach(proof: dict, session: Any, context: Any, loop: Any) -> None:
    """The delivery hook (delivery_evidence.attach): proof["frontend_qa"] when the setting is on."""
    if not enabled(getattr(getattr(context, "services", None), "settings", None)):
        return
    request = str(getattr(loop, "echo_request", "") or getattr(loop, "_request_text", "") or "")
    data = await run(session, context, request)
    if data is not None:
        proof["frontend_qa"] = data


__all__ = ["attach", "declared_path", "enabled", "role_path", "run"]
