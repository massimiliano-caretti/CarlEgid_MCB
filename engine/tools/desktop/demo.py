"""
"See it work first" (DESK-01): a demo of the desktop agent that needs NOTHING (no microphone, no screen capture, no
network, no display, no model): a built-in fixture app held in memory, exposing its elements as an accessibility tree
would, driven through a real desktop session (session.py: the gate, the modes, the journal in a temporary folder
deleted afterwards). Three sessions:

  guide        points at the "Send" button: zero input
  simulation   plans "type a search, then press Send": the targets and the gate's verdict on each step shown, zero
               input (Send would need the owner's confirmation)
  background   types the search into the field through its accessibility text and reads it back: no pointer, no
               keyboard, no focus; the click on Send is not done (it needs the owner's confirmation, and nobody can
               give it in a demo)

    python -m engine.tools.desktop.demo [--json]

Imported on use only, never at start-up.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

from engine.tools.desktop import modes
from engine.tools.desktop.gate import DesktopAction

TITLE = "DESK demo fixture"              # never "CarlEgid": the gate refuses CarlEgid's own windows
APP = "desk-demo"


class FixtureApp:
    """A small app in memory: a search field, a Send and a Delete button, a status line."""

    def __init__(self):
        self.search = ""
        self.sent = 0
        self.deleted = 0
        self.inputs = 0                     # every action or text the agent sent to it
        self.nodes = [
            {"path": [0, 0, 0], "role": "panel", "name": "", "bounds": [0, 0, 400, 200]},
            {"path": [0, 0, 0, 0], "role": "text", "name": "Search", "bounds": [8, 8, 384, 30], "editable": True,
             "actions": ["activate"]},
            {"path": [0, 0, 0, 1], "role": "push button", "name": "Send", "bounds": [8, 50, 80, 30],
             "actions": ["click"]},
            {"path": [0, 0, 0, 2], "role": "push button", "name": "Delete", "bounds": [96, 50, 80, 30],
             "actions": ["click"]},
            {"path": [0, 0, 0, 3], "role": "label", "name": "Ready", "bounds": [8, 90, 384, 20]}]

    def node(self, path) -> dict | None:
        return next((node for node in self.nodes if node["path"] == list(path)), None)

    def record(self, node: dict) -> dict:
        states = ["showing", "visible", "sensitive", "enabled"] + (["editable", "focusable", "single-line"]
                                                                    if node.get("editable") else [])
        text = self.search if node["name"] == "Search" else ""
        return {**node, "states": states, "text": text, "chars": len(text), "actions": node.get("actions", []),
                "editable": bool(node.get("editable"))}


class FixtureReader:
    """Answers atspi_reader requests from the in-memory app (the same shapes as the real reader)."""

    def __init__(self, app: FixtureApp):
        self.app = app

    def where(self) -> str:
        return "the demo fixture"

    def call(self, request: dict) -> dict:
        app, op = self.app, request.get("op")
        if op == "windows":
            return {"windows": [{"app": APP, "pid": 0, "title": TITLE, "role": "frame", "path": [0, 0],
                                 "active": True, "showing": True}]}
        if request.get("title") != TITLE:
            return {"error": "changed", "detail": "the window is gone"}
        if op == "dump":
            return {"title": TITLE, "nodes": [app.record(node) for node in app.nodes]}
        if op == "at":
            x, y = request["x"], request["y"]
            inside = [node for node in app.nodes if node["bounds"][0] <= x < node["bounds"][0] + node["bounds"][2]
                      and node["bounds"][1] <= y < node["bounds"][1] + node["bounds"][3]]
            return {"title": TITLE, "nodes": [app.record(node) for node in inside]}
        if op == "focus":
            return {"title": TITLE, "nodes": []}
        node = app.node(request.get("path") or [])
        if node is None or node["role"] != request.get("role") or node["name"] != request.get("name"):
            return {"ok": False, "error": "changed", "detail": "the element changed"}
        if op == "read":
            return {"ok": True, **{key: value for key, value in app.record(node).items() if key in ("text", "states")},
                    "caret": len(app.search)}
        if op == "act":
            app.inputs += 1
            if request.get("kind") in ("text", "insert") and node.get("editable"):
                app.search = (app.search + request["text"]) if request["kind"] == "insert" else request["text"]
                return {"ok": True, "offset": len(app.search) - len(request["text"])}
            if request.get("kind") == "action" and node["name"] == "Send":
                app.sent += 1
                return {"ok": True}
            if request.get("kind") == "action" and node["name"] == "Delete":
                app.deleted += 1
                return {"ok": True}
        return {"ok": False, "error": "request"}


def _resolver(reader: FixtureReader):
    from engine.tools.desktop import targets

    window = SimpleNamespace(window=1, title=TITLE, app=APP, pid=None, x=0, y=0, width=400, height=200)
    return targets.Resolver(reader, window_at=lambda x, y: window, focused=lambda: window,
                            origin=lambda _window: (0, 0), sources=(targets.ATSPI,))


async def _session_run(folder: Path, mode: str, steps, app: FixtureApp, resolver, reader) -> list[dict]:
    from engine.tools.desktop import actions
    from engine.tools.desktop import session as desk

    settings = SimpleNamespace(desktop_agent=SimpleNamespace(enabled=True, session_minutes=5, claim_wait_s=0,
                                                             confirm_seconds=30, watchdog_s=0, double_escape=False,
                                                             direct_control=False),
                               paths=SimpleNamespace(data_dir=folder))
    chat = f"demo-{mode}"
    desk.set_chat(chat, True)
    scope = desk.SessionScope(frozenset({APP}), frozenset({"click", "type"}), 5, goal="search for 'invoice' and send",
                              mode=mode)
    session = await desk.open_session(settings, desk.Requester(desk.LOCAL_OWNER, chat), scope,
                                      env={"DISPLAY": ":carlegid-demo"})
    executor = actions.Executor(mode=mode, scope_apps=frozenset({APP}), reader=reader, resolver=resolver)
    done = []
    try:
        for kind, label, text in steps:
            located = resolver.by_label(label)

            async def observe():
                return desk.Observation(version=resolver.observe())

            async def plan(_observation, kind=kind, located=located, text=text):
                action = DesktopAction(kind, located.target, text=text)
                return desk.PlannedStep(action, {"via": modes.VIA_ELEMENT}, f"{kind} {located.target.name}",
                                        located.identity)

            async def execute(step, located=located, text=text):
                outcome = await (executor.element_type(located, text) if step.action.kind == "type"
                                 else executor.element_click(located))
                return desk.Execution(outcome.ok, outcome.consequence)

            async def verify(_step, execution):
                return desk.Verification(execution.ok, execution.detail)

            async def identify(_step, located=located):
                return resolver.again(located).identity

            record = await session.run_step(session.owner, desk.StepPhases(observe, plan, execute, verify,
                                                                            identify=identify))
            done.append({"mode": mode, "step": f"{kind} \"{label}\"" + (f" ({text!r})" if text else ""),
                         "status": record.status, "verdict": record.decision.verdict if record.decision else "",
                         "why": record.refusal or (record.decision.reasons[0] if record.decision and
                                                   record.decision.reasons else ""),
                         "verified": record.verification.evidence if record.verification else ""})
    finally:
        session.end(desk.ENDED, "demo done")
        desk.set_chat(chat, False)
    return done


async def run_demo() -> dict:
    """The three sessions on one fixture app; what each did and the inputs the app received."""
    folder = Path(tempfile.mkdtemp(prefix="carlegid_desk_demo_"))
    app = FixtureApp()
    reader = FixtureReader(app)
    resolver = _resolver(reader)
    report = {"needs": "nothing: no microphone, no screen capture, no network, no display, no model", "sessions": []}
    from engine.tools.desktop.platforms import choose, fakes

    platform = choose.HOST
    choose.install(fakes.PLATFORMS["linux-x11"].make())      # the demo's desktop is a simulation (DESK-15)
    try:
        for mode, steps in ((modes.GUIDE, [("point", "Send", "")]),
                            (modes.SIMULATION, [("type", "Search", "invoice"), ("click", "Send", "")]),
                            (modes.BACKGROUND, [("type", "Search", "invoice"), ("click", "Send", "")])):
            before = app.inputs
            steps_done = await _session_run(folder, mode, steps, app, resolver, reader)
            report["sessions"].append({"mode": mode, "label": modes.LABELS[mode], "steps": steps_done,
                                       "inputs_to_the_app": app.inputs - before})
        report["app"] = {"search": app.search, "sent": app.sent, "deleted": app.deleted}
    finally:
        choose.install(platform)
        shutil.rmtree(folder, ignore_errors=True)
    return report


def render(report: dict) -> str:
    out = [f"Desktop agent demo (needs {report['needs'].split(': ', 1)[1]})"]
    for session in report["sessions"]:
        out.append(f"\n{session['label']}  -> inputs to the app: {session['inputs_to_the_app']}")
        for step in session["steps"]:
            out.append(f"  {step['step']}: {step['status']} (gate: {step['verdict']})"
                       + (f" - {step['why']}" if step["why"] else "")
                       + (f" - {step['verified']}" if step["verified"] else ""))
    out.append(f"\nThe app now: search={report['app']['search']!r}, sent={report['app']['sent']}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="A demo of the desktop agent that needs nothing.")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(argv)
    report = asyncio.run(run_demo())
    print(json.dumps(report, indent=1) if options.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
