"""
Decode diet: where a coding run's GENERATED tokens go, by kind, what each kind cost in decode seconds, and the replay
estimate of agent.decode_diet (engine/coding/assist/decode_diet.py) on the recorded steps.

Reads recorded runs only (no model call, no network):

  CarlEgid   <run>/v2/<task>/traces/*.jsonl   one row per model call (`eval_count`, `durations_ns.eval_duration`,
             `thinking_chars`, `content_chars`, `tool_calls` with their arguments) and the `think` events before them
  OpenHands  <work>/proxy.jsonl + proxy_bodies.jsonl   one row per request (`generated`, `eval_s`, `thought_chars`) and
             its reply (`answer`: content and tool calls)

A call's generated tokens (eval_count) are split over its parts: a fixed structure share per tool call (the tags around
it), the rest in proportion to the parts' characters weighted by their tokens per character. The weights are a
least-squares fit on the 155 CarlEgid calls of ca0-new3arm-r1 (eval_count against the four sizes, R^2 0.99): 31 tokens
per tool call, thinking 3.6 characters per token, prose 3.3 (Italian and English), code and file text 4.0. Seconds are
tokens at the call's own measured speed (eval_count / eval_duration). The kinds:

  thinking:<reason>     the reasoning before the step, by the reason adaptive thinking gave for it
  thinking:stopped by the budget   a call the thinking budget stopped (asked again without thinking): its thinking
                        at the task's median speed (the stopped call records no eval_count)
  prose:narration       text next to tool calls, under NARRATION_CHARS in the step ("Now let me run the tests")
  prose:reasoning       longer text next to tool calls (plans, hypotheses, findings)
  answer                a reply without tool calls (a final report, or one a gate sent back)
  write:new-test / write:new-src / write:rewrite   write_file of a new test file / new source file / existing file
  edit:needed           the changed lines of an edit, both sides, plus one anchor line on each side of each change
  edit:re-sent          the rest of old_text and new_text: unchanged lines written twice (decode_diet.edit_cost)
  script                run_python / run_shell code (OpenHands: terminal commands)
  args                  every other argument (paths, test selections, queries; OpenHands' `summary` too)
  structure             the tags around each tool call

Replay (CarlEgid only, --replay): the decode seconds agent.decode_diet can save if the model follows it, per task:
  edits, prompt  every edit lean from the first (the editing tip's sentence followed every time): its re-sent part
  edits, note    only the edits after the first one that would get the note (decode_diet.worth_a_note)
  narration      the prose:narration of the turn (the same sentence)
Each with 1 anchor line per side (the rule) and, more conservative, 2. Compliance is unknown: only a GPU run tells.

Usage:
  python scripts/bench/decode_diet.py --carlegid <run> [<run> ...] [--openhands <work>] [--tasks 06,11] [--replay]
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.coding.assist import decode_diet as diet  # noqa: E402

STRUCTURE_TOKENS = 31          # <tool_call><function=...><parameter=...> ... per call (fit, module notes)
TOKENS_PER_CHAR = {"thinking": 0.274, "prose": 0.301, "answer": 0.301}
CODE_TOKENS_PER_CHAR = diet.CODE_TOKENS_PER_CHAR      # everything else: code, file text, arguments (0.252)
NARRATION_CHARS = 200          # prose of a step under this: narration
TEST_MARKERS = ("tests/", "test/", "test_", ".test.", "_test.", ".spec.")
SCRIPT_TOOLS = {"run_python": "code", "run_shell": "command"}
STOPPED = "thinking:stopped by the budget"


@dataclass
class Call:
    """One generation, split into kinds (tokens) at its measured decode speed."""
    task: str
    index: int
    tokens: float
    eval_s: float
    tools: list[str] = field(default_factory=list)
    parts: dict[str, float] = field(default_factory=dict)       # kind -> characters (structure: tokens)
    noted: bool = False                                          # an edit of it would get the note (worth_a_note)
    resent_conservative: float = 0.0                             # re-sent characters with 2 anchor lines per side

    @property
    def tok_s(self) -> float:
        return self.tokens / self.eval_s if self.eval_s > 0 else 0.0

    def split(self) -> dict[str, float]:
        """kind -> tokens: the structure share first, the rest in proportion to the weighted characters."""
        structure = min(float(self.tokens), self.parts.get("structure", 0.0))
        weighted = {k: v * TOKENS_PER_CHAR.get(k.split(":")[0], CODE_TOKENS_PER_CHAR)
                    for k, v in self.parts.items() if k != "structure" and v > 0}
        rest, total = self.tokens - structure, sum(weighted.values())
        out = {"structure": structure} if structure else {}
        if total <= 0:
            if rest > 0:
                out["structure"] = out.get("structure", 0.0) + rest
            return out
        for kind, value in weighted.items():
            out[kind] = rest * value / total
        return out

    def seconds(self) -> dict[str, float]:
        speed = self.tok_s
        return {k: (v / speed if speed else 0.0) for k, v in self.split().items()}


def is_test(path: str) -> bool:
    low = (path or "").lower()
    return any(marker in low for marker in TEST_MARKERS)


def tool_parts(name: str, arguments: dict, known: set[str], call: Call | None = None) -> dict[str, float]:
    """Characters by kind of one tool call's arguments; `known` = files that exist (read or written in the turn)."""
    parts: dict[str, float] = defaultdict(float)
    args = arguments if isinstance(arguments, dict) else {}
    path = str(args.get("path") or "")
    if name == "write_file":
        kind = "write:rewrite" if path in known else ("write:new-test" if is_test(path) else "write:new-src")
        parts[kind] += len(str(args.get("content") or ""))
        parts["args"] += len(path)
        known.add(path)
        return parts
    if name in diet.EDIT_TOOLS:
        cost = diet.call_cost(name, args)
        parts["edit:needed"] += cost.needed_chars
        parts["edit:re-sent"] += cost.excess_chars
        parts["args"] += len(path)
        if call is not None:
            call.noted = call.noted or diet.worth_a_note(cost)
            call.resent_conservative += diet.call_cost(name, args, anchors=2).excess_chars
        return parts
    if name in SCRIPT_TOOLS:
        parts["script"] += len(str(args.get(SCRIPT_TOOLS[name]) or ""))
        parts["args"] += sum(len(str(v)) for k, v in args.items() if k != SCRIPT_TOOLS[name])
        return parts
    if name == "read_file":
        known.add(path)
        known.update(str(extra) for extra in args.get("paths") or [])
    parts["args"] += sum(len(v) if isinstance(v, str) else len(json.dumps(v, ensure_ascii=False))
                         for v in args.values())
    return parts


