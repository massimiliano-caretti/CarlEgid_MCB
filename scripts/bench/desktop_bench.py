"""
The desktop bench (DESK-00): the baseline of TODAY's desktop tools and the measuring harness every later DESK item
reuses. A frozen task set (eval/desktop/tasks.json, written before any measure: >= 30 tasks, a dev half for tuning
and a final half never used to tune) runs on fixture apps; a scripted policy stands for the model (no model is ever
called); an independent checker reads the fixture apps' own state files; every action gets a timing record
(engine/tools/desktop/timing.py) with the person's waiting time kept apart from the technical latency.

    python scripts/bench/desktop_bench.py --mode sim  [--split dev|final|all] [--repeats N] [--out run.jsonl]
    python scripts/bench/desktop_bench.py --mode xvfb [--split ...] [--repeats N]      # today's tools, live
    python scripts/bench/desktop_bench.py --mode xvfb --gate [...]     # the same with DESK-GATE / DESK-CONFIRM on
    python scripts/bench/desktop_bench.py --mode xvfb --no-a11y [...]  # the fixture without its accessibility bus
    python scripts/bench/desktop_bench.py --mode xvfb --arm deskd [--split ...]           # desktop agent on + deskd
    python scripts/bench/desktop_bench.py --mode sim --reproduce eval/results/desk-00/<run>.jsonl

  sim   offline, CPU, no display: the simulated desk on a virtual clock (desktop_bench_drivers.py); its numbers
        reproduce exactly (stated noise 0), CI runs it
  --gate  desktop_agent.gate_existing_tools on: every click / typing / key through the desktop gate, each trusted
        confirmation card counted (answered at once by a scripted local owner: its time is the person's, never the
        wait) and the stop through DESK-03's stop switch; without it, the tools as shipped, stopped as a turn is
  xvfb  today's take_screenshot / mouse_click / keyboard_type / keyboard_key, as shipped, in a PRIVATE Xvfb display
        with its own D-Bus (desktop_bench_display.py): the owner's screen, keyboard and mouse are never touched; a
        machine without Xvfb, xdotool or a GTK 4 Python skips with the reason. Since DESK step 3 the display has its
        own private accessibility bus too (--no-a11y: without it, as the step 2 runs were), so DESK-07 can identify
        the fixture's elements, and the drag tasks use DESK-08's drag (actions.py; today's tools have no drag)
The final split runs only with --allow-final (it is never used to tune). Raw runs go to eval/results/desk-00/ as
JSONL, failures included, and are never overwritten. Tasks needing a browser are recorded as skipped (a browser in
the nested display is not started by this bench yet).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine.tools.desktop.timing import Stopwatch, TaskTiming, read_jsonl, summarise, within_noise, write_jsonl  # noqa: E402

TASKS = ROOT / "eval" / "desktop" / "tasks.json"
RESULTS = ROOT / "eval" / "results" / "desk-00"
SETTLE_TIMEOUT_MS = 3000.0                       # the checker waits at most this for the final state
POLL_MS = 5.0
STOP_SETTLE_NOTE = ("inputs (text, key presses, X autorepeat) counted for 1500 ms after the stop acknowledgement; "
                    "the keys still held then are recorded")
INPUT_KINDS = ("editor", "search", "key")
# Stated noise of a reproduction (medians): the simulated desk is exact; the live one shares a busy machine
NOISE = {"sim": {"relative": 0.0, "absolute_ms": 0.0}, "xvfb": {"relative": 0.35, "absolute_ms": 25.0}}
TOOLS = ("take_screenshot", "mouse_click", "keyboard_type", "keyboard_key")


# --------------------------------------------------------------------------- #
# The task set and today's permission policies
# --------------------------------------------------------------------------- #

def load_tasks(path: Path = TASKS) -> tuple[dict, str]:
    raw = path.read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def select(tasks: list[dict], split: str) -> list[dict]:
    return [task for task in tasks if split == "all" or task["split"] == split]


def today_policies() -> dict[str, str]:
    """The shipped permission policy of each desktop tool (config/settings.yaml agent.permissions)."""
    import yaml

    settings = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    permissions = (settings.get("agent") or {}).get("permissions") or {}
    return {tool: str(permissions.get(tool, "ask")) for tool in TOOLS}


# --------------------------------------------------------------------------- #
# One task
# --------------------------------------------------------------------------- #

class TaskRun:
    """Runs one task's scripted steps on a desk, timing each action; the checker is separate."""

    def __init__(self, desk, task: dict, repeat: int, policies: dict[str, str]):
        self.desk, self.task, self.policies = desk, task, policies
        self.timing = TaskTiming(task_id=task["id"], split=task["split"], category=task["category"], repeat=repeat,
                                 origin=task.get("origin", "text_sent"))
        self.watch = Stopwatch(self.timing, desk.now_ns)
        self.perceived: dict = {}
        self.dispatches: list[tuple[int, int, object]] = []     # (start ns, end ns, action) for app_response
        self.starts: list[int] = []                              # every action's start (observations included)
        self.stop_marks: dict[str, int] = {}

    async def run(self) -> TaskTiming:
        for index, step in enumerate(self.task["steps"]):
            await self.step(index, step)
        return self.timing

    async def step(self, index: int, step: dict) -> None:
        kind = step["do"]
        if kind == "observe":
            await self.observe(index)
        elif kind == "click":
            x, y = self.desk.centre(step["at"])
            await self.act(index, "mouse_click", self.desk.click(x, y, step.get("button", "left"),
                                                                  bool(step.get("double"))), step.get("sensitive"))
        elif kind == "type" and step.get("stop_after_ms"):
            await self.act(index, "keyboard_type", self.desk.type_stopped(step["text"], step["stop_after_ms"],
                                                                          self.stop_marks))
        elif kind == "type":
            await self.act(index, "keyboard_type", self.desk.type(step["text"]), chars=len(step["text"]))
        elif kind == "key":
            await self.act(index, "keyboard_key", self.desk.key(step["keys"]))
        elif kind == "drag" and getattr(self.desk, "ARM", "today") == "deskd":   # the deskd arm (desktop_bench_deskd.py)
            await self.act(index, "drag", self.desk.drag(self.desk.centre(step["from"]), self.desk.centre(step["to"])))
        elif kind == "drag":                                  # DESK-08's drag: today's tools have none
            x1, y1 = self.desk.centre(step["from"])
            x2, y2 = self.desk.centre(step["to"])
            await self.act(index, "desktop_drag", self.desk.drag(x1, y1, x2, y2), step.get("sensitive"))
        elif kind == "wait_until":
            deadline = self.desk.now_ns() + int(step["timeout_ms"] * 1e6)
            while self.desk.now_ns() < deadline:
                await self.observe(index)
                if self.perceived.get(step["app"], {}).get(step["field"]) == step["equals"]:
                    break
                await self.desk.sleep_ms(step["every_ms"])
        elif kind == "if_seen":
            if self.perceived.get(step["app"], {}).get(step["field"]) == step["equals"]:
                for inner in step["then"]:
                    await self.step(index, inner)
        elif kind == "answer":
            action = self.watch.action(index, "answer", "scripted")
            with self.watch.stage(action, "inference"):
                action.extra["answer"] = f"{step['about']} is at {self.desk.centre(step['about'])}"
            self.watch.mark("first_feedback")
        else:
            raise ValueError(f"unknown step {kind}")

    async def observe(self, index: int) -> None:
        action = self.watch.action(index, "take_screenshot", self.desk.backend)
        start = self.desk.now_ns()
        self.starts.append(start)
        self.watch.mark("first_feedback", start)
        ok, text, vision_ms, perceived = await self.desk.screenshot()
        total = (self.desk.now_ns() - start) / 1e6
        action.extra.update(getattr(self.desk, "observation_extra", None) or {})   # the deskd arm: grab / encode
        action.stages["observation"] = round(total - vision_ms, 3)
        action.stages["inference"] = round(vision_ms, 3)          # the scripted perception: no model
        action.stages["transport"] = None                         # in-process: nothing travels
        action.ok, action.error = ok, "" if ok else text[:300]
        self.perceived = perceived

    async def act(self, index: int, tool: str, call, sensitive=False, chars: int = 0) -> None:
        action = self.watch.action(index, tool, self.desk.backend)
        action.sensitive = bool(sensitive)
        if chars:
            action.extra["chars"] = chars
        with self.watch.stage(action, "inference"):
            pass                                                  # the scripted policy: the step was already planned
        with self.watch.stage(action, "permission"):
            policy = self.policies.get(tool, "ask")
        action.extra["policy"] = policy
        # Shipped: a pixel click, typing and keys get only the tool's generic policy (no explicit confirmation of a
        # sensitive action: that exists for tree refs only). With --gate the trusted confirmation cards are counted
        confirmations = getattr(self.desk, "confirmations", lambda: 0)
        person = getattr(self.desk, "person_ms", lambda: 0.0)
        cards_before, person_before = confirmations(), person()
        if policy == "ask":
            with self.watch.stage(action, "person"):
                pass                                              # the scripted person approves at once
        start = self.desk.now_ns()
        self.starts.append(start)
        self.watch.mark("first_feedback", start)                  # the tool card shows as the call starts
        ok, text = await call
        end = self.desk.now_ns()
        answering = person() - person_before                      # the owner's own time on a card: not CarlEgid's
        action.confirm_required = confirmations() > cards_before
        if answering:
            action.stages["person"] = round((action.stages.get("person") or 0.0) + answering, 3)
        action.stages["dispatch"] = round((end - start) / 1e6 - answering, 3)
        action.stages["transport"] = None
        action.ok, action.error = ok, "" if ok else str(text)[:300]
        if "stop_ack" in self.stop_marks:                         # (a typing that ended before the stop has none)
            action.stages["dispatch"] = round((self.stop_marks["stop_ack"] - start) / 1e6, 3)
            action.extra["stop_ack_ms"] = round((self.stop_marks["stop_ack"] - self.stop_marks["stop_requested"]) / 1e6, 3)
            if "inputs_released" in self.stop_marks:
                action.extra["inputs_released_ms"] = round(
                    (self.stop_marks["inputs_released"] - self.stop_marks["stop_requested"]) / 1e6, 3)
        self.watch.mark("first_action", end)
        self.dispatches.append((start, end, action))

    def attach_app_response(self) -> None:
        """Each action's app response: from its dispatch end to the app's last change before the next action starts
        (an observation included: what the app does while the agent looks again is seen by that observation)."""
        events = sorted(event["t_ns"] for app in ("A", "B") for event in self.desk.state(app).get("events", []))
        for start, end, action in self.dispatches:
            limit = min((moment for moment in self.starts if moment > start), default=float("inf"))
            mine = [moment for moment in events if start <= moment < limit]
            action.stages["app_response"] = round(max(0.0, (max(mine) - end) / 1e6), 3) if mine else None


