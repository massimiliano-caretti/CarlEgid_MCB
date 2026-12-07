"""
Report of the settings A/B arms measured by scripts/bench/coding_staging_ab.py (DIR/bench: arms.jsonl, results.jsonl, the
runs' artifacts, live_chats.jsonl).

    python scripts/bench/coding_staging_ab.py report --root DIR [ARM ...] [--json FILE]

Per arm (its latest non-dry run): tasks, passed, pass rate, median turn seconds, and what the switches act on, read
from each task's turn trace and Run page (run.json):
  first_step_s      seconds from the request to the start of the first step call (the work before step 1)
  localization_s    the localization's own seconds (trace event "localization"); picks = turns whose localization
                    used the model's picks (its sources name "model")
  prefetch          turns with a failing-test pre-fetch (trace event "failing_test_prefetch")
  probes / nudges   print-only debug scripts written (engine/coding/strategies/probe_scripts.py's rule on the step
                    calls' tool calls) and probe_nudge / probe_cap events
  architect         turns handed from the architect to the editor (trace event "architect_editor")
  proofs            red/green verdicts of the Run page's proof block (red_green: proven = effective / unproven /
                    ineffective tests);
                    no_red_notes = turns where the finish gate asked for red then green (reproduction "end_no_red")
Then each arm against its baseline arm on the SAME (task, repeat) pairs: pass both / only this arm / only the
baseline, and the median of the per-task time differences. A row whose turn overlapped a chat on the live CarlEgid
(live_chats.jsonl) keeps its pass / fail but not its time.
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
for _folder in (PROJECT_DIR, PROJECT_DIR / "scripts" / "bench"):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))

LOCALIZATION = re.compile(r"in ([\d.]+) s \(([^)]*)\)")


def _jsonl(path: Path) -> list[dict]:
    rows = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows


def _walk(value, key: str):
    """Every value stored under `key` anywhere in a JSON document."""
    if isinstance(value, dict):
        for name, item in value.items():
            if name == key:
                yield item
            yield from _walk(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)


def is_probe(call: dict) -> bool:
    from engine.coding.strategies.probe_scripts import INLINE_SCRIPT, SCRIPT_TOOLS, is_debug_script

    name, arguments = str(call.get("name") or ""), call.get("arguments") or {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    if not isinstance(arguments, dict):
        return False
    if name == "run_shell":
        return bool(INLINE_SCRIPT.search(str(arguments.get("command") or "")))
    return name in SCRIPT_TOOLS and is_debug_script(str(arguments.get("code") or ""))


def turn_metrics(artifacts: Path) -> dict:
    """What the switches act on, from one task's saved turn trace(s), events and Run page."""
    records = [r for path in sorted((artifacts / "traces").glob("*.jsonl")) for r in _jsonl(path)]
    events = [r for r in records if r.get("type") == "event"]
    steps = [r for r in records if r.get("type") == "call" and r.get("kind", "step") == "step"]
    begun = next((e.get("t") for e in _jsonl(artifacts / "events.jsonl") if e.get("type") == "bench_start"), None)
    starts = [float(r["time"]) - float(r.get("wall_s") or 0) for r in steps if r.get("time") is not None]
    metrics: dict = {"first_step_s": round(min(starts) - float(begun), 1) if starts and begun else None}
    localized = [LOCALIZATION.search(str(e.get("text") or "")) for e in events if e.get("kind") == "localization"]
    localized = [match for match in localized if match]
    metrics["localization_s"] = round(sum(float(m.group(1)) for m in localized), 1) if localized else None
    metrics["picks"] = any("model" in m.group(2).split(", ") for m in localized)
    metrics["prefetch"] = any(e.get("kind") == "failing_test_prefetch" for e in events)
    metrics["probes"] = sum(1 for r in steps for c in r.get("tool_calls") or [] if isinstance(c, dict) and is_probe(c))
    metrics["nudges"] = sum(1 for e in events if e.get("kind") in ("probe_nudge", "probe_cap"))
    metrics["architect"] = any(e.get("kind") == "architect_editor" for e in events)
    try:
        view = json.loads((artifacts / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        view = {}
    # The Run page's proof block (engine/coding/verification/proof.py, CA-3): red_green = proven / ineffective /
    # unproven tests. It is stored three times (view "proof", state "proof", state "report" "proof"): read one only
    state = view.get("state") if isinstance(view.get("state"), dict) else {}
    proof = view.get("proof") or state.get("proof") or (state.get("report") or {}).get("proof") or {}
    red_green = proof.get("red_green") if isinstance(proof, dict) and isinstance(proof.get("red_green"), dict) else {}
    metrics["proofs"] = {kind: len(red_green.get(key) or []) for kind, key in
                         (("effective", "proven"), ("unproven", "unproven"), ("ineffective", "ineffective"))}
    metrics["no_red_note"] = any("end_no_red" in (notes or []) for notes in _walk(view, "notes_given"))
    return metrics


def overlaps(row: dict, chats: list[float]) -> bool:
    """The row's turn ran while a chat was in progress on the live CarlEgid."""
    try:
        start = datetime.fromisoformat(str((row.get("env") or {}).get("time"))).timestamp()
    except ValueError:
        return False
    end = start + float(row.get("seconds") or 0)
    return any(start <= moment <= end for moment in chats)


def arm_rows(bench: Path, arm: str) -> tuple[dict | None, list[dict]]:
    """The latest non-dry record of the arm and its result rows (with their metrics)."""
    records = [r for r in _jsonl(bench / "arms.jsonl") if r.get("arm") == arm and not r.get("dry_run")]
    if not records:
        return None, []
    record = records[-1]
    labels = set(record.get("labels") or [])
    chats = [float(c["t"]) for c in _jsonl(bench / "live_chats.jsonl") if c.get("t")]
    rows = []
    for row in _jsonl(bench / "results.jsonl"):
        if row.get("label") not in labels or row.get("skipped"):
            continue
        folder = Path(str(row.get("artifacts") or ""))
        folder = folder if folder.is_absolute() else bench / folder
        rows.append({**row, "metrics": turn_metrics(folder), "live_overlap": overlaps(row, chats)})
    return record, rows


def _median(values: list) -> float | None:
    values = [float(v) for v in values if v is not None]
    return round(statistics.median(values), 1) if values else None


def summary(rows: list[dict]) -> dict:
    timed = [r for r in rows if not r["live_overlap"]]
    metrics = [r["metrics"] for r in rows]
    proofs = {kind: sum(m["proofs"][kind] for m in metrics) for kind in ("effective", "unproven", "ineffective")}
    return {"tasks": len(rows), "passed": sum(1 for r in rows if r.get("passed")),
            "pass_rate": round(sum(1 for r in rows if r.get("passed")) / len(rows), 3) if rows else None,
            "median_s": _median([r.get("seconds") for r in timed]),
            "first_step_s": _median([r["metrics"]["first_step_s"] for r in timed]),
            "localization_s": _median([m["localization_s"] for m in metrics]),
            "picks": sum(1 for m in metrics if m["picks"]), "prefetch": sum(1 for m in metrics if m["prefetch"]),
            "probes": sum(m["probes"] for m in metrics), "nudges": sum(m["nudges"] for m in metrics),
            "architect": sum(1 for m in metrics if m["architect"]), "proofs": proofs,
            "no_red_notes": sum(1 for m in metrics if m["no_red_note"]),
            "live_overlap": sum(1 for r in rows if r["live_overlap"])}


def _key(row: dict) -> tuple[str, int]:
    return str(row.get("task")), int(row.get("repeat") or 1)


def compare(rows: list[dict], base: list[dict]) -> dict:
    """This arm against its baseline on the (task, repeat) pairs both measured."""
    mine, theirs = {_key(r): r for r in rows}, {_key(r): r for r in base}
    common = sorted(set(mine) & set(theirs))
    deltas = [float(mine[k]["seconds"]) - float(theirs[k]["seconds"]) for k in common
              if not mine[k]["live_overlap"] and not theirs[k]["live_overlap"]]
    return {"pairs": len(common),
            "both": sum(1 for k in common if mine[k].get("passed") and theirs[k].get("passed")),
            "only_arm": [k[0] for k in common if mine[k].get("passed") and not theirs[k].get("passed")],
            "only_baseline": [k[0] for k in common if theirs[k].get("passed") and not mine[k].get("passed")],
            "arm": summary([mine[k] for k in common]), "baseline": summary([theirs[k] for k in common]),
            "median_delta_s": _median(deltas)}


def report(root: Path, arms: list[str]) -> dict:
    from coding_staging_ab import ARMS

    bench = root / "bench"
    out: dict = {"arms": {}, "comparisons": {}}
    for name in arms or list(ARMS):
        record, rows = arm_rows(bench, name)
        if record is None:
            continue
        out["arms"][name] = {"commit": record.get("commit"), "sets": record.get("sets"), "model": record.get("model"),
                             "replace": record.get("replace"), "exit": record.get("exit"), **summary(rows)}
        baseline = ARMS[name].baseline if name in ARMS else ""
        if baseline:
            base_record, base_rows = arm_rows(bench, baseline)
            if base_record is not None:
                out["comparisons"][f"{name} vs {baseline}"] = compare(rows, base_rows)
    return out


def format_report(data: dict) -> str:
    lines = ["| arm | tasks | passed | median s | first step s | localization s | picks | prefetch | probes | "
             "nudges | architect | proofs e/u/i | no-red notes | live overlap |", "|" + "---|" * 14]
    for name, arm in data["arms"].items():
        proofs = arm["proofs"]
        lines.append(f"| {name} | {arm['tasks']} | {arm['passed']} | {arm['median_s']} | {arm['first_step_s']} | "
                     f"{arm['localization_s']} | {arm['picks']} | {arm['prefetch']} | {arm['probes']} | "
                     f"{arm['nudges']} | {arm['architect']} | {proofs['effective']}/{proofs['unproven']}/"
                     f"{proofs['ineffective']} | {arm['no_red_notes']} | {arm['live_overlap']} |")
    for title, item in data["comparisons"].items():
        lines += ["", f"{title}: {item['pairs']} pairs, passed {item['arm']['passed']} vs {item['baseline']['passed']}"
                  f" (both {item['both']}; only the arm: {item['only_arm'] or '-'}; only the baseline: "
                  f"{item['only_baseline'] or '-'}), median time difference {item['median_delta_s']} s"]
    return "\n".join(lines)


def main(root: Path, arms: list[str], json_file: str = "") -> int:
    data = report(root, arms)
    if not data["arms"]:
        print(f"no measured arm under {root / 'bench'}")
        return 1
    print(format_report(data))
    if json_file:
        Path(json_file).write_text(json.dumps(data, indent=1), encoding="utf-8")
    return 0