def _reason(text: str) -> str:
    """A think event's reason ("think on: <reason>"), grouped."""
    reason = text.split(": ", 1)[1] if ": " in text else text
    return "re-plan after quick steps" if reason.startswith("re-plan after") else reason


def carlegid_calls(run_dirs: list[Path], tasks: set[str] | None = None) -> list[Call]:
    """Every model call of the runs' traces."""
    calls: list[Call] = []
    for run in run_dirs:
        for task_dir in sorted((run / "v2").glob("*")):
            if tasks and task_dir.name.split("_")[0] not in tasks:
                continue
            for trace in sorted((task_dir / "traces").glob("*.jsonl")):
                calls.extend(_trace_calls(task_dir.name, trace))
    return calls


def _trace_calls(task: str, trace: Path) -> list[Call]:
    out: list[Call] = []
    stopped: list[dict] = []
    known: set[str] = set()
    reason = ""
    for line in trace.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("type") == "event" and row.get("kind") == "think":
            reason = _reason(str(row.get("text") or ""))
        if row.get("type") != "call":
            continue
        tokens = int(row.get("eval_count") or 0)
        eval_s = float((row.get("durations_ns") or {}).get("eval_duration") or 0) / 1e9
        if tokens <= 0 or eval_s <= 0:
            if row.get("think") and row.get("thinking_chars"):
                stopped.append(row)                          # stopped by the thinking budget, asked again
            continue
        call = Call(task=task, index=int(row.get("call") or 0), tokens=tokens, eval_s=eval_s)
        tool_calls = row.get("tool_calls") or []
        parts: dict[str, float] = defaultdict(float)
        if row.get("think") and row.get("thinking_chars"):
            parts[f"thinking:{reason or 'unknown'}"] += float(row["thinking_chars"])
        content = float(row.get("content_chars") or 0)
        if tool_calls:
            parts["prose:narration" if content < NARRATION_CHARS else "prose:reasoning"] += content
        else:
            parts["answer"] += content
        for tool in tool_calls:
            call.tools.append(str(tool.get("name")))
            for kind, chars in tool_parts(str(tool.get("name")), tool.get("arguments") or {}, known, call).items():
                parts[kind] += chars
            parts["structure"] += STRUCTURE_TOKENS
        call.parts = dict(parts)
        out.append(call)
    speed = statistics.median(c.tok_s for c in out) if out else 0.0
    for row in stopped:                                      # at the task's median speed
        tokens = float(row["thinking_chars"]) * TOKENS_PER_CHAR["thinking"]
        out.append(Call(task=task, index=int(row.get("call") or 0), tokens=tokens,
                        eval_s=tokens / speed if speed else 0.0, parts={STOPPED: float(row["thinking_chars"])}))
    return out


