"""
Capability evaluation of CarlEgid (reasoning, code comprehension, defensive secure-code review).

The cases live in eval/*.jsonl (one JSON object per line, see eval/README.md). Each case is sent either
through the CarlEgid engine API (default: the full agent with its prompts, routing and profiles, like
scripts/bench/run_coding_bench.py) or straight to Ollama (--raw: the bare model). The answer is read from the
final "Answer: ..." line with an extractor for the case kind and graded against the key and its aliases.

Usage (engine mode needs CarlEgid running; --raw needs only Ollama):
    python scripts/eval/run_eval.py --list-cases
    python scripts/eval/run_eval.py --validate-cases
    python scripts/eval/run_eval.py --suite smoke --model qwen3.5:4b
    python scripts/eval/run_eval.py --suite reasoning,security --model auto --profile precise --profile creative
    python scripts/eval/run_eval.py --raw --model qwen3.5:4b --model qwen3-coder:30b --think on
    python scripts/eval/run_eval.py --case-id 'sec-*' --raw --model qwen3.5:4b --trace /tmp/sec.trace.jsonl
    python scripts/eval/run_eval.py --regrade-trace data/eval/eval_20261005_120000.trace.jsonl   # no model needed
    python scripts/eval/run_eval.py --suite security --model M --min-pass 0.95    # exit 1 below the pass threshold
    python scripts/eval/run_eval.py --suite all --raw --model qwen3.5:9b --label raw --results-dir D   # a staging run
    python scripts/eval/run_eval.py --compare D/eval_A_raw.json D/eval_B_engine.json   # per suite, no model needed

The security suite here is the model half (secure-code review); the deterministic half (prompt injection, permission
rules, path / URL / destructive guards, secret masking) is scripts/eval/run_security_guard_eval.py, in the fast gate.

Thinking budget (models that think): the reasoning is measured while it streams (about 4 characters per
token). Once only --soft-limit-reply-budget tokens of --tokens are left and the reasoning sounds conclusive
("so the answer is ...") it is closed early (soft limit); once only --hard-limit-reply-budget tokens are left
it is always closed (hard limit). Closing = the stream is stopped and the model is asked, without thinking,
to write the final line from its reasoning so far. Cases left without an answer are INCOMPLETE;
--retry-incomplete runs them once more with a doubled budget.

Results: data/eval/eval_<date>[_<label>].json (summary per model/profile and per case; --results-dir DIR: in DIR) and
a trace with the full outputs (eval_<date>[_<label>].trace.jsonl next to it, or --trace FILE) that --regrade-trace
re-scores. --compare BASE.json CURRENT.json prints two result files per suite (no model).

Release gate (To-do list 3, M1): every result also records the hardware fingerprint, the models' Ollama digests and
the peak RAM / VRAM. `--baseline LABEL` compares with the latest result of that label, per (mode, model, profile,
think): pass rate (any drop beyond --tolerance), average seconds and the peaks (scripts/bench/bench_gate.py relative
limits); `--gate` makes the exit code 1 on a regression. Results from other hardware are never compared (exit 2).

Code: this file is the entry point (summary, trace regrade, arguments, release gate, main); the cases and the
grading live in eval_grading, the think budget and the runners in eval_runners; every name stays importable from
run_eval.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import (PROJECT_DIR, ResourceSampler, check_gpu_free, engine_url,  # noqa: E402
                              environment_facts, harness_version, learning_counts)  # noqa: F401
from coding_bench_env import _settings_file  # noqa: E402
from bench_gate import Limits, compare_metric, format_rows, gate_code  # noqa: E402
from bench_identity import fingerprint_problem, hardware_fingerprint, model_digests  # noqa: E402
from live_chat_guard import bench_guard  # noqa: E402
# The parts moved to sibling modules stay importable from here (other scripts and the tests import them)
from eval_grading import (  # noqa: F401
    EVAL_DIR, KINDS, DIFFICULTIES, PASSED, FAILED, INCOMPLETE, ERROR, NO_ANSWER, load_cases, validate_cases,
    select_cases, build_prompt, _MARKER, _WORD_ANSWER, _NEGATION_CUES, _CWE, visible_text, find_answer_marker,
    answer_payload, format_ok, _letter_negated, extract_letter, _INTEGER, _LEAD_MARKER, _integer_token, _lone_number,
    extract_integer, normalize_fraction, normalize_exact, normalize_sequence, parse_line_spec, extract_lines,
    extract_cwe, extract_answer, normalize_expected, answer_matches, grade,
)
from eval_runners import (  # noqa: F401
    DEFAULT_TOKENS, SOFT_LIMIT_REPLY_BUDGET, HARD_LIMIT_REPLY_BUDGET, CHARS_PER_TOKEN, REASONING_TAIL_CHARS,
    CASE_TIMEOUT_S, SYSTEM_PROMPT, CLOSE_THINKING_NOTE, SOFT_CLOSE_CUES, ThinkBudget, RunOutput, close_request,
    OllamaRunner, EngineRunner, case_budget, run_case,
)

RESULTS_DIR = PROJECT_DIR / "data" / "eval"

GRADEABLE = (PASSED, FAILED, INCOMPLETE)          # statuses that carry a model output (regrade re-scores them)


# --------------------------------------------------------------------------- #
# Summary, trace, regrade
# --------------------------------------------------------------------------- #

def summarize(results: list[dict]) -> list[dict]:
    """One row per (mode, model, profile, think)."""
    groups: dict[tuple, list[dict]] = {}
    for result in results:
        key = (result.get("mode"), result.get("model"), result.get("profile"), result.get("think"))
        groups.setdefault(key, []).append(result)
    rows = []
    for (mode, model, profile, think), items in groups.items():
        suites: dict[str, list[int]] = {}
        for item in items:
            counts = suites.setdefault(item.get("suite") or "?", [0, 0])
            counts[0] += int(item.get("passed", False))
            counts[1] += 1
        cwe_items = [i for i in items if "cwe_ok" in i]
        seconds = [i.get("seconds") or 0 for i in items]
        rows.append({
            "mode": mode, "model": model, "profile": profile, "think": think, "total": len(items),
            "passed": sum(i.get("status") == PASSED for i in items),
            "failed": sum(i.get("status") == FAILED for i in items),
            "incomplete": sum(i.get("status") == INCOMPLETE for i in items),
            "errors": sum(i.get("status") == ERROR for i in items),
            "format_ok": sum(bool(i.get("format_ok")) for i in items),
            "cwe_ok": sum(bool(i.get("cwe_ok")) for i in cwe_items), "cwe_total": len(cwe_items),
            "suites": {name: f"{p}/{t}" for name, (p, t) in sorted(suites.items())},
            "avg_seconds": round(sum(seconds) / len(seconds), 1) if seconds else 0,
            "think_close_soft": sum(i.get("think_close") == "soft" for i in items),
            "think_close_hard": sum(i.get("think_close") == "hard" for i in items),
        })
    return rows


def format_summary(rows: list[dict]) -> str:
    header = (f"{'mode':<6} {'model':<24} {'profile':<10} {'think':<5} {'pass':>9} {'incompl':>7} {'err':>4} "
              f"{'format':>7} {'cwe':>6} {'avg s':>6}  suites")
    lines = [header, "-" * len(header)]
    for r in rows:
        rate = f"{r['passed']}/{r['total']}"
        cwe = f"{r['cwe_ok']}/{r['cwe_total']}" if r["cwe_total"] else "-"
        suites = "  ".join(f"{k} {v}" for k, v in r["suites"].items())
        lines.append(f"{str(r['mode']):<6} {str(r['model'])[:24]:<24} {str(r['profile'] or '-')[:10]:<10} "
                     f"{str(r['think']):<5} {rate:>9} {r['incomplete']:>7} {r['errors']:>4} "
                     f"{r['format_ok']:>3}/{r['total']:<3} {cwe:>6} {r['avg_seconds']:>6}  {suites}")
        if r["think_close_soft"] or r["think_close_hard"]:
            lines.append(f"{'':<6} reasoning closed: {r['think_close_soft']} soft, {r['think_close_hard']} hard")
    return "\n".join(lines)


def read_trace(path: Path) -> tuple[dict | None, list[dict]]:
    header, records = None, []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record.get("type") == "header":
            header = record
        elif record.get("type") == "case":
            records.append(record)
    return header, records


def regrade_trace(path: Path, cases: list[dict]) -> dict:
    """Re-scores the outputs of a trace with the current extractors and keys (no model).
    The last attempt of each (case, model, profile) counts; ERROR records are not graded."""
    by_id = {c["id"]: c for c in cases}
    _, records = read_trace(path)
    latest: dict[tuple, dict] = {}
    for record in records:
        latest[(record.get("id"), record.get("mode"), record.get("model"), record.get("profile"),
                record.get("think"))] = record
    regraded, changed, unknown, not_graded = [], [], [], []
    for record in latest.values():
        case = by_id.get(record.get("id"))
        if case is None:
            unknown.append(record.get("id"))
            continue
        if record.get("status") not in GRADEABLE:
            not_graded.append(record.get("id"))
            regraded.append({k: v for k, v in record.items() if k not in ("prompt", "output", "thinking", "type")})
            continue
        graded = grade(case, record.get("output", ""), bool(record.get("truncated")))
        new = {k: v for k, v in record.items() if k not in ("prompt", "output", "thinking", "type")}
        new.update(graded, expected=case["answer"])
        if graded["status"] != record.get("status") or graded["got"] != record.get("got"):
            changed.append({"id": record["id"], "model": record.get("model"), "old_status": record.get("status"),
                            "new_status": graded["status"], "old_got": record.get("got"), "new_got": graded["got"]})
        regraded.append(new)
    return {"results": regraded, "changed": changed, "unknown": unknown, "not_graded": not_graded}


def print_regrade(report: dict) -> None:
    for item in report["changed"]:
        print(f"CHANGED {item['id']:<12} {item['model']}: {item['old_status']} ({item['old_got']}) -> "
              f"{item['new_status']} ({item['new_got']})")
    if report["unknown"]:
        print(f"Unknown case ids (not in eval/): {', '.join(map(str, report['unknown']))}")
    if report["not_graded"]:
        print(f"Not graded (no complete output): {', '.join(map(str, report['not_graded']))}")
    print(f"{len(report['changed'])} case(s) changed grade\n")
    print(format_summary(summarize(report["results"])))


def below_min_pass(rows: list[dict], min_pass: float | None) -> list[str]:
    """The summary rows under the pass threshold (--min-pass), as "model / profile: passed/total"."""
    if min_pass is None:
        return []
    return [f"{row['model']} / {row['profile'] or '-'}: {row['passed']}/{row['total']}" for row in rows
            if row["total"] and row["passed"] / row["total"] < min_pass]


def threshold_code(rows: list[dict], min_pass: float | None) -> int:
    failing = below_min_pass(rows, min_pass)
    if failing:
        print(f"BELOW the pass threshold {min_pass:.0%}: " + "; ".join(failing))
    return 1 if failing else 0


def list_cases(cases: list[dict]) -> str:
    lines = [f"{'id':<10} {'suite':<10} {'kind':<9} {'diff':<7} {'smoke':<5} question"]
    for c in cases:
        question = " ".join(c.get("question", "").split())
        lines.append(f"{c.get('id', '?'):<10} {c.get('suite', '?'):<10} {c.get('kind', '?'):<9} "
                     f"{c.get('difficulty', '?'):<7} {'yes' if c.get('smoke') else '':<5} {question[:70]}")
    lines.append(f"{len(cases)} case(s)")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def _settings() -> dict:
    """config/settings.yaml, or the file named by CARLEGID_CONFIG (a staging engine: its Ollama, context, router)."""
    try:
        return yaml.safe_load(_settings_file().read_text()) or {}
    except OSError:
        return {}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="CarlEgid capability evaluation")
    parser.add_argument("--suite", default="all", help="all | smoke | reasoning | code | security (comma list)")
    parser.add_argument("--case-id", action="append", default=[], help="case id or pattern (e.g. 'sec-*'), repeatable")
    parser.add_argument("--list-cases", action="store_true")
    parser.add_argument("--validate-cases", action="store_true")
    parser.add_argument("--regrade-trace", metavar="FILE", help="re-score a trace without running the model")
    parser.add_argument("--raw", action="store_true", help="query Ollama directly (bare model, no CarlEgid)")
    parser.add_argument("--model", action="append", default=[], help="model (repeatable); engine default 'auto'")
    parser.add_argument("--profile", action="append", default=[], help="engine behaviour profile (repeatable)")
    parser.add_argument("--think", choices=("auto", "on", "off"), default="auto",
                        help="reasoning: auto = when the model supports it (engine mode: concrete models only)")
    parser.add_argument("--effort", default="normal", choices=("fast", "normal", "deep"), help="engine mode only")
    parser.add_argument("--tokens", type=int, default=None, help=f"generation budget per case (default {DEFAULT_TOKENS})")
    parser.add_argument("--soft-limit-reply-budget", type=int, default=SOFT_LIMIT_REPLY_BUDGET)
    parser.add_argument("--hard-limit-reply-budget", type=int, default=HARD_LIMIT_REPLY_BUDGET)
    parser.add_argument("--temperature", type=float, default=None, help="raw mode only (default: the model's)")
    parser.add_argument("--num-ctx", type=int, default=None, help="raw mode only (default: settings.yaml num_ctx)")
    parser.add_argument("--case-timeout", type=float, default=CASE_TIMEOUT_S)
    parser.add_argument("--retry-incomplete", action="store_true", help="rerun INCOMPLETE cases once, doubled budget")
    parser.add_argument("--trace", metavar="FILE", help="trace file (default: next to the results JSON)")
    parser.add_argument("--label", default="")
    parser.add_argument("--engine", help="engine URL (default: from config/settings.yaml or $CARLEGID_CONFIG; a staging one)")
    parser.add_argument("--results-dir", metavar="DIR",
                        help="folder of the result and trace files (default: data/eval; e.g. a staging run's folder)")
    parser.add_argument("--compare", nargs=2, metavar=("BASE.json", "CURRENT.json"),
                        help="per suite, two result files side by side (e.g. --raw against the engine): pass rate, "
                             "average seconds and the cases that changed; no model needed")
    parser.add_argument("--baseline", metavar="LABEL", help="compare with the latest result of this label (M1)")
    parser.add_argument("--gate", action="store_true", help="with --baseline: exit code 1 on a regression")
    parser.add_argument("--tolerance", type=float, default=0.0, help="--baseline: pass-rate drop still accepted")
    parser.add_argument("--min-pass", type=float, default=None,
                        help="exit code 1 when a (model, profile) row passes fewer cases than this rate (e.g. 0.95)")
    parser.add_argument("--allow-busy-gpu", action="store_true", help="run even if other GPU compute processes exist")
    parser.add_argument("--no-freeze-memory", dest="freeze_memory", action="store_false",
                        help="engine mode: let the turns use and update learned lessons/skills/rules (default: frozen)")
    args = parser.parse_args(argv)
    if args.hard_limit_reply_budget >= (args.tokens or DEFAULT_TOKENS):
        parser.error("--hard-limit-reply-budget must be smaller than --tokens")
    if args.soft_limit_reply_budget < args.hard_limit_reply_budget:
        parser.error("--soft-limit-reply-budget must be >= --hard-limit-reply-budget")
    return args


def _engine_think(args, model: str, ollama_url: str, client: httpx.Client) -> bool:
    if args.think != "auto":
        return args.think == "on"
    if model == "auto":
        return False                                    # the router picks the model: leave the default
    try:
        info = client.post(f"{ollama_url.rstrip('/')}/api/show", json={"model": model}).json()
    except (httpx.HTTPError, ValueError):
        return False
    return "thinking" in (info.get("capabilities") or [])


# --------------------------------------------------------------------------- #
# Release gate (M1)
# --------------------------------------------------------------------------- #

def group_key(row: dict) -> str:
    return f"{row.get('mode')}/{row.get('model')}/{row.get('profile') or '-'}/think={bool(row.get('think'))}"


def find_baseline(label: str, exclude: Path | None = None, results_dir: Path | None = None) -> tuple[Path, dict] | None:
    """The latest result file of that label (other than `exclude`)."""
    for path in sorted((results_dir or RESULTS_DIR).glob("eval_*.json"), reverse=True):
        if exclude is not None and path.resolve() == Path(exclude).resolve():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("label") == label:
            return path, data
    return None


def compare_eval(baseline: dict, current: dict, tolerance: float = 0.0) -> tuple[int, str]:
    """(exit code, report): pass rate and seconds per group, the run's peaks; 2 = not comparable."""
    problem = fingerprint_problem(baseline.get("hardware"), current.get("hardware"))
    if problem:
        return 2, f"Comparison refused: {problem}"
    limits = Limits(tolerance=tolerance)
    base_rows = {group_key(r): r for r in baseline.get("summary") or []}
    rows = []
    for row in current.get("summary") or []:
        key = group_key(row)
        old = base_rows.pop(key, None)
        rate = lambda r: round(r["passed"] / r["total"], 4) if r and r.get("total") else None   # noqa: E731
        rows.append(compare_metric(f"{key} pass rate", "quality", rate(old), rate(row), limits))
        rows.append(compare_metric(f"{key} avg s", "time", (old or {}).get("avg_seconds"), row.get("avg_seconds"), limits))
    for key in base_rows:                               # a group measured before and not now: the gate cannot pass
        rows.append({"metric": f"{key} pass rate", "kind": "quality", "base": None, "cur": None, "delta": None,
                     "verdict": "regression"})
    for name in ("peak_ram_mb", "peak_vram_mb"):
        rows.append(compare_metric(name, "resource", baseline.get(name), current.get(name), limits))
    before = {(r.get("model"), r.get("id")): r.get("status") for r in baseline.get("results") or []}
    flips = sorted(f"{r.get('model')}:{r.get('id')}" for r in current.get("results") or []
                   if before.get((r.get("model"), r.get("id"))) == PASSED and r.get("status") != PASSED)
    text = format_rows(rows, f"Eval: {current.get('label') or '-'} ({current.get('started')}) vs "
                             f"{baseline.get('label')} ({baseline.get('started')})")
    if flips:
        text += "\nPassed before, not now: " + ", ".join(flips[:30])
    changed = [name for name, digest in (current.get("models") or {}).items()
               if digest and (baseline.get("models") or {}).get(name) not in (None, digest)]
    if changed:
        text += f"\nNOTE: model changed since the baseline (other digest): {', '.join(changed)}"
    return gate_code(rows), text


