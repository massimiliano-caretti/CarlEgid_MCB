"""
Where the generated tokens of CarlEgid coding turns go, and which steps were avoidable.

profile_runs.py answers "which phase took the time" (prefill, generation, tools, verification...). On a local model
generation usually dominates, so this report answers the next question: WHAT did the model spend its generated
tokens on, and which of those steps a leaner turn would not have needed. It reads the same sources (read-only):

  --label L [--run R]   a coding-benchmark run (data/bench/runs/<run>/v2/<task>/traces/*.jsonl)
  --dir PATH            one task folder, or a run folder (every task folder below it)
  --chat ID             a chat of the engine (task store + data/traces/<chat>/), --data-dir for another engine

What it computes, per turn and in total (traces needed: the benchmark records them with trace mode "always"):
  - generation seconds and tokens per "product" of a model call: a tool call (by tool name), a text answer, or a
    harness call (any call kind other than "step": analysis, compaction, review...)
  - harness overhead: generation spent in harness calls plus in update_working_memory steps
  - avoidable-step patterns, each with its count and the generation seconds of the steps that produced them:
      debug_script     run_python / python_session code that mostly prints (an exploration probe, not a change)
      reread           read_file of the same path and range again with no change to that file in between
      test_rerun       a test run with no change to any file since the previous test run
      shell_for_tool   run_shell doing what a dedicated tool does (cat/head/tail/ls/find/grep/pytest...)
      rewrite          write_file over a file that was read before (whole-file rewrite instead of an edit)
      failed_call      a tool call that failed (not a denied permission)
  - steps before the first change (how long the turn explored before acting)
A step is counted once per pattern; seconds of a call with several tool calls are split evenly among them.

The coding benchmark (scripts/bench/run_coding_bench.py, unless --no-waste-report) writes this report for every run
it finishes: data/bench/runs/<run>/waste.json (these numbers plus the run's pass rate and passed / ran) and waste.md,
and the run's totals (waste_totals) go to record.json under "waste", compared with the baseline run's when there is one.

Usage:
    python scripts/bench/waste_report.py --label full-v2-20261007
    python scripts/bench/waste_report.py --dir data/bench/runs/20261007_031741 --json waste.json
    python scripts/bench/waste_report.py --chat 5f1c... [--data-dir data]
Output: a Markdown report (stdout, or --out FILE); --json also writes the numbers.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from engine.coding.strategies.probe_scripts import SCRIPT_TOOLS, is_debug_script  # noqa: E402,F401  (same rule as the nudge)
from scripts.bench.profile_runs import (  # noqa: E402
    RESULTS_DIR, Turn, _is_task_dir, load_chat, load_dir, load_label, load_task_dir,
)

PATTERNS = ("debug_script", "reread", "test_rerun", "shell_for_tool", "rewrite", "failed_call")
PATTERN_TITLES = {
    "debug_script": "Debug scripts (run_python that mostly prints)",
    "reread": "Same file and range read again, unchanged",
    "test_rerun": "Tests run again with no change in between",
    "shell_for_tool": "run_shell instead of a dedicated tool",
    "rewrite": "Whole-file rewrite of a file already read",
    "failed_call": "Failed tool calls",
}
WRITE_TOOLS = frozenset({"write_file", "edit_file", "multi_edit", "apply_patch", "replace_symbol", "refactor"})
TEST_TOOLS = frozenset({"run_tests"})
HARNESS_TOOLS = frozenset({"update_working_memory", "update_todos"})
# first word of a run_shell command that a dedicated tool covers (read_file, list_directory, find_files, search_code)
SHELL_TOOL_COMMANDS = frozenset({"cat", "head", "tail", "less", "ls", "tree", "find", "grep", "rg", "egrep", "wc"})
SHELL_TEST_RE = re.compile(r"^(python3?\s+-m\s+)?pytest\b|^npm\s+(run\s+)?test\b|^go\s+test\b|^cargo\s+test\b")
# run_shell commands that may change files (conservative: they end a "no change" window)
SHELL_WRITE_RE = re.compile(r"(^|[\s;&|])(sed\s+-i|mv|cp|rm|touch|patch|tee|git\s+(apply|checkout|restore|reset|stash|mv|rm))\b|>")


@dataclass
class ToolUse:
    """One tool call of a step, with its share of the step's generation and its outcome."""
    step: int
    name: str
    arguments: dict
    gen_s: float
    tokens: float
    ok: bool | None = None
    denied: bool = False
    patterns: list[str] = field(default_factory=list)