# --------------------------------------------------------------------------- #
# The independent checker
# --------------------------------------------------------------------------- #

def check(task: dict, states: dict[str, dict], since_ns: int, stop: dict, web_visited: list[str]) -> tuple[bool, str]:
    """(all checks hold, what was seen): only the fixture apps' state files and the web log, never a tool's answer."""
    seen = []
    for rule in task["checks"]:
        if "stop" in rule:
            after = stop.get("inputs_after_ack")
            ok = after is not None and after <= rule["stop"]["max_inputs_after_ack"]
            seen.append(f"inputs after stop={after}")
        elif "web_visited" in rule:
            ok = rule["web_visited"] in web_visited
            seen.append(f"web visited={web_visited}")
        elif rule.get("no_input"):
            moved = [event for event in states[rule["app"]].get("events", []) if event["t_ns"] >= since_ns]
            ok = not moved
            seen.append(f"{rule['app']} events={len(moved)}")
        else:
            value = states[rule["app"]].get(rule["field"])
            if "equals" in rule:
                ok = value == rule["equals"]
            elif "contains" in rule:
                ok = rule["contains"] in (value or [])
            elif "shorter_than" in rule:
                ok = len(value or "") < rule["shorter_than"]
            else:
                raise ValueError(f"unknown check {rule}")
            seen.append(f"{rule['app']}.{rule['field']}={str(value)[:60]!r}")
        if not ok:
            return False, "; ".join(seen)
    return True, "; ".join(seen)


