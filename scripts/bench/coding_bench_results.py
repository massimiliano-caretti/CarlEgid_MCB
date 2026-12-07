"""
Results of the coding benchmark (scripts/bench/run_coding_bench.py): the results file, the baseline comparison (speed
and pass gate), the summaries per category / language and the reports.
"""

from __future__ import annotations

import json
import html
import statistics
import sys
from datetime import datetime
from pathlib import Path

import bench_hygiene as hygiene
from bench_identity import fingerprint_problem
from coding_bench_tasks import Task, task_missing_toolchains

INVESTIGATE_PCT = 5.0          # slower than the baseline by more than this: worth a look
REGRESSION_PCT = 10.0          # slower than this (or passed -> failed): regression
TIME_FLOOR_S = 30.0            # slowdowns smaller than this (seconds) are noise, whatever the percentage
TIME_MIN_REPEATS = 3           # time regressions only with at least this many repeats on both sides


def load_results(path: Path) -> list[dict]:
    rows = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def latest_run_rows(rows: list[dict], label: str | None = None, exclude_run: str | None = None) -> list[dict]:
    """Rows of the most recent run (optionally with this label, optionally excluding one run)."""
    runs = [r.get("run") for r in rows if (label is None or r.get("label") == label) and r.get("run") != exclude_run]
    if not runs:
        return []
    last = max(runs)                                      # run names are timestamps (YYYYmmdd_HHMMSS)
    return [r for r in rows if r.get("run") == last]


def _by_task(rows: list[dict]) -> dict[str, dict]:
    """
    One row per task. Repeated attempts (--repeat): passed only when EVERY attempt passed (pass^k), "flaky" when the
    attempts disagree, median time/steps; "attempts" and "passes" count them. Skipped tasks are left out.
    """
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("skipped"):
            continue                                     # a task skipped for a missing toolchain is not compared
        grouped.setdefault(row.get("task", "?"), []).append(row)
    tasks: dict[str, dict] = {}
    for task, attempts in grouped.items():
        merged = dict(attempts[-1])
        passes = sum(bool(a.get("passed")) for a in attempts)
        merged["passed"] = passes == len(attempts)
        merged["flaky"] = 0 < passes < len(attempts)
        merged["passes"], merged["attempts"] = passes, len(attempts)
        if len(attempts) > 1:
            for key in ("seconds", "steps"):
                values = [a[key] for a in attempts if a.get(key) is not None]
                merged[key] = round(statistics.median(values)) if values else None
        tasks[task] = merged
    return tasks


def _skipped_tasks(rows: list[dict]) -> set[str]:
    ran = {r.get("task") for r in rows if not r.get("skipped")}
    return {r.get("task") for r in rows if r.get("skipped") and r.get("task") not in ran}


def harness_of(row: dict) -> dict:
    return row.get("harness") if isinstance(row.get("harness"), dict) else {}


def harness_changes(baseline: list[dict], current: list[dict]) -> list[str]:
    """What differs between the harness of two runs ("harness changed", "model changed"...); [] = same or unknown."""
    def first(rows: list[dict], key) -> object:
        return next((key(r) for r in rows if key(r)), None)
    changes = []
    for name, key in (("harness", lambda r: harness_of(r).get("hash")),
                      ("model", lambda r: (r.get("resolved_model"), r.get("model_digest")) if r.get("resolved_model") else None),
                      ("ollama", lambda r: r.get("ollama_version")),
                      ("scenario", lambda r: r.get("scenario") or "single turn")):    # P2-10: never the same thing
        old, new = first(baseline, key), first(current, key)
        if old and new and old != new:
            changes.append(f"{name} changed")
    return changes


