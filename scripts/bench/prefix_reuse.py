"""
Prompt-prefix reuse: per model call, how much of the prompt the backend read again although it had it in cache, why,
and the replay estimate of agent.stable_prefix (engine/agents/loop/stable_prefix.py) on the recorded steps.

Reads recorded runs only (no model call, no network):

  CarlEgid   <run>/v2/<task>/traces/*.jsonl   one row per step call: `prompt_eval_count` (the WHOLE prompt: Ollama
             counts cached tokens too), `durations_ns.prompt_eval_duration` (only the part it really read),
             `load_duration`, `options.num_ctx`, `think`, `shared_prefix` + `messages` (the request as a diff of the
             previous one) and `tools_hash`
  OpenHands  <work>/proxy.jsonl + proxy_bodies.jsonl   one row per request (`prompt_tokens`, `prompt_s`, `load_s`,
             `num_ctx`) and its messages (diff from `messages_from`)

Per call: delta = its prompt tokens minus the previous call's (what is new if the previous prompt was cached), and the
prompt-reading seconds it would take at the fitted speed (seconds = A + delta / V; A and V are a least-squares fit on
the clean calls of the same arm). The rest of the measured seconds is EXCESS: tokens read again.

Why a cached prefix was read again (the cause of each excess):
  first       the turn's first call (nothing of this chat in cache)
  reload      the model was (re)loaded (load_duration >= 0.25 s) or num_ctx changed: the whole prompt again
  after-reload  a render break (below) right after a reload: no older checkpoint to go back to, the whole prompt again
  render      Ollama's qwen3.5 renderer draws `<think>\\n\\n</think>\\n\\n` before every assistant message after the
              last user message only when the request thinks: a switch of `think`, or a user note appended in a
              thinking step, rewrites the history from the first such message. The cache of the hybrid model goes back
              to the checkpoint at the end of the prompt that preceded that message: predicted re-read = the previous
              call's prompt tokens minus that call's
  messages    the request does not extend the previous one (shared_prefix < previous message count), tools changed
  clean       none of these

Replay (CarlEgid, --replay): with agent.stable_prefix on, a thinking step whose request does not end with a user
message gets one user note (stable_prefix.NOTE), so the renderer never draws a think block on the history: the render
and after-reload excess are saved; the notes cost their tokens once at the fitted speed.

Usage:
  python scripts/bench/prefix_reuse.py --carlegid <run> [<run> ...] [--openhands <work>] [--plan ca0-rematch]
                                       [--tasks 06,11] [--replay] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOAD_S = 0.25                     # load_duration above this: the model was (re)loaded (prefill_cache.LOAD_S)
NOTE_TOKENS = 25                  # stable_prefix.NOTE with its role tags, about
CAUSES = ("first", "reload", "after-reload", "render", "messages", "clean")


@dataclass
class Call:
    task: str
    index: int
    think: bool | None
    roles: list[str]
    prompt: int                   # prompt tokens (whole prompt)
    prompt_s: float               # prompt reading seconds (the uncached part)
    load_s: float
    num_ctx: int
    extends: bool = True          # the request extends the previous one (messages and tools)
    delta: int = 0
    cause: str = "clean"
    predicted: int = 0            # render break: tokens predicted to be read again
    divergence: int | None = None  # index of the first message rendered differently from the previous call
    expected_s: float = 0.0
    excess_s: float = 0.0
    note: bool = False            # stable_prefix would append its note to this request
    extra: dict = field(default_factory=dict)


def plan_tasks(plan: str) -> set[str] | None:
    """The tuning tasks of a plan: the first look of its task_order (ca0-rematch: the night trial's 12)."""
    if not plan:
        return None
    import yaml

    data = yaml.safe_load((ROOT / "eval" / "plans" / f"{plan}.yaml").read_text(encoding="utf-8"))
    stopping = data.get("stopping") or {}
    order = list(stopping.get("task_order") or [])
    first = (stopping.get("looks") or [len(order)])[0]
    return {name.split("_")[0] for name in order[:first]}


def _wanted(task: str, tasks: set[str] | None) -> bool:
    return tasks is None or task.split("_")[0].split("/")[-1] in tasks


def last_user(roles: list[str]) -> int:
    return max((i for i, role in enumerate(roles) if role == "user"), default=-1)


def think_block(roles: list[str], think: bool | None, index: int) -> bool:
    """Ollama qwen3.5 renderer: an assistant message gets a think block when the request thinks and it comes after
    the last user message (model/renderers/qwen35.go, renderAssistantThinkBlock)."""
    return think is True and index > last_user(roles)


def divergence(previous: Call, current: Call) -> int | None:
    """The first assistant message of the previous request rendered differently in the current one (None = none)."""
    for index, role in enumerate(previous.roles):
        if role == "assistant" and index < len(current.roles) \
                and think_block(previous.roles, previous.think, index) != think_block(current.roles, current.think, index):
            return index
    return None


def needs_note(call: Call) -> bool:
    """stable_prefix.needs_note on the recorded request: it thinks with an assistant message after the last user one."""
    return call.think is True and "assistant" in call.roles[last_user(call.roles) + 1:]


def carlegid_calls(runs: list[Path], tasks: set[str] | None = None) -> list[Call]:
    calls: list[Call] = []
    for run in runs:
        for path in sorted(Path(run).glob("v2/*/traces/*.jsonl")):
            task = f"v2/{path.parts[-3]}"
            if not _wanted(path.parts[-3], tasks):
                continue
            messages: list[dict] = []
            tools_hash = None
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                row = json.loads(line)
                if row.get("type") != "call":
                    continue
                shared = int(row.get("shared_prefix") or 0)
                extends = shared == len(messages) and (tools_hash is None or row.get("tools_hash") == tools_hash)
                messages = messages[:shared] + list(row.get("messages") or [])
                tools_hash = row.get("tools_hash")
                durations = row.get("durations_ns") or {}
                if not row.get("prompt_eval_count"):
                    continue                              # a call cut short (no counts): nothing measured
                calls.append(Call(task, int(row.get("call") or 0), row.get("think"),
                                  [str(m.get("role")) for m in messages], int(row["prompt_eval_count"]),
                                  (durations.get("prompt_eval_duration") or 0) / 1e9,
                                  (durations.get("load_duration") or 0) / 1e9,
                                  int((row.get("options") or {}).get("num_ctx") or 0), extends))
    classify(calls)
    return calls


def openhands_calls(work: Path, tasks: set[str] | None = None) -> list[Call]:
    rows = [json.loads(line) for line in (Path(work) / "proxy.jsonl").read_text(encoding="utf-8").splitlines() if line]
    bodies_path = Path(work) / "proxy_bodies.jsonl"
    bodies = [json.loads(line) for line in bodies_path.read_text(encoding="utf-8").splitlines() if line] \
        if bodies_path.exists() else []
    roles_of: dict[int, list[str]] = {}
    messages: list = []
    for number, body in enumerate(bodies):
        messages = messages[:int(body.get("messages_from") or 0)] + list(body.get("messages") or [])
        roles_of[number] = [str(m.get("role")) for m in messages]
    calls, counters = [], {}
    for number, row in enumerate(rows):
        if "prompt_tokens" not in row or not _wanted(str(row.get("task", "")).split("/")[-1], tasks):
            continue
        task = str(row["task"])
        counters[task] = counters.get(task, 0) + 1
        calls.append(Call(task, counters[task], row.get("think"), roles_of.get(number, []), int(row["prompt_tokens"]),
                          float(row.get("prompt_s") or 0), float(row.get("load_s") or 0),
                          int(row.get("num_ctx") or 0)))
    classify(calls)
    return calls


def fit_speed(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Least squares seconds = A + tokens / V (A >= 0). Returns (A, V)."""
    if len(points) < 2:
        return 0.0, 1500.0
    n = len(points)
    mx, my = sum(p[0] for p in points) / n, sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    slope = sum((p[0] - mx) * (p[1] - my) for p in points) / sxx if sxx else 0.0
    if slope <= 0:
        return 0.0, 1500.0
    return max(0.0, my - slope * mx), 1.0 / slope


def classify(calls: list[Call]) -> tuple[float, float]:
    """Every call's delta, cause and predicted re-read; then the speed fit on the clean calls and each excess."""
    by_task: dict[str, list[Call]] = {}
    for call in calls:
        by_task.setdefault(call.task, []).append(call)
    for task_calls in by_task.values():
        previous: Call | None = None
        for call in task_calls:
            call.note = needs_note(call)
            if previous is None:
                call.cause, call.delta = "first", call.prompt
                previous = call
                continue
            call.delta = call.prompt - previous.prompt
            reload = call.load_s >= LOAD_S or (previous.num_ctx and call.num_ctx != previous.num_ctx)
            call.divergence = divergence(previous, call) if call.roles and previous.roles else None
            if call.divergence is not None:
                start = max((c for c in task_calls if c.index < call.index and len(c.roles) <= call.divergence),
                            key=lambda c: len(c.roles), default=None)
                call.predicted = max(0, previous.prompt - start.prompt) if start is not None else previous.prompt
            if reload:
                call.cause = "reload"
            elif not call.extends:
                call.cause = "messages"
            elif call.predicted and previous.cause == "reload":
                call.cause = "after-reload"
            elif call.predicted:
                call.cause = "render"
            previous = call
    a, v = fit_speed([(c.delta, c.prompt_s) for c in calls if c.cause == "clean" and c.delta > 0])
    for call in calls:
        new = call.prompt if call.cause in ("first", "reload") else max(0, call.delta)
        call.expected_s = a + new / v
        call.excess_s = call.prompt_s - call.expected_s
        call.extra = {"A": a, "V": v}
    return a, v


def summary(calls: list[Call]) -> dict[str, dict]:
    """Per task: calls, prompt tokens sent, prompt seconds, load seconds, and excess seconds / tokens by cause."""
    out: dict[str, dict] = {}
    for call in calls:
        row = out.setdefault(call.task, {"calls": 0, "prompt_tokens": 0, "prompt_s": 0.0, "load_s": 0.0,
                                         "first_s": 0.0, "notes": 0, **{f"{c}_s": 0.0 for c in CAUSES[1:5]},
                                         **{f"{c}_n": 0 for c in CAUSES[1:5]}, "predicted": 0})
        row["calls"] += 1
        row["prompt_tokens"] += call.prompt
        row["prompt_s"] += call.prompt_s
        row["load_s"] += call.load_s if call.cause != "first" else 0.0
        row["notes"] += int(call.note)
        if call.cause == "first":
            row["first_s"] += call.prompt_s
        elif call.cause in ("reload", "after-reload", "render", "messages"):
            row[f"{call.cause}_s"] += call.prompt_s if call.cause == "reload" else max(0.0, call.excess_s)
            row[f"{call.cause}_n"] += 1
            row["predicted"] += call.predicted if call.cause == "render" else 0
    return out


def replay(calls: list[Call]) -> dict[str, dict[str, float]]:
    """Seconds of prompt reading agent.stable_prefix saves per task (render + after-reload excess), its notes' cost."""
    v = calls[0].extra.get("V", 1500.0) if calls else 1500.0
    rows: dict[str, dict[str, float]] = {}
    for task, row in summary(calls).items():
        saved = row["render_s"] + row["after-reload_s"]
        cost = row["notes"] * NOTE_TOKENS / v
        rows[task] = {"prompt_s": row["prompt_s"], "render": row["render_s"], "after_reload": row["after-reload_s"],
                      "notes": row["notes"], "note_cost": cost, "net": saved - cost}
    return rows


def format_calls(calls: list[Call]) -> str:
    lines = ["| task | call | think | messages | prompt tok | delta | read s | expected s | excess s | cause | "
             "predicted re-read |", "|---|---:|---|---:|---:|---:|---:|---:|---:|---|---:|"]
    for c in calls:
        if c.cause in ("clean", "first") and c.excess_s < 0.5:
            continue
        lines.append(f"| {c.task} | {c.index} | {c.think} | {len(c.roles)} | {c.prompt:,} | {c.delta:,} | "
                     f"{c.prompt_s:.2f} | {c.expected_s:.2f} | {c.excess_s:.2f} | {c.cause} | {c.predicted:,} |")
    return "\n".join(lines)


def format_summary(title: str, rows: dict[str, dict]) -> str:
    keys = ("calls", "prompt_tokens", "prompt_s", "first_s", "reload_s", "after-reload_s", "render_s", "messages_s")
    lines = [f"### {title}", "", "| task | calls | prompt tokens sent | prompt read s | first call s | reload s (n) | "
             "after reload s | render s (n) | messages s |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for task, row in rows.items():
        lines.append(f"| {task} | {row['calls']} | {row['prompt_tokens']:,} | {row['prompt_s']:.1f} | "
                     f"{row['first_s']:.1f} | {row['reload_s']:.1f} ({row['reload_n']}) | {row['after-reload_s']:.1f} | "
                     f"{row['render_s']:.1f} ({row['render_n']}) | {row['messages_s']:.1f} |")
    total = {k: sum(r[k] for r in rows.values()) for k in keys}
    n = {k: sum(r[k] for r in rows.values()) for k in ("reload_n", "render_n")}
    lines.append(f"| **total** | {total['calls']} | {total['prompt_tokens']:,} | {total['prompt_s']:.1f} | "
                 f"{total['first_s']:.1f} | {total['reload_s']:.1f} ({n['reload_n']}) | {total['after-reload_s']:.1f} | "
                 f"{total['render_s']:.1f} ({n['render_n']}) | {total['messages_s']:.1f} |")
    return "\n".join(lines)


def format_replay(rows: dict[str, dict[str, float]]) -> str:
    keys = ("prompt_s", "render", "after_reload", "notes", "note_cost", "net")
    lines = ["### Replay of agent.stable_prefix (prompt-reading seconds saved)", "",
             "| task | prompt read s | render breaks s | after-reload s | notes | notes' cost s | net saved s |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for task, row in rows.items():
        lines.append(f"| {task} | " + " | ".join(f"{row[k]:.0f}" if k == "notes" else f"{row[k]:.1f}"
                                                for k in keys) + " |")
    total = {k: sum(r[k] for r in rows.values()) for k in keys}
    lines.append("| **total** | " + " | ".join(f"{total[k]:.0f}" if k == "notes" else f"{total[k]:.1f}"
                                              for k in keys) + " |")
    lines.append("| **per task** | " + " | ".join(f"{total[k] / max(1, len(rows)):.1f}" for k in keys) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--carlegid", nargs="*", default=[], type=Path, help="bench run folders (CarlEgid arm)")
    parser.add_argument("--openhands", type=Path, help="the campaign's work folder (proxy.jsonl, proxy_bodies.jsonl)")
    parser.add_argument("--plan", default="", help="only the tasks of the plan's first look (e.g. ca0-rematch)")
    parser.add_argument("--tasks", default="", help="task numbers, comma separated (e.g. 06,11); default all")
    parser.add_argument("--replay", action="store_true", help="the replay estimate of agent.stable_prefix (CarlEgid)")
    parser.add_argument("--calls", action="store_true", help="also every call with an excess or a cause")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    tasks = {t.strip() for t in args.tasks.split(",") if t.strip()} or plan_tasks(args.plan)
    arms = {"carlegid": carlegid_calls(args.carlegid, tasks)}
    if args.openhands:
        arms["openhands"] = openhands_calls(args.openhands, tasks)
    report: dict = {}
    for arm, calls in arms.items():
        speed = calls[0].extra if calls else {}
        report[arm] = {"speed": speed, "tasks": summary(calls)}
    if args.replay:
        report["replay"] = replay(arms["carlegid"])
    if args.json:
        json.dump(report, sys.stdout, indent=1)
        print()
        return 0
    for arm, calls in arms.items():
        speed = report[arm]["speed"]
        print(format_summary(f"{arm}: {len(calls)} calls; prompt reading = {speed.get('A', 0):.2f} s + tokens / "
                             f"{speed.get('V', 0):,.0f} per s (fit on the clean calls)", report[arm]["tasks"]))
        print()
        if args.calls:
            print(format_calls(calls))
            print()
    if args.replay:
        print(format_replay(report["replay"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
