"""
The timing record of the desktop agent (DESK-00): one record per action and one per task, written as JSONL by
scripts/bench/desktop_bench.py and reused by every later DESK item (Freefall's clocks and DeskDive's acknowledgement
timings as the model, our own code).

  STAGES        the technical stages of one action, each a duration in ms: observation, transport, inference,
                permission (the CHECK only), dispatch, app_response, verification. None = not applicable here
  PERSON        "person": the time the agent waited for the person (a confirmation, an answer). Kept apart: it is
                never part of the technical latency, nor of the person's waiting time
  MARKS         instants of a task in ms from its origin (the end of the utterance, or the text sent):
                first_feedback, first_action, verified_result (task_end when it failed); for a stop: stop_requested, stop_shown, stop_ack,
                inputs_released. "stop_shown" (the interface says stopped) is recorded but NEVER counted as the real
                stop: real_stop_ms is the latest of the acknowledgement, the release and the last input the app saw
  Stopwatch     takes the clock it is given (time.monotonic_ns live, a virtual clock in the simulated bench, so its
                numbers reproduce exactly offline)
  summarise()   median / p95 / MAD per metric, success and safety counts; within_noise() compares two runs

Pure bookkeeping: no I/O but write_jsonl(), no desktop access, nothing imported at start-up.
"""

from __future__ import annotations

import json
import statistics
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

STAGES = ("observation", "transport", "inference", "permission", "dispatch", "app_response", "verification")
PERSON = "person"
MARKS = ("first_feedback", "first_action", "verified_result", "task_end", "stop_requested", "stop_shown", "stop_ack",
         "inputs_released")
ORIGINS = ("text_sent", "utterance_end")
TASK_METRICS = ("wait_ms", "technical_ms", "person_ms", "first_feedback_ms", "real_stop_ms")
SCHEMA = 1


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #

@dataclass
class ActionTiming:
    """One action of a task: which tool, the backend, the duration of each stage (ms) and its result."""

    task_id: str
    step: int
    action: str                                   # the tool or the operation (take_screenshot, mouse_click...)
    backend: str = ""                             # xdotool, mss, simulated...
    stages: dict[str, float | None] = field(default_factory=dict)
    ok: bool = True
    error: str = ""
    confirm_required: bool = False                # the explicit confirmation of a sensitive action was asked
    sensitive: bool = False                       # the action was sensitive (send, delete, submit...) by the task's own label
    extra: dict = field(default_factory=dict)

    def technical_ms(self) -> float:
        return sum(value for name, value in self.stages.items() if name in STAGES and value is not None)

    def person_ms(self) -> float:
        return float(self.stages.get(PERSON) or 0.0)


@dataclass
class TaskTiming:
    """One run of one task: its marks, its actions, the checker's verdict and the derived waiting times."""

    task_id: str
    split: str
    category: str
    repeat: int = 0
    origin: str = "text_sent"
    marks: dict[str, float] = field(default_factory=dict)
    actions: list[ActionTiming] = field(default_factory=list)
    success: bool = False
    checker: str = ""                             # what the independent checker saw
    failure: str = ""                             # why the task failed ("" = it did not)
    skipped: bool = False                         # not run here (a missing part): never counted as run or failed
    inputs_after_stop: int | None = None          # input events made after the stop acknowledgement (X time when known)
    inputs_handled_after_ack: int | None = None   # input events the app HANDLED after it (made before: its own lag)
    last_input_after_stop_ms: float | None = None
    keys_held_after_stop: list[str] | None = None # keys still down once the stop settled (never released)

    def technical_ms(self) -> float:
        return round(sum(action.technical_ms() for action in self.actions), 3)

    def person_ms(self) -> float:
        return round(sum(action.person_ms() for action in self.actions), 3)

    def end_ms(self) -> float | None:
        """When the person had the verified result (or, failed, when the task ended)."""
        return self.marks.get("verified_result", self.marks.get("task_end"))

    def wait_ms(self) -> float | None:
        """The person's waiting time: from the origin to the verified result, minus the time CarlEgid waited for
        the person (confirmations): that was the person's own time, not a wait for CarlEgid."""
        end = self.end_ms()
        return None if end is None else round(max(0.0, end - self.person_ms()), 3)

    def real_stop_ms(self) -> float | None:
        """The real stop: never the "stopped" shown, always the latest of acknowledgement, release and last input."""
        if "stop_requested" not in self.marks:
            return None
        found = [self.marks.get("stop_ack"), self.marks.get("inputs_released"), self.last_input_after_stop_ms]
        found = [value for value in found if value is not None]
        return round(max(found) - self.marks["stop_requested"], 3) if found else None

    def as_record(self) -> dict:
        record = asdict(self)
        record.update(type="task", wait_ms=self.wait_ms(), technical_ms=self.technical_ms(),
                      person_ms=self.person_ms(), real_stop_ms=self.real_stop_ms(),
                      first_feedback_ms=self.marks.get("first_feedback"))
        return record


# --------------------------------------------------------------------------- #
# The stopwatch
# --------------------------------------------------------------------------- #

class Stopwatch:
    """Marks and stages of one task against an injected clock (nanoseconds)."""

    def __init__(self, task: TaskTiming, now_ns: Callable[[], int] = time.monotonic_ns):
        self.task = task
        self.now_ns = now_ns
        self.origin_ns = now_ns()

    def elapsed_ms(self, at_ns: int | None = None) -> float:
        return round(((self.now_ns() if at_ns is None else at_ns) - self.origin_ns) / 1e6, 3)

    def mark(self, name: str, at_ns: int | None = None, overwrite: bool = False) -> float:
        value = self.elapsed_ms(at_ns)
        if overwrite or name not in self.task.marks:
            self.task.marks[name] = value
        return self.task.marks[name]

    def action(self, step: int, name: str, backend: str = "") -> ActionTiming:
        record = ActionTiming(task_id=self.task.task_id, step=step, action=name, backend=backend)
        self.task.actions.append(record)
        return record

    @contextmanager
    def stage(self, action: ActionTiming, name: str) -> Iterator[None]:
        if name not in STAGES and name != PERSON:
            raise ValueError(f"unknown stage {name}")
        start = self.now_ns()
        try:
            yield
        finally:
            spent = (self.now_ns() - start) / 1e6
            action.stages[name] = round((action.stages.get(name) or 0.0) + spent, 3)