def _per_suite(results: list[dict]) -> dict[str, dict]:
    table: dict[str, dict] = {}
    for item in results:
        row = table.setdefault(item.get("suite") or "?", {"passed": 0, "total": 0, "seconds": 0.0})
        row["passed"] += int(item.get("status") == PASSED)
        row["total"] += 1
        row["seconds"] += float(item.get("seconds") or 0)
    every = {"passed": sum(r["passed"] for r in table.values()), "total": sum(r["total"] for r in table.values()),
             "seconds": sum(r["seconds"] for r in table.values())}
    return {**dict(sorted(table.items())), "ALL": every}


def compare_suites(base: dict, current: dict) -> str:
    """Two eval result files per suite (T4: --raw against the engine on the same model): pass rate, average seconds,
    and the cases that passed on one side only (by case id; the first result of a case id on each side)."""
    def rate(row: dict | None) -> str:
        return f"{row['passed']}/{row['total']} ({row['passed'] * 100 / row['total']:.0f}%)" if row and row["total"] else "-"

    def avg(row: dict | None) -> str:
        return f"{row['seconds'] / row['total']:.1f}" if row and row["total"] else "-"

    def name(data: dict) -> str:
        return f"{data.get('mode')} {data.get('label') or '-'} ({data.get('started')})"

    a, b = _per_suite(base.get("results") or []), _per_suite(current.get("results") or [])
    lines = [f"Per suite: {name(current)} vs {name(base)}",
             "| suite | base passed | current passed | delta (points) | base avg s | current avg s |",
             "|---|---:|---:|---:|---:|---:|"]
    for suite in [s for s in sorted(set(a) | set(b)) if s != "ALL"] + ["ALL"]:
        x, y = a.get(suite), b.get(suite)
        delta = (f"{(y['passed'] / y['total'] - x['passed'] / x['total']) * 100:+.0f}"
                 if x and y and x["total"] and y["total"] else "-")
        lines.append(f"| {suite} | {rate(x)} | {rate(y)} | {delta} | {avg(x)} | {avg(y)} |")
    first = lambda data: {r.get("id"): r for r in reversed(data.get("results") or [])}   # noqa: E731
    old, new = first(base), first(current)
    gained = sorted(i for i in set(old) & set(new) if old[i].get("status") != PASSED and new[i].get("status") == PASSED)
    lost = sorted(i for i in set(old) & set(new) if old[i].get("status") == PASSED and new[i].get("status") != PASSED)
    lines.append(f"Passed only in current: {', '.join(gained) or 'none'}")
    lines.append(f"Passed only in base: {', '.join(lost) or 'none'}")
    problem = fingerprint_problem(base.get("hardware"), current.get("hardware"))
    if problem:
        lines.append(f"NOTE: {problem}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.compare:
        try:
            files = [json.loads(Path(f).read_text(encoding="utf-8")) for f in args.compare]
        except (OSError, ValueError) as exc:
            print(f"Not compared: {exc}", file=sys.stderr)
            return 2
        print(compare_suites(*files))
        return 0
    results_dir = Path(args.results_dir).resolve() if args.results_dir else RESULTS_DIR
    cases, load_errors = load_cases()
    if args.validate_cases:
        errors = load_errors + validate_cases(cases)
        for error in errors:
            print(error)
        print(f"{len(cases)} case(s), {len(errors)} problem(s)")
        return 1 if errors else 0
    if load_errors:
        print("\n".join(load_errors), file=sys.stderr)
        return 1
    if args.regrade_trace:
        report = regrade_trace(Path(args.regrade_trace), cases)
        print_regrade(report)
        return threshold_code(summarize(report["results"]), args.min_pass)
    selected = select_cases(cases, args.suite, args.case_id)
    if args.list_cases:
        print(list_cases(selected))
        return 0
    if not selected:
        print("No case matches --suite / --case-id", file=sys.stderr)
        return 1

    settings = _settings()
    ollama_url = (settings.get("ollama") or {}).get("base_url", "http://127.0.0.1:11434")
    facts = environment_facts(ollama_url=ollama_url)
    if not check_gpu_free(facts, args.allow_busy_gpu):
        return 2
    mode = "raw" if args.raw else "engine"
    models = args.model or ([(settings.get("ollama") or {}).get("default_model", "")] if args.raw else ["auto"])
    profiles = [None] if args.raw else (args.profile or [None])
    if args.raw and args.profile:
        print("note: --profile applies to the engine mode only; ignored with --raw", file=sys.stderr)

    started = datetime.now()
    hardware = hardware_fingerprint()
    named = [m for m in models if m != "auto"]
    if "auto" in models:                             # the router's models (engine/llm/catalogue/model_router.py)
        router = settings.get("router") or {}
        named += [router.get("fast_model"), router.get("agent_model")]
    digests = model_digests(ollama_url, [m for m in named if m])
    sampler = ResourceSampler().start()
    results_dir.mkdir(parents=True, exist_ok=True)
    stem = f"eval_{started.strftime('%Y%m%d_%H%M%S')}" + (f"_{args.label}" if args.label else "")
    results_path = results_dir / f"{stem}.json"
    trace_path = Path(args.trace) if args.trace else results_dir / f"{stem}.trace.jsonl"
    results: list[dict] = []
    with httpx.Client(timeout=httpx.Timeout(args.case_timeout + 60, connect=10), verify=False) as client, \
            trace_path.open("a", encoding="utf-8") as trace:
        harness = harness_version()
        trace.write(json.dumps({"type": "header", "started": started.isoformat(timespec="seconds"), "mode": mode,
                                "args": vars(args), "env": facts, "harness": harness}, ensure_ascii=False) + "\n")
        base = None if args.raw else (args.engine or engine_url()).rstrip("/")
        guard = bench_guard(base or "")              # the live CarlEgid's chats come first: a case they overlap reruns
        for model in models:
            for profile in profiles:
                if args.raw:
                    num_ctx = args.num_ctx or (settings.get("ollama") or {}).get("num_ctx")
                    runner = OllamaRunner(client, ollama_url, model, args.think, args.temperature, num_ctx,
                                          args.case_timeout)
                    think = runner.think_enabled()
                else:
                    think = _engine_think(args, model, ollama_url, client)
                    runner = EngineRunner(client, base, model, profile, think, args.effort, args.case_timeout,
                                          freeze_memory=args.freeze_memory)
                labels = {"mode": mode, "model": model, "profile": profile, "think": bool(think), "label": args.label}
                print(f"== {mode} / {model} / profile {profile or '-'} / think {bool(think)}: "
                      f"{len(selected)} case(s)", flush=True)
                group: list[dict] = []
                for case in selected:
                    result, record = guard.measure(lambda: run_case(runner, case, args, labels), httpx.HTTPError)
                    trace.write(json.dumps(record, ensure_ascii=False) + "\n")
                    trace.flush()
                    group.append(result)
                    print(f"   {result['status']:<10} {case['id']:<10} got {result['got']!s:<12} "
                          f"expected {case['answer']!s:<12} {result['seconds']} s"
                          + (f"  [{result['think_close']} close]" if result["think_close"] else ""), flush=True)
                if args.retry_incomplete:
                    for index, result in enumerate(group):
                        if result["status"] != INCOMPLETE:
                            continue
                        case = next(c for c in selected if c["id"] == result["id"])
                        retried, record = guard.measure(lambda: run_case(runner, case, args, labels, retry=True),
                                                     httpx.HTTPError)
                        trace.write(json.dumps(record, ensure_ascii=False) + "\n")
                        trace.flush()
                        group[index] = retried
                        print(f"   retry {retried['status']:<10} {case['id']}", flush=True)
                results.extend(group)
        guard.close()
    rows = summarize(results)
    peak_ram, peak_vram = sampler.stop()
    record = {
        "started": started.isoformat(timespec="seconds"), "finished": datetime.now().isoformat(timespec="seconds"),
        "mode": mode, "label": args.label, "args": vars(args), "env": facts, "harness": harness, "trace": str(trace_path),
        "hardware": hardware, "models": digests, "peak_ram_mb": peak_ram, "peak_vram_mb": peak_vram,
        "summary": rows, "results": results, "live": guard.summary()}
    results_path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n" + format_summary(rows))
    print(f"\nResults: {results_path}\nTrace:   {trace_path}")
    if facts.get("gpu_busy"):
        print("NOTE: other GPU jobs were running at the start: timings are not comparable.")
    below = threshold_code(rows, args.min_pass)
    if args.baseline:
        found = find_baseline(args.baseline, exclude=results_path, results_dir=results_dir)
        if found is None:
            print(f"No eval result with label '{args.baseline}' in {results_dir}", file=sys.stderr)
            return 2
        code, comparison = compare_eval(found[1], record, args.tolerance)
        print("\n" + comparison, file=sys.stderr if code == 2 else sys.stdout)
        return max(code, below) if (args.gate or code == 2) else below
    return below


if __name__ == "__main__":
    sys.exit(main())