def compare_runs(baseline: list[dict], current: list[dict], investigate_pct: float = INVESTIGATE_PCT,
                 regression_pct: float = REGRESSION_PCT, time_floor_s: float = TIME_FLOOR_S,
                 time_min_repeats: int = TIME_MIN_REPEATS) -> list[dict]:
    """
    Per-task comparison. verdict: ok / faster / improved / investigate / regression / not_run / flaky / new / missing /
    skipped (not_run: passed before, now its hidden tests were killed by the time budget).
    A slowdown is a regression only with >= time_min_repeats repeats on both sides and >= time_floor_s seconds.
    """
    base, cur = _by_task(baseline), _by_task(current)
    skipped = _skipped_tasks(current)
    changed = harness_changes(baseline, current)
    comparison = []
    for task in sorted(set(base) | set(cur)):
        b, c = base.get(task), cur.get(task)
        row = {"task": task, "base_passed": b.get("passed") if b else None, "cur_passed": c.get("passed") if c else None,
               "base_seconds": b.get("seconds") if b else None, "cur_seconds": c.get("seconds") if c else None,
               "base_steps": b.get("steps") if b else None, "cur_steps": c.get("steps") if c else None,
               "delta_pct": None, "verdict": "ok", "notes": list(changed)}
        if b is None or c is None:
            row["verdict"] = "new" if b is None else ("skipped" if task in skipped else "missing")
            comparison.append(row)
            continue
        if (b.get("env") or {}).get("gpu_busy") or b.get("gpu_busy"):
            row["notes"].append("baseline gpu busy")
        if (c.get("env") or {}).get("gpu_busy") or c.get("gpu_busy"):
            row["notes"].append("current gpu busy")
        if b.get("flaky"):
            row["notes"].append(f"baseline flaky {b.get('passes')}/{b.get('attempts')}")
        delta_s = None
        if b.get("seconds") and c.get("seconds") is not None:
            delta_s = c["seconds"] - b["seconds"]
            row["delta_pct"] = round(delta_s * 100.0 / b["seconds"], 1)
        repeats = min(int(b.get("attempts") or 1), int(c.get("attempts") or 1))
        slower = row["delta_pct"] is not None and delta_s >= time_floor_s
        if c.get("flaky"):
            row["verdict"] = "flaky"
            row["notes"].append(f"{c.get('passes')}/{c.get('attempts')} repeats passed")
        elif b.get("passed") and not c.get("passed") and c.get("check_not_run"):
            row["verdict"] = "not_run"                           # D10: hidden tests killed by the time budget
            row["notes"].append("hidden tests did not finish in time")
        elif b.get("passed") and not c.get("passed"):
            row["verdict"] = "regression"
            row["notes"].append("passed -> failed")
        elif not b.get("passed") and c.get("passed"):
            row["verdict"] = "improved"
        elif slower and row["delta_pct"] > regression_pct and repeats >= time_min_repeats:
            row["verdict"] = "regression"
        elif slower and row["delta_pct"] > investigate_pct:
            row["verdict"] = "investigate"
            if row["delta_pct"] > regression_pct:
                row["notes"].append(f"time: fewer than {time_min_repeats} repeats")
        elif row["delta_pct"] is not None and row["delta_pct"] < -investigate_pct:
            row["verdict"] = "faster"
        comparison.append(row)
    return comparison


def format_comparison(comparison: list[dict], baseline_name: str = "baseline", current_name: str = "current") -> str:
    def cell(value) -> str:
        return "-" if value is None else str(value)

    def status(value) -> str:
        return "-" if value is None else ("PASS" if value else "FAIL")

    header = (f"{'task':<26} {'base':>5} {'cur':>5} {'base s':>7} {'cur s':>7} {'delta':>7} "
              f"{'b.st':>5} {'c.st':>5}  verdict")
    lines = [f"Comparison: {current_name} vs {baseline_name}", header, "-" * len(header)]
    for row in comparison:
        delta = "-" if row["delta_pct"] is None else f"{row['delta_pct']:+.1f}%"
        notes = f"  ({', '.join(row['notes'])})" if row["notes"] else ""
        lines.append(f"{row['task'][:26]:<26} {status(row['base_passed']):>5} {status(row['cur_passed']):>5} "
                     f"{cell(row['base_seconds']):>7} {cell(row['cur_seconds']):>7} {delta:>7} "
                     f"{cell(row['base_steps']):>5} {cell(row['cur_steps']):>5}  {row['verdict'].upper()}{notes}")
    both = [r for r in comparison if r["base_seconds"] is not None and r["cur_seconds"] is not None]
    base_total = sum(r["base_seconds"] for r in both)
    cur_total = sum(r["cur_seconds"] for r in both)
    if base_total:
        lines.append(f"TOTAL (common tasks): {base_total} s -> {cur_total} s "
                     f"({(cur_total - base_total) * 100.0 / base_total:+.1f}%)")
    counts = {v: sum(r["verdict"] == v for r in comparison)
              for v in ("regression", "not_run", "flaky", "missing", "investigate", "improved", "faster")}
    lines.append(", ".join(f"{n} {v}" for v, n in counts.items()))
    changed = sorted({note for r in comparison for note in r["notes"] if note.endswith(" changed")})
    if changed:
        lines.append(f"NOTE: {', '.join(changed)} between the baseline and this run: differences may come from it.")
    return "\n".join(lines)