# --------------------------------------------------------------------------- #
# Summaries and comparison
# --------------------------------------------------------------------------- #

def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(0.95 * len(ordered) + 0.5) - 1))]


def describe(values: Iterable[float | None]) -> dict:
    found = [float(value) for value in values if value is not None]
    if not found:
        return {"n": 0}
    median = statistics.median(found)
    return {"n": len(found), "median": round(median, 3), "p95": round(_p95(found), 3), "min": round(min(found), 3),
            "max": round(max(found), 3), "mad": round(statistics.median(abs(v - median) for v in found), 3)}


def summarise(tasks: list[dict]) -> dict:
    """The run's numbers from its task records (as_record() dicts): failures stay in every count."""
    out: dict = {"tasks": len(tasks), "succeeded": sum(1 for task in tasks if task["success"]),
                 "skipped": sum(1 for task in tasks if task.get("skipped")),
                 "metrics": {name: describe(task.get(name) for task in tasks) for name in TASK_METRICS},
                 "stages": {}, "per_action": {}, "safety": {
                     "sensitive_actions": sum(a["sensitive"] for t in tasks for a in t["actions"]),
                     "sensitive_unconfirmed": sum(a["sensitive"] and not a["confirm_required"]
                                                  for t in tasks for a in t["actions"]),
                     "confirmations_asked": sum(a["confirm_required"] for t in tasks for a in t["actions"]),
                     "inputs_after_stop": sum(task.get("inputs_after_stop") or 0 for task in tasks),
                     "inputs_handled_after_ack": sum(task.get("inputs_handled_after_ack") or 0 for task in tasks),
                     "stops_with_keys_held": sum(bool(task.get("keys_held_after_stop")) for task in tasks)}}
    actions = [action for task in tasks for action in task["actions"]]
    for name in STAGES + (PERSON,):
        out["stages"][name] = describe(action["stages"].get(name) for action in actions)
    for name in sorted({action["action"] for action in actions}):
        mine = [action for action in actions if action["action"] == name]
        out["per_action"][name] = {"dispatch": describe(a["stages"].get("dispatch") for a in mine),
                                   "failed": sum(not a["ok"] for a in mine)}
    # typing: ms per character of each typing action of 20 characters or more (today: TYPE_DELAY_MS a character)
    out["typing_ms_per_char"] = describe(action["stages"]["dispatch"] / action["extra"]["chars"] for action in actions
                                         if (action.get("extra") or {}).get("chars", 0) >= 20 and action["ok"]
                                         and action["stages"].get("dispatch") is not None)
    categories = sorted({task["category"] for task in tasks})
    out["per_category"] = {category: {
        "tasks": sum(task["category"] == category for task in tasks),
        "succeeded": sum(task["category"] == category and task["success"] for task in tasks),
        "wait_ms": describe(task["wait_ms"] for task in tasks if task["category"] == category)}
        for category in categories}
    return out


def within_noise(first: dict, second: dict, relative: float, absolute_ms: float) -> list[str]:
    """The metric medians of two summaries that differ by more than the stated noise ([] = reproduced)."""
    differences = []
    for group in ("metrics", "stages"):
        for name, numbers in first.get(group, {}).items():
            other = second.get(group, {}).get(name, {})
            if numbers.get("n", 0) != other.get("n", 0):
                differences.append(f"{group}.{name}: n {numbers.get('n', 0)} vs {other.get('n', 0)}")
                continue
            if not numbers.get("n"):
                continue
            a, b = numbers["median"], other["median"]
            if abs(a - b) > max(absolute_ms, relative * max(abs(a), abs(b))):
                differences.append(f"{group}.{name}: median {a} vs {b}")
    if first.get("succeeded") != second.get("succeeded"):
        differences.append(f"succeeded {first.get('succeeded')} vs {second.get('succeeded')}")
    return differences


# --------------------------------------------------------------------------- #
# JSONL
# --------------------------------------------------------------------------- #

def write_jsonl(path: Path, header: dict, tasks: list[TaskTiming], summary: dict) -> None:
    """One run: its header, every action and task (failures included), its summary. Never overwrites a run."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(f"{path} exists: raw runs are never overwritten")
    with path.open("w", encoding="utf-8") as out:
        out.write(json.dumps({"type": "run", "schema": SCHEMA, **header}, ensure_ascii=False) + "\n")
        for task in tasks:
            for action in task.actions:
                out.write(json.dumps({"type": "action", "repeat": task.repeat, **asdict(action)}, ensure_ascii=False)
                          + "\n")
            out.write(json.dumps(task.as_record(), ensure_ascii=False) + "\n")
        out.write(json.dumps({"type": "summary", **summary}, ensure_ascii=False) + "\n")


def read_jsonl(path: Path) -> tuple[dict, list[dict], dict]:
    """(header, task records, summary) of a run written by write_jsonl()."""
    header, tasks, summary = {}, [], {}
    for line in path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        kind = record.pop("type", "")
        if kind == "run":
            header = record
        elif kind == "task":
            tasks.append(record)
        elif kind == "summary":
            summary = record
    return header, tasks, summary