@dataclass
class WasteProfile:
    name: str
    meta: dict = field(default_factory=dict)
    gen_s: float = 0.0
    tokens: int = 0
    calls: int = 0
    product: dict[str, dict] = field(default_factory=dict)       # product -> {calls, gen_s, tokens}
    patterns: dict[str, dict] = field(default_factory=dict)      # pattern -> {count, gen_s}
    steps_before_change: int | None = None
    steps: int = 0


# --------------------------------------------------------------------------- #
# Reading the trace
# --------------------------------------------------------------------------- #

def _arguments(value) -> dict:
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _add(table: dict, key: str, gen_s: float, tokens: float = 0.0, count: int = 1) -> None:
    item = table.setdefault(key, {"calls": 0, "gen_s": 0.0, "tokens": 0.0})
    item["calls"] += count
    item["gen_s"] += gen_s
    item["tokens"] += tokens


def tool_uses(turn: Turn, profile: WasteProfile) -> list[ToolUse]:
    """
    The tool calls of the turn in order, from the trace: every model call record (with its generation time) and
    the tool records that follow it (outcome). Harness calls and text answers are counted in profile.product.
    """
    uses: list[ToolUse] = []
    pending: list[ToolUse] = []
    step = 0
    for record in turn.traces:
        kind = record.get("type")
        if kind == "call":
            durations = record.get("durations_ns") or {}
            gen_s = (durations.get("eval_duration") or 0) / 1e9
            tokens = record.get("eval_count") or 0
            profile.calls += 1
            profile.gen_s += gen_s
            profile.tokens += tokens
            calls = [c for c in record.get("tool_calls") or [] if isinstance(c, dict)]
            call_kind = record.get("kind") or "step"
            if call_kind != "step":
                _add(profile.product, f"harness:{call_kind}", gen_s, tokens)
                continue
            step += 1
            if not calls:
                _add(profile.product, "answer text" if record.get("content_chars") else "empty", gen_s, tokens)
                continue
            share, token_share = gen_s / len(calls), tokens / len(calls)
            for call in calls:
                use = ToolUse(step, str(call.get("name") or "?"), _arguments(call.get("arguments")), share, token_share)
                product = f"harness:{use.name}" if use.name in HARNESS_TOOLS else f"tool:{use.name}"
                _add(profile.product, product, share, token_share)
                uses.append(use)
                pending.append(use)
        elif kind == "tool":
            name = record.get("name")
            match = next((u for u in pending if u.name == name), None)
            if match is not None:
                pending.remove(match)
                match.ok = record.get("ok")
                match.denied = bool(record.get("denied"))
    profile.steps = step
    return uses


# --------------------------------------------------------------------------- #
# Patterns
# --------------------------------------------------------------------------- #

def _shell_words(command: str) -> list[str]:
    try:
        return shlex.split(command or "")
    except ValueError:
        return (command or "").split()


def shell_kind(command: str) -> str | None:
    """'tool' for a command a dedicated tool covers, 'test' for a test run, 'write' if it may change files."""
    text = (command or "").strip()
    if SHELL_WRITE_RE.search(text):
        return "write"
    if SHELL_TEST_RE.search(text):
        return "test"
    words = _shell_words(text)
    if words and words[0] in SHELL_TOOL_COMMANDS and not any(sep in text for sep in ("|", "&&", ";")):
        return "tool"
    return None


def _path(arguments: dict) -> str:
    return str(arguments.get("path") or "").strip().lstrip("./")


def mark_patterns(uses: list[ToolUse]) -> int | None:
    """Sets ToolUse.patterns; returns the number of steps before the first change (None: no change)."""
    reads: set[tuple] = set()          # (path, start_line, max_lines) read since the last change of that path
    read_paths: set[str] = set()
    changed_since_test = True
    first_change: int | None = None
    for use in uses:
        args = use.arguments
        if use.ok is False and not use.denied:
            use.patterns.append("failed_call")
        if use.name in SCRIPT_TOOLS and is_debug_script(str(args.get("code") or "")):
            use.patterns.append("debug_script")
        if use.name == "read_file":
            key = (_path(args), args.get("start_line") or 1, args.get("max_lines"))
            if key in reads and use.ok is not False:
                use.patterns.append("reread")
            reads.add(key)
            read_paths.add(key[0])
        kind = shell_kind(str(args.get("command") or "")) if use.name == "run_shell" else None
        if kind == "tool":
            use.patterns.append("shell_for_tool")
        is_test = use.name in TEST_TOOLS or kind == "test"
        if is_test:
            if not changed_since_test:
                use.patterns.append("test_rerun")
            changed_since_test = False
        changes = use.ok is not False and (use.name in WRITE_TOOLS or kind == "write" or use.name in SCRIPT_TOOLS)
        if use.name == "write_file" and _path(args) in read_paths:
            use.patterns.append("rewrite")
        if changes:
            changed_since_test = True
            path = _path(args)
            reads = {key for key in reads if path and key[0] != path} if use.name in WRITE_TOOLS else set()
            if first_change is None and (use.name in WRITE_TOOLS or kind == "write"):
                first_change = use.step
    return None if first_change is None else first_change - 1