def openhands_calls(work: Path, tasks: set[str] | None = None) -> list[Call]:
    """OpenHands' requests through the bench proxy, with their replies."""
    def rows_of(name: str) -> list[dict]:
        return [json.loads(line) for line in (work / name).read_text(encoding="utf-8").splitlines() if line]
    known: dict[str, set[str]] = defaultdict(set)
    out: list[Call] = []
    for n, (row, body) in enumerate(zip(rows_of("proxy.jsonl"), rows_of("proxy_bodies.jsonl"))):
        task = str(row.get("task") or "").split("/")[-1]
        tokens, eval_s = int(row.get("generated") or 0), float(row.get("eval_s") or 0)
        if (tasks and task.split("_")[0] not in tasks) or tokens <= 0 or eval_s <= 0:
            continue
        answer = body.get("answer") or {}
        call = Call(task=task, index=n, tokens=tokens, eval_s=eval_s)
        parts: dict[str, float] = defaultdict(float)
        if row.get("thought_chars"):
            parts["thinking:openhands"] += float(row["thought_chars"])
        tool_calls = answer.get("tool_calls") or []
        content = answer.get("content") or ""
        size = len(content if isinstance(content, str) else json.dumps(content))
        parts[("prose:narration" if size < NARRATION_CHARS else "prose:reasoning") if tool_calls else "answer"] += size
        for tool in tool_calls:
            function = tool.get("function") or {}
            try:
                args = json.loads(function.get("arguments") or "{}")
            except (TypeError, ValueError):
                args = {}
            call.tools.append(str(function.get("name") or ""))
            for kind, chars in _openhands_parts(str(function.get("name") or ""), args, known[task], call).items():
                parts[kind] += chars
            parts["structure"] += STRUCTURE_TOKENS
        call.parts = dict(parts)
        out.append(call)
    return out


def _openhands_parts(name: str, args: dict, known: set[str], call: Call) -> dict[str, float]:
    """OpenHands' file_editor / terminal arguments mapped onto the same kinds."""
    if name == "file_editor":
        command, path = str(args.get("command") or ""), str(args.get("path") or "")
        if command == "create":
            return tool_parts("write_file", {"path": path, "content": args.get("file_text") or ""}, known)
        if command == "str_replace":
            return tool_parts("edit_file", {"path": path, "old_text": args.get("old_str") or "",
                                            "new_text": args.get("new_str") or ""}, known, call)
        if command == "insert":
            return {"edit:needed": float(len(str(args.get("new_str") or ""))), "args": float(len(path))}
        known.add(path)
        return {"args": float(sum(len(str(v)) for v in args.values()))}
    if name == "terminal":
        return {"script": float(len(str(args.get("command") or ""))),
                "args": float(sum(len(str(v)) for k, v in args.items() if k != "command"))}
    return {"args": float(sum(len(str(v)) for v in args.values()))}


# --------------------------------------------------------------------------- #
# Tables and the replay
# --------------------------------------------------------------------------- #

def family(kind: str) -> str:
    """The row a kind is reported under (thinking reasons are grouped in a second table)."""
    return "thinking" if kind.startswith("thinking:") else kind


def totals(calls: list[Call], key=family) -> dict[str, list[float]]:
    """key(kind) -> [tokens, seconds]."""
    table: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for call in calls:
        seconds = call.seconds()
        for kind, tokens in call.split().items():
            row = table[key(kind)]
            row[0] += tokens
            row[1] += seconds[kind]
    return dict(table)