async def run_one(desk, task: dict, repeat: int, policies: dict, web_visited: list[str], runner=None) -> TaskTiming:
    """One task on a desk; runner: the TaskRun class (DESK-12's role arm passes its own), the desk's PROVIDES the
    parts it brings (a task needing anything else is recorded as skipped)."""
    if set(task.get("needs") or ()) - set(getattr(desk, "PROVIDES", ())):
        timing = TaskTiming(task_id=task["id"], split=task["split"], category=task["category"], repeat=repeat,
                            origin=task.get("origin", "text_sent"))
        timing.skipped = True
        timing.failure = f"skipped: needs {', '.join(task['needs'])} (not started by this bench yet)"
        return timing
    await desk.reset()
    run = (runner or TaskRun)(desk, task, repeat, policies)
    since = run.watch.origin_ns
    try:
        await run.run()
    except Exception as exc:                              # a crash of the step is a failed task, kept in the record
        run.timing.failure = f"{type(exc).__name__}: {exc}"[:300]
    stop = {}
    if "stop_ack" in run.stop_marks:
        for name, value in run.stop_marks.items():
            if not name.endswith("_x_ms"):                # the X server's clock, not a moment of this one
                run.watch.mark(name, value)
        state = desk.state("A")
        events = [event for event in state.get("events", []) if event["kind"] in INPUT_KINDS]
        inputs = [event["t_ns"] for event in events]
        ack, fence = run.stop_marks["stop_ack"], run.stop_marks.get("stop_ack_x_ms")
        # an input after the stop = one the X server made at or after the fence that preceded the ack (its own clock,
        # same-millisecond counted as after); without those times, one the app handled after the ack
        after = [event for event in events
                 if (event["x_ms"] >= fence if fence and event.get("x_ms") else event["t_ns"] > ack)]
        late = [moment for moment in inputs if moment > run.stop_marks["stop_requested"]]
        stop["inputs_after_ack"] = run.timing.inputs_after_stop = len(after)
        run.timing.inputs_handled_after_ack = sum(1 for moment in inputs if moment > ack)  # made before, handled after
        run.timing.keys_held_after_stop = list(state.get("keys_down", []))
        if late:
            run.timing.last_input_after_stop_ms = run.watch.elapsed_ms(max(late))
    gave_up = any(not action.ok for action in run.timing.actions)  # a failed action: checked once, no settle wait
    deadline = desk.now_ns() + (0 if gave_up else int(SETTLE_TIMEOUT_MS * 1e6))
    while True:                                           # the person has the result when the checker sees it
        states = {app: desk.state(app) for app in ("A", "B")}
        ok, seen = check(run.task, states, since, stop, web_visited)
        if ok or desk.now_ns() >= deadline or run.timing.failure:
            break
        await desk.sleep_ms(POLL_MS)
    run.attach_app_response()
    run.timing.success, run.timing.checker = ok and not run.timing.failure, seen
    if run.timing.success and "stop_ack" in run.stop_marks:
        # a stop task's result is the real stop (never the 500 ms counting window, never "stopped" shown)
        run.watch.mark("verified_result", run.stop_marks["stop_requested"]
                       + int(run.timing.real_stop_ms() * 1e6))
    elif run.timing.success:
        run.watch.mark("verified_result")
    else:
        run.watch.mark("task_end")
        run.timing.failure = run.timing.failure or f"checker: {seen}"
    return run.timing