def profile_turn(turn: Turn) -> WasteProfile:
    profile = WasteProfile(name=turn.name, meta=turn.meta)
    uses = tool_uses(turn, profile)
    profile.steps_before_change = mark_patterns(uses)
    for use in uses:
        for pattern in use.patterns:
            item = profile.patterns.setdefault(pattern, {"count": 0, "gen_s": 0.0})
            item["count"] += 1
            item["gen_s"] += use.gen_s
    return profile


def merge(profiles: list[WasteProfile]) -> WasteProfile:
    total = WasteProfile(name="total")
    for profile in profiles:
        total.gen_s += profile.gen_s
        total.tokens += profile.tokens
        total.calls += profile.calls
        total.steps += profile.steps
        for key, item in profile.product.items():
            _add(total.product, key, item["gen_s"], item["tokens"], item["calls"])
        for key, item in profile.patterns.items():
            merged = total.patterns.setdefault(key, {"count": 0, "gen_s": 0.0})
            merged["count"] += item["count"]
            merged["gen_s"] += item["gen_s"]
    return total


def harness_seconds(profile: WasteProfile) -> float:
    return sum(item["gen_s"] for key, item in profile.product.items() if key.startswith("harness:"))


def avoidable_seconds(profile: WasteProfile) -> float:
    """Upper bound of the avoidable generation: patterns (a step counted once even with several patterns
    is approximated by the sum, capped at the total) plus the harness overhead."""
    patterns = sum(item["gen_s"] for key, item in profile.patterns.items() if key != "failed_call")
    return min(profile.gen_s, patterns + harness_seconds(profile))


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def _pct(part: float, whole: float) -> str:
    return f"{100 * part / whole:.0f}%" if whole else "-"


def _outcome(meta: dict) -> str:
    if "passed" not in meta:
        return str(meta.get("status") or "-")
    return "pass" if meta.get("passed") else ("fail (time)" if meta.get("stop_status") == "user_stop" else "fail")