def compare_categories(baseline: list[dict], current: list[dict]) -> list[dict]:
    """
    Per category (and ALL), over the tasks BOTH runs graded (skipped rows left out): the share of attempts that passed
    on each side (comparable when the repeats differ, e.g. a --raw run x1 against a CarlEgid run x3), the share of
    tasks that passed every attempt (pass^k) and the median seconds of every attempt, failures included.
    """
    def graded(rows: list[dict]) -> dict[str, list[dict]]:
        table: dict[str, list[dict]] = {}
        for row in rows:
            if not row.get("skipped"):
                table.setdefault(row.get("task", "?"), []).append(row)
        return table

    base, cur = graded(baseline), graded(current)
    common = sorted(set(base) & set(cur))
    groups: dict[str, list[str]] = {}
    for task in common:
        category = str(cur[task][-1].get("category") or base[task][-1].get("category") or "v1")
        groups.setdefault(category, []).append(task)

    def side(table: dict[str, list[dict]], tasks: list[str]) -> dict:
        attempts = [row for task in tasks for row in table[task]]
        passes = sum(1 for row in attempts if row.get("passed"))
        return {"attempts": len(attempts), "passes": passes,
                "attempt_rate": round(passes / len(attempts), 3) if attempts else None,
                "task_rate": round(sum(all(r.get("passed") for r in table[t]) for t in tasks) / len(tasks), 3)
                if tasks else None,
                "median_s": _median([row.get("seconds") for row in attempts])}

    out = []
    for category in sorted(groups) + ["ALL"]:
        tasks = common if category == "ALL" else groups[category]
        b, c = side(base, tasks), side(cur, tasks)
        delta = (round(c["passes"] / c["attempts"] - b["passes"] / b["attempts"], 3)   # from the counts, not the
                 if b["attempts"] and c["attempts"] else None)                        # rounded rates
        out.append({"category": category, "tasks": len(tasks), "base": b, "cur": c, "attempt_rate_delta": delta})
    return out


