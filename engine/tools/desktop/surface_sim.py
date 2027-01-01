"""
`carlegid desktop simulate` (DESK-14): the desktop commands run headless, for scripts and CI, on the in-memory fixture
app of the tests (demo.py: a search field, Send and Delete buttons, a status line, every action counted). It needs
nothing (no display, no screen capture, no engine, no model, no network) and runs in ITS OWN process: it points the
chat sessions at a fake desktop, so it is never imported by a running engine.

The REAL path, not a mock of it: surface.run() -> session.py, the gate, the modes, the journal (in a temporary folder
deleted afterwards). The chat is put in Simulazione: every acting step is planned, its target found and decided by the
gate, and NOTHING is sent: the report counts the inputs the app received (0, or the exit code is 1).

    python -m engine.tools.desktop.surface_sim [--json] [--steps FILE]

FILE: a JSON list of {"command": ..., "arguments": {...}} run in order after `start` (default: STEPS below).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

CHAT = "desktop-simulation"
STEPS = [
    {"command": "observe", "arguments": {}},
    {"command": "locate", "arguments": {"label": "Search"}},
    {"command": "act", "arguments": {"action": "click", "label": "Search"}},
    {"command": "act", "arguments": {"action": "type", "text": "invoice"}},
    {"command": "act", "arguments": {"action": "click", "label": "Send"}},
    {"command": "act", "arguments": {"action": "click", "label": "Delete"}},
    {"command": "annotate", "arguments": {"label": "Send", "note": "the button that sends"}},
    {"command": "verify", "arguments": {"label": "Ready"}},
    {"command": "status", "arguments": {}},
    {"command": "history", "arguments": {"limit": 20}},
]


def fixture_resolver(app, reader=None):
    """demo.py's resolver over the fixture app (or `reader` over it), whose label lookups also know the window's place
    (demo's own resolver names it only for a point), so a click by label has a centre as on a real display."""
    from engine.tools.desktop import demo, targets

    base = demo._resolver(reader or demo.FixtureReader(app))

    class FixtureResolver(targets.Resolver):
        def _x11_for(self, window: dict):
            found = self._x11("focused_window")
            return found if found is not None and found.title == window.get("title") else None
    resolver = FixtureResolver(base.reader, window_at=base._window_at, focused=base._focused, origin=base._origin,
                               sources=base.sources)
    return resolver


def _settings(folder: Path):
    section = SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0, confirm_seconds=5, watchdog_s=0,
                              double_escape=False, direct_control=False, gate_existing_tools=False, ask_per_app=True,
                              client_interface=False)
    return SimpleNamespace(desktop_agent=section, paths=SimpleNamespace(data_dir=folder, workspace_dir=folder),
                           agent=SimpleNamespace(max_tool_output_chars=12000))


def _short(answer: dict) -> dict:
    keep = ("status", "mode", "target", "verdict", "sent", "why", "evidence", "found", "next", "last_verdict")
    view = {key: answer[key] for key in keep if key in answer and answer[key] not in ("", None)}
    if answer.get("command") == "observe":
        view["elements"] = len(answer.get("elements") or [])
    if answer.get("command") == "history":
        view["lines"] = len(answer.get("lines") or [])
    return view


async def simulate(steps: list[dict] | None = None) -> dict:
    """Every step's short answer and the inputs the app received (must be 0: Simulazione sends nothing)."""
    from engine.tools.desktop import backends, chat_desktop, chat_mode, chat_store, demo, surface, targets
    from engine.tools.desktop import session as desk

    folder = Path(tempfile.mkdtemp(prefix="carlegid_desk_sim_"))
    app = demo.FixtureApp()
    resolver = fixture_resolver(app)
    inputs: list = []

    async def counted(*args, **_kwargs):
        inputs.append(args)
        return 0, ""
    saved = (targets.shared, chat_desktop.ENV, chat_desktop.executor_run, chat_desktop.executor_launch,
             backends.click, backends.type_text, backends.press_keys)
    targets.shared = lambda: resolver
    chat_desktop.ENV = {"DISPLAY": ":carlegid-simulation"}
    chat_desktop.executor_run = chat_desktop.executor_launch = counted
    backends.click = backends.type_text = backends.press_keys = counted
    settings, owner = _settings(folder), surface.Caller(surface.OWNER, "simulation")
    report: dict = {"needs": "nothing: no display, no screen capture, no engine, no model, no network",
                    "mode": "simulation", "steps": []}
    try:
        started = await surface.run(settings, CHAT, "start", {"mode": "simulation"}, owner)
        report["steps"].append({"command": "start", **_short(started)})
        for step in steps if steps is not None else STEPS:
            command = str(step.get("command") or "")
            try:
                answer = await surface.run(settings, CHAT, command, dict(step.get("arguments") or {}), owner)
                report["steps"].append({"command": command, **_short(answer)})
            except surface.Refused as exc:
                report["steps"].append({"command": command, "status": "refused", "why": exc.why})
        report["inputs_to_the_app"] = len(inputs) + app.inputs
        report["app"] = {"search": app.search, "sent": app.sent, "deleted": app.deleted}
    finally:
        desk.stop_all("simulation done")
        chat_mode.forget_all()
        chat_store.forget_all()
        chat_desktop.forget(CHAT)
        surface.forget()
        (targets.shared, chat_desktop.ENV, chat_desktop.executor_run, chat_desktop.executor_launch,
         backends.click, backends.type_text, backends.press_keys) = saved
        shutil.rmtree(folder, ignore_errors=True)
    report["ok"] = report.get("inputs_to_the_app") == 0
    return report


def render(report: dict) -> str:
    lines = [f"Desktop simulation (Simulazione; needs {report['needs'].split(': ', 1)[1]})"]
    for step in report["steps"]:
        detail = ", ".join(f"{key}={value}" for key, value in step.items() if key not in ("command", "status"))
        lines.append(f"  {step['command']:<9} {step.get('status', '')}" + (f"  ({detail})" if detail else ""))
    lines.append(f"Inputs sent to the app: {report.get('inputs_to_the_app')}"
                 + ("  OK" if report.get("ok") else "  UNEXPECTED: the simulation must send nothing"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The desktop commands on the in-memory fixture app, in Simulazione.")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--steps", metavar="FILE", help="a JSON list of {command, arguments}")
    options = parser.parse_args(argv)
    steps = None
    if options.steps:
        try:
            steps = json.loads(Path(options.steps).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"error: the steps file cannot be read: {exc}", file=sys.stderr)
            return 1
        if not isinstance(steps, list):
            print("error: the steps file must hold a JSON list", file=sys.stderr)
            return 1
    report = asyncio.run(simulate(steps))
    print(json.dumps(report, indent=1) if options.json else render(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