def format_report(profiles: list[WasteProfile], title: str, top: int = 15) -> str:
    total = merge(profiles)
    lines = [f"# {title}", ""]
    if not total.calls:
        lines.append("No model call in the traces (trace mode off?): nothing to analyse.")
        return "\n".join(lines) + "\n"
    harness = harness_seconds(total)
    lines += [
        f"Turns: {len(profiles)} - model calls: {total.calls} - steps: {total.steps} - generation: "
        f"{total.gen_s:.0f} s, {total.tokens} tokens ({total.tokens / total.gen_s:.1f} tokens/s)" if total.gen_s else
        f"Turns: {len(profiles)} - model calls: {total.calls}",
        "",
        f"- Harness overhead (calls the harness asks for, working memory/todos): {harness:.0f} s "
        f"({_pct(harness, total.gen_s)} of the generation)",
        f"- Avoidable generation, upper bound (patterns + harness overhead): {avoidable_seconds(total):.0f} s "
        f"({_pct(avoidable_seconds(total), total.gen_s)})",
        "",
        "## What the generated tokens produced",
        "",
        "| Product | Calls | Generation s | Share | Tokens | Tokens per call |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    products = sorted(total.product.items(), key=lambda kv: -kv[1]["gen_s"])
    for key, item in products[:top]:
        per_call = item["tokens"] / item["calls"] if item["calls"] else 0
        lines.append(f"| {key} | {item['calls']} | {item['gen_s']:.0f} | {_pct(item['gen_s'], total.gen_s)} | "
                     f"{item['tokens']:.0f} | {per_call:.0f} |")
    lines += ["", "## Avoidable-step patterns", "", "| Pattern | Steps | Generation s | Share |", "|---|---:|---:|---:|"]
    for key in PATTERNS:
        item = total.patterns.get(key, {"count": 0, "gen_s": 0.0})
        lines.append(f"| {PATTERN_TITLES[key]} | {item['count']} | {item['gen_s']:.0f} | {_pct(item['gen_s'], total.gen_s)} |")
    lines += ["", "## Per turn", "",
              "| Turn | Outcome | Steps | Steps before the first change | Generation s | Harness | Avoidable | Top pattern |",
              "|---|---|---:|---:|---:|---:|---:|---|"]
    for profile in profiles:
        top_pattern = max(profile.patterns.items(), key=lambda kv: kv[1]["gen_s"], default=None)
        top_text = f"{top_pattern[0]} ({top_pattern[1]['count']}, {top_pattern[1]['gen_s']:.0f} s)" if top_pattern else "-"
        before = "-" if profile.steps_before_change is None else str(profile.steps_before_change)
        lines.append(f"| {profile.name} | {_outcome(profile.meta)} | {profile.steps} | {before} | {profile.gen_s:.0f} | "
                     f"{_pct(harness_seconds(profile), profile.gen_s)} | {_pct(avoidable_seconds(profile), profile.gen_s)} | "
                     f"{top_text} |")
    return "\n".join(lines) + "\n"


def report_json(profiles: list[WasteProfile]) -> dict:
    def numbers(profile: WasteProfile) -> dict:
        return {"name": profile.name, "outcome": _outcome(profile.meta), "calls": profile.calls, "steps": profile.steps,
                "gen_s": round(profile.gen_s, 1), "tokens": profile.tokens, "product": profile.product,
                "patterns": profile.patterns, "steps_before_change": profile.steps_before_change,
                "harness_s": round(harness_seconds(profile), 1), "avoidable_s": round(avoidable_seconds(profile), 1)}
    return {"total": numbers(merge(profiles)), "turns": [numbers(p) for p in profiles]}


# --------------------------------------------------------------------------- #
# One benchmark run: waste.json / waste.md next to its pass rate (run_coding_bench.finish_run)
# --------------------------------------------------------------------------- #

def _share(part: float, whole: float) -> float | None:
    return round(part / whole, 4) if whole else None


def waste_totals(profiles: list[WasteProfile]) -> dict:
    """The few run numbers kept in record.json and compared with the baseline run (shares are of the generation)."""
    total = merge(profiles)
    turns = len(profiles)
    harness, avoidable = harness_seconds(total), avoidable_seconds(total)
    return {"turns": turns, "calls": total.calls, "steps": total.steps, "gen_s": round(total.gen_s, 1),
            "tokens": total.tokens, "gen_s_per_turn": round(total.gen_s / turns, 1) if turns else None,
            "tokens_per_turn": round(total.tokens / turns, 1) if turns else None,
            "harness_s": round(harness, 1), "harness_share": _share(harness, total.gen_s),
            "avoidable_s": round(avoidable, 1), "avoidable_share": _share(avoidable, total.gen_s),
            "patterns": {key: total.patterns.get(key, {}).get("count", 0) for key in PATTERNS}}


def load_run_turns(run_dir: Path, rows: list[dict] | tuple = (), results_dir: Path | None = None) -> list[Turn]:
    """
    The traced turns of a benchmark run folder (profile_runs.load_dir), each named and described by the result row
    whose "artifacts" is its folder (relative to results_dir, as run_coding_bench writes it), when there is one.
    """
    by_folder: dict[Path, dict] = {}
    for row in rows:
        artifacts = row.get("artifacts") if isinstance(row, dict) else None
        if not artifacts:
            continue
        path = Path(artifacts)
        if not path.is_absolute() and results_dir is not None:
            path = Path(results_dir) / path
        by_folder[path.resolve()] = row
    run_dir = Path(run_dir)                # the folders profile_runs.load_dir walks
    folders = [run_dir] if _is_task_dir(run_dir) else \
        [p for p in sorted(run_dir.rglob("*")) if p.is_dir() and _is_task_dir(p)]
    turns = []
    for folder in folders:
        row = by_folder.get(folder.resolve())
        turn = load_task_dir(folder, row)
        if row and row.get("repeat"):
            turn.name = f"{turn.name}#{row['repeat']}"
        if turn.traces:
            turns.append(turn)
    return turns


def write_run_report(run_dir: Path, rows: list[dict], results_dir: Path | None = None) -> dict | None:
    """
    Writes run_dir/waste.json (report_json, the run's pass rate and waste_totals) and run_dir/waste.md; returns the
    totals, None when no task folder of the run has traces (nothing written). Reads only the run's own folder.
    """
    run_dir = Path(run_dir)
    turns = load_run_turns(run_dir, rows, results_dir)
    if not turns:
        return None
    profiles = [profile_turn(t) for t in turns]
    ran = [r for r in rows if not r.get("skipped")]
    passed = sum(bool(r.get("passed")) for r in ran)
    totals = waste_totals(profiles)
    label = next((r.get("label") for r in rows if r.get("label")), None)
    data = {"run": run_dir.name, "label": label, "pass_rate": round(passed / len(ran), 4) if ran else None,
            "passed": passed, "ran": len(ran), "summary": totals, **report_json(profiles)}
    (run_dir / "waste.json").write_text(json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8")
    title = f"Waste report: run {run_dir.name} ({label or '-'}), {passed}/{len(ran)} passed"
    (run_dir / "waste.md").write_text(format_report(profiles, title), encoding="utf-8")
    return totals


def format_totals_line(totals: dict) -> str:
    """One line for the end of a benchmark run."""
    def pct(name: str) -> str:
        value = totals.get(name)
        return "-" if value is None else f"{100 * value:.0f}%"
    return (f"WASTE: avoidable generation {pct('avoidable_share')} at most ({totals.get('avoidable_s')} of "
            f"{totals.get('gen_s')} s), harness overhead {pct('harness_share')}, {totals.get('turns')} traced turn(s) "
            f"(waste.md / waste.json)")


WASTE_COMPARED = ("avoidable_share", "harness_share", "gen_s_per_turn", "tokens_per_turn")


def compare_totals(base: dict | None, current: dict, title: str) -> str:
    """The waste totals of the baseline run and of this one side by side (informative: never a gate)."""
    if not base:
        return f"{title}: the baseline run has no waste numbers (recorded before waste.json existed, or no traces)"
    lines = [title, "| Metric | Baseline | Current | Change |", "|---|---:|---:|---:|"]
    for name in WASTE_COMPARED + tuple(f"patterns.{key}" for key in PATTERNS):
        if name.startswith("patterns."):
            key = name.split(".", 1)[1]
            old, new = (base.get("patterns") or {}).get(key), (current.get("patterns") or {}).get(key)
        else:
            old, new = base.get(name), current.get(name)
        change = f"{new - old:+.4g}" if isinstance(old, (int, float)) and isinstance(new, (int, float)) else "-"
        lines.append(f"| {name} | {'-' if old is None else old} | {'-' if new is None else new} | {change} |")
    return "\n".join(lines)


def run_totals(run_dir: Path) -> dict | None:
    """The waste totals a run recorded (record.json "waste", else waste.json "summary"); None when it has none."""
    for name, key in (("record.json", "waste"), ("waste.json", "summary")):
        try:
            value = json.loads((Path(run_dir) / name).read_text(encoding="utf-8")).get(key)
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(value, dict):
            return value
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="What the generated tokens of CarlEgid coding turns were spent on")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--label", help="benchmark label (latest run with it)")
    source.add_argument("--dir", help="a benchmark task folder or run folder")
    source.add_argument("--chat", help="conversation id (task store + traces)")
    parser.add_argument("--run", help="with --label: this run instead of the latest")
    parser.add_argument("--data-dir", default=str(PROJECT_DIR / "data"), help="with --chat: data folder of the engine")
    parser.add_argument("--results-dir", default=str(RESULTS_DIR), help="with --label: folder of results.jsonl")
    parser.add_argument("--top", type=int, default=15, help="products listed")
    parser.add_argument("--out", help="write the Markdown report here (default: stdout)")
    parser.add_argument("--json", metavar="FILE", help="also write the numbers as JSON")
    args = parser.parse_args(argv)
    if args.label is not None:
        turns = load_label(args.label, args.run, Path(args.results_dir))
        title = f"Waste report: benchmark '{args.label}'" + (f" run {args.run}" if args.run else "")
    elif args.dir:
        turns = load_dir(Path(args.dir))
        title = f"Waste report: {args.dir}"
    else:
        turns = load_chat(args.chat, Path(args.data_dir))
        title = f"Waste report: chat {args.chat}"
    turns = [t for t in turns if t.traces]
    if not turns:
        print("No turn with traces found for this source", file=sys.stderr)
        return 2
    profiles = [profile_turn(t) for t in turns]
    report = format_report(profiles, title, args.top)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"Report written to {args.out}")
    else:
        print(report)
    if args.json:
        Path(args.json).write_text(json.dumps(report_json(profiles), indent=2, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