def replay(calls: list[Call]) -> dict[str, dict[str, float]]:
    """task -> seconds agent.decode_diet can save if followed: edits_prompt, edits_note, narration (+ _2 = 2 anchors)."""
    out: dict[str, dict[str, float]] = {}
    for task in sorted({c.task for c in calls}):
        row = defaultdict(float)
        noted = False
        for call in sorted((c for c in calls if c.task == task), key=lambda c: c.index):
            split, speed = call.split(), call.tok_s or 1.0
            resent = split.get("edit:re-sent", 0.0)
            ratio = call.resent_conservative / call.parts["edit:re-sent"] if call.parts.get("edit:re-sent") else 0.0
            row["edits_prompt"] += resent / speed
            row["edits_prompt_2"] += resent * ratio / speed
            if noted:
                row["edits_note"] += resent / speed
                row["edits_note_2"] += resent * ratio / speed
            noted = noted or call.noted
            row["narration"] += split.get("prose:narration", 0.0) / speed
            row["decode"] += call.tokens / speed
        out[task] = dict(row)
    return out


def format_table(title: str, table: dict[str, list[float]], tasks: int) -> str:
    total_tokens = sum(v[0] for v in table.values()) or 1.0
    total_s = sum(v[1] for v in table.values())
    lines = [f"### {title}", "", "| kind | tokens | share | decode s | s per task |", "|---|---:|---:|---:|---:|"]
    for kind, (tokens, seconds) in sorted(table.items(), key=lambda item: -item[1][1]):
        lines.append(f"| {kind} | {tokens:,.0f} | {100 * tokens / total_tokens:.0f}% | {seconds:,.1f} | "
                     f"{seconds / max(1, tasks):.1f} |")
    lines.append(f"| **total** | {total_tokens:,.0f} | 100% | {total_s:,.1f} | {total_s / max(1, tasks):.1f} |")
    return "\n".join(lines)


def format_replay(rows: dict[str, dict[str, float]]) -> str:
    keys = ("decode", "edits_prompt", "edits_prompt_2", "edits_note", "edits_note_2", "narration")
    lines = ["### Replay of agent.decode_diet (decode seconds saved if followed)", "",
             "| task | decode s | edits, prompt | (2 anchors) | edits, note only | (2 anchors) | narration |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for task, row in rows.items():
        lines.append(f"| {task} | " + " | ".join(f"{row.get(k, 0.0):.1f}" for k in keys) + " |")
    total = {k: sum(r.get(k, 0.0) for r in rows.values()) for k in keys}
    lines.append("| **total** | " + " | ".join(f"{total[k]:.1f}" for k in keys) + " |")
    lines.append("| **per task** | " + " | ".join(f"{total[k] / max(1, len(rows)):.1f}" for k in keys) + " |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--carlegid", nargs="*", default=[], type=Path, help="bench run folders (CarlEgid arm)")
    parser.add_argument("--openhands", type=Path, help="the campaign's work folder (proxy.jsonl, proxy_bodies.jsonl)")
    parser.add_argument("--tasks", default="", help="task numbers, comma separated (e.g. 06,11); default all")
    parser.add_argument("--replay", action="store_true", help="the replay estimate of agent.decode_diet (CarlEgid)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    tasks = {t.strip() for t in args.tasks.split(",") if t.strip()} or None
    arms = {"carlegid": carlegid_calls(args.carlegid, tasks)}
    if args.openhands:
        arms["openhands"] = openhands_calls(args.openhands, tasks)
    report: dict = {}
    for arm, calls in arms.items():
        report[arm] = {"tasks": len({c.task for c in calls}), "calls": len(calls), "kinds": totals(calls),
                       "thinking": totals(calls, key=lambda k: k if k.startswith("thinking:") else "-")}
    if args.replay:
        report["replay"] = replay(arms["carlegid"])
    if args.json:
        json.dump(report, sys.stdout, indent=1)
        print()
        return 0
    for arm in arms:
        data = report[arm]
        print(format_table(f"{arm}: {data['calls']} calls, {data['tasks']} tasks", data["kinds"], data["tasks"]))
        print()
        thinking = {k: v for k, v in data["thinking"].items() if k != "-"}
        print(format_table(f"{arm}: thinking by reason", thinking, data["tasks"]))
        print()
    if args.replay:
        print(format_replay(report["replay"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