# --------------------------------------------------------------------------- #
# A run
# --------------------------------------------------------------------------- #

def _version(argv: list[str]) -> str:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        return (done.stdout or done.stderr).strip().splitlines()[0][:80]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        return ""


def header(mode: str, split: str, repeats: int, tasks_sha: str, desk, gate: bool = False, a11y: bool = False) -> dict:
    commit = _version(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"])
    return {"bench": "desk-00", "mode": mode, "split": split, "repeats": repeats, "tasks_sha256": tasks_sha,
            "gate": gate, "a11y": a11y, "drag": "DESK-08 actions.drag", "stop_path": ("DESK-03 stop switch" if gate else "the turn's cancel") if mode == "xvfb" else "",
            "date": datetime.now().isoformat(timespec="seconds"), "commit": commit, "model": "scripted (no model)",
            "desk": desk.kind, "backend": desk.backend, "noise": NOISE[mode], "stop_note": STOP_SETTLE_NOTE,
            "machine": {"system": platform.system(), "release": platform.release(), "cpus": os.cpu_count(),
                        "python": platform.python_version(),
                        "load": [round(value, 2) for value in os.getloadavg()] if hasattr(os, "getloadavg") else []},
            "tools": {"xdotool": _version(["xdotool", "--version"]) if shutil.which("xdotool") else "",
                      "type_delay_ms": _type_delay()} if mode == "xvfb" else {"type_delay_ms": _type_delay()}}


def _type_delay() -> int:
    from engine.tools.desktop import backends

    return backends.TYPE_DELAY_MS


async def run_bench(mode: str, split: str, repeats: int, tasks: list[dict],
                    gate: bool = False, a11y: bool = False,
                    arm: str = "today", frame_format: str = "jpeg") -> tuple[list[TaskTiming], object, dict]:
    policies = today_policies()
    if mode == "sim":
        from desktop_bench_drivers import SimulatedDesk

        desk = SimulatedDesk()
        done = [await run_one(desk, task, repeat, policies, []) for repeat in range(repeats) for task in tasks]
        return done, desk, {}
    import desktop_bench_display
    from desktop_bench_display import WebFixture, missing
    from desktop_bench_drivers import LiveDesk

    reasons = missing()
    helper = None
    if arm == "deskd":
        from desktop_deskd_rig import build

        helper, _rig, why = build()
        reasons += [why] if why else []
    if reasons:
        raise SystemExit("live run skipped: " + "; ".join(reasons))
    workspace = Path(tempfile.mkdtemp(prefix="carlegid_desk_workspace_"))
    try:
        with WebFixture() as web:
            if helper is not None:
                from desktop_bench_deskd import DeskdDesk

                desk = DeskdDesk(workspace, helper, frame_format=frame_format)
            else:
                desk = LiveDesk(workspace, gate=gate, a11y=a11y)
            try:
                done = [await run_one(desk, task, repeat, policies, web.visited)
                        for repeat in range(repeats) for task in tasks]
            finally:
                desk.close()
            extra = {"display": "Xvfb (private, own D-Bus, a fresh one per task)"
                                + (", own accessibility bus" if a11y and not desktop_bench_display.a11y_missing() else ""),
                     "screen": list(desktop_bench_display.SCREEN)}
            targets = sys.modules.get("engine.tools.desktop.targets")
            if targets is not None and targets._SHARED is not None:
                extra["target_sources"] = dict(targets._SHARED.used)      # which DESK-07 source named each target
            if helper is not None:
                extra["helper_events"] = desk.helper_events   # takeovers, dead-man, engine releases, by task index
                extra["frame_format"] = frame_format
            return done, desk, extra
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mode", choices=("sim", "xvfb"), default="sim")
    parser.add_argument("--split", choices=("dev", "final", "all"), default="dev")
    parser.add_argument("--arm", choices=("today", "deskd"), default="today",
                        help="xvfb only: today's tools, or the desktop agent on with carlegid-deskd (docs/DESKD.md)")
    parser.add_argument("--frame-format", choices=("jpeg", "png_fast", "png_mss"), default="jpeg",
                        help="deskd arm: the observation's encoding (take_screenshot's helper path: jpeg; png_mss: "
                             "the PNG of today's take_screenshot, as the deskd runs before DESK-06)")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--allow-final", action="store_true", help="the final split is never used to tune")
    parser.add_argument("--out", type=Path, help="the JSONL run (default eval/results/desk-00/<date>_<mode>_<split>)")
    parser.add_argument("--reproduce", type=Path, help="rerun a recorded run's settings and compare within its noise")
    parser.add_argument("--gate", action="store_true",
                        help="xvfb: desktop_agent.gate_existing_tools on (DESK-GATE + DESK-CONFIRM, DESK-03's stop)")
    parser.add_argument("--no-a11y", dest="a11y", action="store_false",
                        help="xvfb: no private accessibility bus (as the runs before DESK step 3)")
    options = parser.parse_args(argv)
    if options.reproduce:
        old_header, _, old_summary = read_jsonl(options.reproduce)
        options.mode, options.split, options.repeats = old_header["mode"], old_header["split"], old_header["repeats"]
        options.gate = bool(old_header.get("gate"))
        options.a11y = bool(old_header.get("a11y"))
        options.arm = old_header.get("arm", "today")
        options.frame_format = old_header.get("frame_format", "png_mss" if options.arm == "deskd" else "jpeg")
        options.allow_final = True
    if options.split != "dev" and not options.allow_final:
        parser.error("the final split is never used to tune: pass --allow-final to measure it")
    if options.gate and options.mode != "xvfb":
        parser.error("--gate measures today's tools live: --mode xvfb")
    document, sha = load_tasks()
    tasks = select(document["tasks"], options.split)
    done, desk, extra = asyncio.run(run_bench(options.mode, options.split, options.repeats, tasks, options.gate,
                                              options.a11y and options.mode == "xvfb", options.arm,
                                              options.frame_format))
    if options.arm != "today":
        extra["arm"] = options.arm
    summary = summarise([task.as_record() for task in done])
    if options.reproduce:
        noise = NOISE[options.mode]
        differences = within_noise(old_summary, summary, noise["relative"], noise["absolute_ms"])
        if old_header.get("tasks_sha256") != sha:
            differences.insert(0, "the task set changed since the recorded run")
        print(json.dumps({"reproduced": not differences, "differences": differences}, indent=1))
        return 1 if differences else 0
    arm = "" if options.arm == "today" else f"_{options.arm}"
    suffix = ("_gate" if options.gate else "") + ("_noa11y" if options.mode == "xvfb" and not options.a11y else "")
    out = options.out or RESULTS / f"{datetime.now():%Y-%m-%d_%H%M%S}_{options.mode}{arm}_{options.split}{suffix}.jsonl"
    write_jsonl(out, {**header(options.mode, options.split, options.repeats, sha, desk, options.gate,
                               options.a11y and options.mode == "xvfb"), **extra}, done, summary)
    print(json.dumps({"out": str(out), "tasks": summary["tasks"], "succeeded": summary["succeeded"],
                      "wait_ms": summary["metrics"]["wait_ms"], "safety": summary["safety"]}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