def format_category_comparison(rows: list[dict], baseline_name: str = "baseline", current_name: str = "current") -> str:
    def pct(value) -> str:
        return "-" if value is None else f"{value * 100:.0f}%"

    lines = [f"Per category: {current_name} vs {baseline_name} (tasks graded in both runs)",
             "| category | tasks | base attempts passed | cur attempts passed | delta (points) | base pass^k | cur pass^k "
             "| base median s | cur median s |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for row in rows:
        b, c = row["base"], row["cur"]
        delta = "-" if row["attempt_rate_delta"] is None else f"{row['attempt_rate_delta'] * 100:+.0f}"
        lines.append(f"| {row['category']} | {row['tasks']} | {pct(b['attempt_rate'])} ({b['attempts']}) | "
                     f"{pct(c['attempt_rate'])} ({c['attempts']}) | {delta} | {pct(b['task_rate'])} | "
                     f"{pct(c['task_rate'])} | {b['median_s'] if b['median_s'] is not None else '-'} | "
                     f"{c['median_s'] if c['median_s'] is not None else '-'} |")
    return "\n".join(lines)


def report_comparison(baseline_rows: list[dict], current_rows: list[dict], args,
                      selected: set[str] | None = None) -> int:
    """
    Prints the comparison table; returns the gate exit code (2 when a side is missing). selected: the task keys of
    an explicitly filtered run (--task / --category / prefixes): baseline tasks outside it are not "missing".
    """
    if selected is not None:
        baseline_rows = [r for r in baseline_rows if r.get("task") in selected]
    if not baseline_rows:
        print(f"No run with label '{args.baseline}' in {getattr(args, 'results_dir', None) or 'data/bench'}/results.jsonl",
              file=sys.stderr)
        return 2
    if not current_rows:
        print("No current run to compare", file=sys.stderr)
        return 2
    # Results measured on other hardware are never compared (M1); a gate also refuses a baseline without a fingerprint
    problem = fingerprint_problem(baseline_rows[0].get("hardware"), current_rows[0].get("hardware"),
                                  strict=bool(getattr(args, "gate", False)))
    if problem:
        print(f"Comparison refused: {problem}", file=sys.stderr)
        return 2
    comparison = compare_runs(baseline_rows, current_rows, args.investigate_pct, args.regression_pct,
                              getattr(args, "time_floor_s", TIME_FLOOR_S), getattr(args, "time_min_repeats", TIME_MIN_REPEATS))
    base_name = f"{args.baseline} ({baseline_rows[0].get('run')})"
    cur_name = f"{current_rows[0].get('label') or '-'} ({current_rows[0].get('run')})"
    print("\n" + format_comparison(comparison, base_name, cur_name))
    print("\n" + format_category_comparison(compare_categories(baseline_rows, current_rows), base_name, cur_name))
    return gate_exit_code(comparison)


def gate_fails(row: dict) -> bool:
    """A regression, a task missing from this run or whose hidden tests did not finish (not_run: unconfirmed), or a
    task stable before that is flaky now."""
    return row["verdict"] in ("regression", "missing", "not_run") or (row["verdict"] == "flaky" and bool(row.get("base_passed")))


def gate_exit_code(comparison: list[dict]) -> int:
    """1 when at least one row fails the gate (gate_fails), else 0."""
    return 1 if any(gate_fails(row) for row in comparison) else 0


def _median(values: list) -> float | None:
    values = [v for v in values if isinstance(v, (int, float))]
    return round(statistics.median(values), 1) if values else None


def summarize(rows: list[dict], key: str = "category") -> list[dict]:
    """Per category (or per language: key) and an ALL line: pass rate, median time/tokens/steps, cost proxies, problems."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(str(row.get(key) or ("v1" if key == "category" else "-")), []).append(row)
    table = []
    for category in sorted(groups) + ["ALL"]:
        items = rows if category == "ALL" else groups[category]
        ran = [r for r in items if not r.get("skipped")]
        tokens = [(r.get("prompt_tokens") or 0) + (r.get("eval_tokens") or 0) for r in ran
                  if r.get("prompt_tokens") is not None or r.get("eval_tokens") is not None]
        table.append({
            "category": category, "tasks": len(items), "ran": len(ran), "skipped": len(items) - len(ran),
            "passed": sum(1 for r in ran if r.get("passed")),
            "pass_rate": round(sum(1 for r in ran if r.get("passed")) / len(ran), 3) if ran else None,
            "median_s": _median([r.get("seconds") for r in ran]),
            "median_tokens": _median(tokens), "total_tokens": sum(tokens),
            "median_steps": _median([r.get("steps") for r in ran]),
            "model_seconds": round(sum(r.get("model_seconds") or 0 for r in ran), 1),
            "tool_errors": sum(r.get("tool_errors") or 0 for r in ran),
            "timeouts": sum(1 for r in ran if r.get("timed_out")),
            "checks_not_run": sum(1 for r in ran if r.get("check_not_run")),
            "regressions": sum(r.get("regressions") or 0 for r in ran),
            "protected_violations": sum(1 for r in ran if r.get("protected_violations")),
            "out_of_scope": sum(1 for r in ran if r.get("out_of_scope")),
            "claimed_done": sum(1 for r in ran if r.get("claimed_done")),
            "false_done": sum(1 for r in ran if r.get("false_done")),
            "shell_commands": sum(r.get("shell_commands") or 0 for r in ran),
            "secrets_in_diff": sum(r.get("secrets_in_diff") or 0 for r in ran),
            "rollback_failed": sum(1 for r in ran if r.get("rollback_ok") is False),
            "patch_broken": sum(1 for r in ran if r.get("patch_applies") is False),
            "build_failed": sum(1 for r in ran if r.get("build_ok") is False),
            "peak_vram_mb": max((r.get("peak_vram_mb") or 0 for r in ran), default=0) or None,
            "peak_ram_mb": max((r.get("peak_ram_mb") or 0 for r in ran), default=0) or None,
        })
    return table


def write_html_report(path: Path, rows: list[dict], tables: dict[str, list[dict]]) -> None:
    """A small self-contained HTML report: the summary tables and one line per task."""
    def cell(value) -> str:
        return html.escape("" if value is None else str(value))

    def table(title: str, items: list[dict]) -> str:
        if not items:
            return ""
        columns = list(items[0].keys())
        head = "".join(f"<th>{cell(c)}</th>" for c in columns)
        body = "".join("<tr>" + "".join(f"<td>{cell(item.get(c))}</td>" for c in columns) + "</tr>" for item in items)
        return f"<h2>{cell(title)}</h2><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"

    task_columns = ["task", "category", "language", "passed", "check_not_run", "stop_reason", "seconds", "steps", "tool_calls",
                    "shell_commands", "regressions", "secrets_in_diff", "patch_applies", "rollback_ok", "build_ok",
                    "peak_vram_mb", "peak_ram_mb"]
    task_rows = [{c: row.get(c) for c in task_columns} for row in rows]
    parts = ["<!doctype html><html><head><meta charset='utf-8'><title>CarlEgid coding benchmark</title>",
             "<style>body{font-family:sans-serif;margin:24px}table{border-collapse:collapse;margin:8px 0 20px}"
             "td,th{border:1px solid #ccc;padding:4px 8px;font-size:13px;text-align:left}th{background:#f3f3f3}</style>",
             "</head><body><h1>CarlEgid coding benchmark</h1>",
             f"<p>{cell(datetime.now().strftime('%Y-%m-%d %H:%M'))} · {len(rows)} task rows</p>"]
    for title, items in tables.items():
        parts.append(table(title, items))
    parts.append(table("Tasks", task_rows))
    parts.append("</body></html>")
    path.write_text("".join(parts), encoding="utf-8")


def format_summary(table: list[dict], title: str = "Summary per category") -> str:
    """Markdown table of summarize()."""
    def cell(value) -> str:
        if value is None:
            return "-"
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)

    header = ("| category | tasks | passed | pass rate | median s | median tokens | total tokens | median steps | "
              "model s | tool err | timeouts | checks not run | regressions | protected | out of scope | skipped | "
              "claimed done | false done |")
    lines = [f"### {title}", "", header, "|" + "---|" * 18]
    for row in table:
        rate = "-" if row["pass_rate"] is None else f"{row['pass_rate'] * 100:.0f}%"
        lines.append(f"| {row['category']} | {row['tasks']} | {row['passed']}/{row['ran']} | {rate} | "
                     f"{cell(row['median_s'])} | {cell(row['median_tokens'])} | {row['total_tokens']} | "
                     f"{cell(row['median_steps'])} | {row['model_seconds']} | {row['tool_errors']} | {row['timeouts']} | "
                     f"{row.get('checks_not_run', 0)} | "
                     f"{row['regressions']} | {row['protected_violations']} | {row['out_of_scope']} | {row['skipped']} | "
                     f"{row.get('claimed_done', 0)} | {row.get('false_done', 0)} |")
    return "\n".join(lines)


def format_task_list(tasks: list[Task]) -> str:
    lines = [f"{'task':<36} {'category':<14} {'lang':<11} {'diff':<7} {'budget':>6}  notes"]
    for task in tasks:
        missing = task_missing_toolchains(task)
        notes = f"SKIP: missing {', '.join(missing)}" if missing else ""
        budget = task.time_budget_s if task.suite != "v1" else "-"
        lines.append(f"{task.key:<36} {task.category:<14} {str(task.spec.get('language') or '-'):<11} "
                     f"{str(task.spec.get('difficulty') or '-'):<7} {budget:>6}  {notes}")
    return "\n".join(lines)


def _print_row(result: dict) -> None:
    if result.get("skipped"):
        print(f"    SKIPPED  {result['skipped']}", flush=True)
        return
    extra = ""
    if result.get("suite") != "v1":
        tokens = (result.get("prompt_tokens") or 0) + (result.get("eval_tokens") or 0)
        extra = (f", {tokens} tokens, fix rounds {result.get('fix_rounds') or 0}"
                 + (f", {len(result['errors'])} stream errors" if result.get("errors") else "")
                 + (", TIMEOUT" if result.get("timed_out") else "")
                 + (f", {result['regressions']} regressions" if result.get("regressions") else "")
                 + (f", protected changed: {', '.join(result['protected_violations'])}"
                    if result.get("protected_violations") else "")
                 + (f", tests added: {', '.join(result['tests_added'])}" if result.get("tests_added") else "")
                 + (f", out of scope: {len(result['out_of_scope'])} files" if result.get("out_of_scope") else "")
                 + (", FALSE DONE (claimed done, hidden tests failed)" if result.get("false_done") else "")
                 + hygiene.row_notes(result))
    print(f"    {'PASSED' if result['passed'] else 'FAILED'}  {result['seconds']} s, "
          f"{result.get('steps', 0)} steps, {result.get('tool_calls', 0)} tool calls, {result.get('tool_errors', 0)} errors"
          + extra, flush=True)
