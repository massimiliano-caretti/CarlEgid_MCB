"""
The coding measurement of TODO.md's LAUNCH PLAN L3 (L3.3 metrics, L3.4 launch criterion), offline and deterministic:
it reads recorded coding bench runs (data/bench/runs/<run>/, graded rows in data/bench/results.jsonl, written by
scripts/bench/run_coding_bench.py), never runs a model.

  load_arm       the graded rows of one condition (one run or several), keyed by task; infrastructure failures and
                 skipped tasks are counted apart (the convention of scripts/bench/harness_compare.py: a timeout is a
                 failure, a check that did not run is not)
  analyse        per condition: resolved rate (bootstrap + Wilson interval), false "done" claims, claimed done, human
                 interventions (permission prompts), median wall seconds and prompt / output tokens with bootstrap
                 intervals; per condition against the plan's baseline, on the tasks both ran: McNemar's exact test
                 on resolved (Holm across the comparisons) with the bootstrap interval of the difference, and the
                 paired bootstrap of the difference of the medians
  criterion      the plan's thresholds checked on a summary (L3.4: the plan's first condition beats its baseline
                 with the interval above the threshold AND McNemar significant after Holm, false "done" at most the
                 maximum, at least the pre-registered n of paired tasks, the arms comparable)
  table / claim  the (a)-(d) table and the claim bullet in docs/CLAIMS.md's format
  publish        writes them into docs/CLAIMS.md, only for a current recorded result whose criterion passes

Every resampling is seeded (the seed is stored with the numbers). Differences are condition - baseline.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.maintenance.evaluation import claims, ledger, plans, stats

INFRA_STOPS = {"error", "read_timeout"}
# The L3.2 conditions as CLAIMS.md labels them; a condition not listed keeps its own name
LABELS = {"carlegid": "(a) CarlEgid full", "minimal": "(b) minimal agent loop", "external": "(c) external harness",
          "frontier": "(d) frontier reference", "raw": "the model alone (raw)"}
BEGIN, END = "<!-- {plan}:begin -->", "<!-- {plan}:end -->"


# --------------------------------------------------------------------------- #
# Rows
# --------------------------------------------------------------------------- #

def classify(row: dict) -> str:
    """graded | infra | skipped."""
    if row.get("skipped"):
        return "skipped"
    if row.get("invalid") or row.get("check_not_run") or row.get("gpu_busy") or row.get("stop_reason") in INFRA_STOPS:
        return "infra"
    return "graded"


def results_file(run_dir: Path) -> Path:
    """data/bench/runs/<run> -> data/bench/results.jsonl."""
    return run_dir.parent.parent / "results.jsonl"


def read_rows(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def load_arm(run_dirs: list[Path]) -> dict:
    """{rows: {task: row}, counts}: the graded rows of the runs (a later run's row of a task replaces an earlier one)."""
    counts = {"graded": 0, "infra": 0, "skipped": 0, "duplicates": 0}
    kept: dict[str, dict] = {}
    cache: dict[Path, list[dict]] = {}
    for run_dir in run_dirs:
        if not run_dir.is_dir():
            raise plans.PlanError(f"no bench run folder {run_dir}")
        source = results_file(run_dir)
        if source not in cache:
            cache[source] = read_rows(source) if source.is_file() else []
        mine = [row for row in cache[source] if row.get("run") == run_dir.name]
        if not mine:
            raise plans.PlanError(f"{source} holds no graded row of run {run_dir.name}")
        for row in mine:
            kind = classify(row)
            counts[kind] += 1
            if kind == "graded":
                counts["duplicates"] += row["task"] in kept
                kept[row["task"]] = row
    return {"runs": [path.name for path in run_dirs], "rows": kept, "counts": counts}


def models_of(arms: dict[str, dict]) -> dict[str, str]:
    """{model: digest} of every graded row (rule R4); a row without a digest is named 'unrecorded'."""
    found: dict[str, str] = {}
    for arm in arms.values():
        for row in arm["rows"].values():
            name = str(row.get("resolved_model") or row.get("model") or "unknown")
            found[name] = str(row.get("model_digest") or found.get(name) or "unrecorded")[:16]
    return found


def comparability(arms: dict[str, dict]) -> list[str]:
    """Why the arms are not a fair comparison ([] = same model digest, same tasks)."""
    found = []
    digests = {name: {str(row.get("model_digest") or "") for row in arm["rows"].values()} for name, arm in arms.items()}
    if len({frozenset(value) for value in digests.values()}) > 1:
        found.append("the conditions ran different model digests: " +
                     ", ".join(f"{name} {sorted(d[:12] for d in value)}" for name, value in digests.items()))
    tasks = [set(arm["rows"]) for arm in arms.values()]
    common = set.intersection(*tasks) if tasks else set()
    for name, arm in arms.items():
        extra = sorted(set(arm["rows"]) - common)
        if extra:
            found.append(f"{name} ran tasks the others did not (left out of the pairs): {', '.join(extra)}")
    return found


# --------------------------------------------------------------------------- #
# Metrics
# --------------------------------------------------------------------------- #

def _number(row: dict, key: str) -> float:
    return float(row.get(key) or 0.0)


def arm_metrics(rows: list[dict], confidence: float, resamples: int, seed: int) -> dict:
    resolved = [bool(row.get("passed")) for row in rows]
    found = {"tasks": len(rows), "resolved_count": sum(resolved),
             "false_done": sum(1 for row in rows if row.get("false_done")),
             "claimed_done": sum(1 for row in rows if row.get("claimed_done")),
             "interventions": int(sum(_number(row, "permissions") for row in rows)),
             "timeouts": sum(1 for row in rows if row.get("timed_out"))}
    if not rows:
        return found
    rate = stats.bootstrap(resolved, "mean", confidence, resamples, seed)
    found["resolved"] = {"rate": rate["estimate"], "ci": rate["ci"],
                         "wilson": stats.wilson(sum(resolved), len(rows), confidence)}
    for key in ("seconds", "prompt_tokens", "output_tokens"):
        values = [_number(row, key) for row in rows]
        median = stats.bootstrap(values, "median", confidence, resamples, seed)
        found[key] = {"median": median["estimate"], "ci": median["ci"], "total": sum(values)}
    return found


def compare(subject: list[dict], baseline: list[dict], confidence: float, resamples: int, seed: int) -> dict:
    """The paired comparison of two lists of rows of the same tasks, in the same order."""
    test = stats.mcnemar([bool(r.get("passed")) for r in subject], [bool(r.get("passed")) for r in baseline],
                         confidence, resamples, seed)
    found = {"tasks": test["tasks"], "only_subject": test["only_a"], "only_baseline": test["only_b"],
             "p_value": test["p_value"],
             "resolved_difference": {"estimate": test["difference"], "ci": test["ci_difference"]}}
    for key in ("seconds", "prompt_tokens", "output_tokens"):
        paired = stats.paired_bootstrap([_number(r, key) for r in subject], [_number(r, key) for r in baseline],
                                        "median", confidence, resamples, seed)
        found[f"{key}_median_difference"] = {"estimate": paired["estimate"], "ci": paired["ci"]}
    return found


def analyse(arms: dict[str, dict], baseline: str, confidence: float = 0.95, correction: str = "holm",
            resamples: int = stats.DEFAULT_RESAMPLES, seed: int = stats.DEFAULT_SEED) -> dict:
    """The public summary (numbers only) of conditions {name: load_arm(...)} against `baseline`."""
    if baseline not in arms or len(arms) < 2:
        raise plans.PlanError("give the baseline condition and at least one other")
    common = sorted(set.intersection(*(set(arm["rows"]) for arm in arms.values())))
    if not common:
        raise plans.PlanError("the conditions share no graded task")
    summary: dict = {"baseline": baseline, "paired_tasks": len(common), "problems": comparability(arms),
                     "bootstrap": {"resamples": resamples, "seed": seed, "confidence": confidence},
                     "correction": correction, "conditions": {}, "comparisons": {}}
    for name, arm in arms.items():
        rows = [arm["rows"][task] for task in common]
        summary["conditions"][name] = {"runs": arm["runs"], **arm["counts"],
                                       **arm_metrics(rows, confidence, resamples, seed)}
    for name in arms:
        if name != baseline:
            summary["comparisons"][name] = compare([arms[name]["rows"][t] for t in common],
                                                   [arms[baseline]["rows"][t] for t in common],
                                                   confidence, resamples, seed)
    raw = {name: item["p_value"] for name, item in summary["comparisons"].items()}
    adjusted = stats.holm(raw) if correction == "holm" else raw
    for name, value in adjusted.items():
        summary["comparisons"][name]["p_adjusted"] = value
    return summary


# --------------------------------------------------------------------------- #
# The launch criterion (L3.4)
# --------------------------------------------------------------------------- #

def subject_of(plan: dict) -> str:
    """The condition the plan's hypothesis is about: its first one that is not the baseline."""
    return next(name for name in plan["conditions"] if name != plan["baseline"])


def criterion(plan: dict, summary: dict) -> dict:
    """{passed, subject, baseline, checks: [{check, value, threshold, ok}]} of a summary against the plan."""
    subject, alpha = subject_of(plan), round(1 - float(plan["analysis"]["confidence"]), 6)
    checks = [{"check": "paired tasks >= the pre-registered n", "value": summary.get("paired_tasks", 0),
               "threshold": plan["sample"]["n"], "ok": summary.get("paired_tasks", 0) >= plan["sample"]["n"]},
              {"check": "the conditions are comparable", "value": len(summary.get("problems") or []),
               "threshold": 0, "ok": not summary.get("problems")}]
    pair = (summary.get("comparisons") or {}).get(subject)
    measured = (summary.get("conditions") or {}).get(subject)
    if pair is None or measured is None:
        checks.append({"check": f"{subject} measured against {plan['baseline']}", "value": None, "threshold": None,
                       "ok": False})
        return {"passed": False, "subject": subject, "baseline": plan["baseline"], "checks": checks}
    for name, threshold in plan["thresholds"].items():
        if name == "min_resolved_gain_ci_low":
            low = pair["resolved_difference"]["ci"][0]
            checks.append({"check": "resolved gain: interval low above", "value": low, "threshold": threshold,
                           "ok": low > threshold})
            if plan["analysis"]["test"] == "mcnemar":
                checks.append({"check": f"McNemar p ({summary.get('correction')}) below alpha",
                               "value": pair["p_adjusted"], "threshold": alpha, "ok": pair["p_adjusted"] < alpha})
        elif name == "max_false_done":
            checks.append({"check": f"false 'done' claims of {subject} at most", "value": measured["false_done"],
                           "threshold": threshold, "ok": measured["false_done"] <= threshold})
        else:                                      # a threshold without a rule never passes silently
            checks.append({"check": f"no rule for the threshold {name}", "value": None, "threshold": threshold,
                           "ok": False})
    return {"passed": all(item["ok"] for item in checks), "subject": subject, "baseline": plan["baseline"],
            "checks": checks}


# --------------------------------------------------------------------------- #
# Tables and claims (docs/CLAIMS.md)
# --------------------------------------------------------------------------- #

def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def _interval(item: dict, key: str = "ci", scale: float = 1.0, digits: int = 0) -> str:
    low, high = item[key]
    return f"[{low * scale:.{digits}f}, {high * scale:.{digits}f}]"


def table(summary: dict, order: list[str] | None = None, link: str = "") -> str:
    """The (a)-(d) table: one row per condition, its comparison with the baseline in the last columns."""
    names = [n for n in (order or []) if n in summary["conditions"]] + \
            [n for n in summary["conditions"] if n not in (order or [])]
    suffix = f" ([result]({link}))" if link else ""
    lines = ["| Condition | Resolved (95% CI) | False done | Interventions | Median s (95% CI) | "
             "Median prompt tokens (95% CI) | vs baseline: resolved difference (95% CI) | McNemar p (adjusted) |",
             "|---|---|---|---|---|---|---|---|"]
    for name in names:
        row = summary["conditions"][name]
        pair = summary["comparisons"].get(name)
        versus = (f"{pair['resolved_difference']['estimate'] * 100:+.0f} points "
                  f"{_interval(pair['resolved_difference'], scale=100)}", f"{pair['p_value']:.3g} ({pair['p_adjusted']:.3g})") \
            if pair else ("baseline", "-")
        lines.append(f"| {LABELS.get(name, name)} | {row['resolved_count']}/{row['tasks']} = "
                     f"{_pct(row['resolved']['rate'])} {_interval(row['resolved'], 'wilson', 100)} | "
                     f"{row['false_done']} | {row['interventions']} | {row['seconds']['median']:.0f} "
                     f"{_interval(row['seconds'])} | {row['prompt_tokens']['median']:.0f} "
                     f"{_interval(row['prompt_tokens'])} | {versus[0]} | {versus[1]}{suffix} |")
    return "\n".join(lines)


def claim(plan: dict, summary: dict, link: str) -> str:
    """The claim bullet (docs/CLAIMS.md format: the claim, its number and interval, the result link)."""
    subject, baseline = subject_of(plan), plan["baseline"]
    a, b = summary["conditions"][subject], summary["conditions"][baseline]
    pair = summary["comparisons"][subject]
    return (f"- On {summary['paired_tasks']} paired coding tasks ({plan['sets']['test']}), {LABELS.get(subject, subject)} "
            f"resolved {_pct(a['resolved']['rate'])} {_interval(a['resolved'], 'wilson', 100)} against "
            f"{_pct(b['resolved']['rate'])} {_interval(b['resolved'], 'wilson', 100)} for "
            f"{LABELS.get(baseline, baseline)}: {pair['resolved_difference']['estimate'] * 100:+.0f} points "
            f"{_interval(pair['resolved_difference'], scale=100)}, McNemar exact p = {pair['p_adjusted']:.3g} "
            f"({summary['correction']}), {a['false_done']} false \"done\" claims ([result]({link}))")


def result_link(plan_id: str, run: str) -> str:
    return f"../eval/results/{plan_id}/{run}.json"


def publish(plan_id: str, run: str, page: Path = claims.CLAIMS, public: Path = ledger.PUBLIC,
            folder: Path = plans.PLANS) -> str:
    """
    Writes the table and the claim of a recorded result into the claims page (replacing the plan's earlier block).
    PlanError, and nothing written, unless the result is current for its plan and passes its criterion.
    """
    plan = plans.load(plan_id, folder)
    path = public / plan_id / f"{run}.json"
    if not path.is_file():
        raise plans.PlanError(f"no recorded result {path}")
    entry = json.loads(path.read_text(encoding="utf-8"))
    if not ledger.current(entry, plan):
        raise plans.PlanError(f"{path} was recorded under an earlier version of plan {plan_id}")
    verdict = criterion(plan, entry["data"]["summary"])
    if not verdict["passed"]:
        failed = "; ".join(f"{c['check']} {c['threshold']} (got {c['value']})" for c in verdict["checks"] if not c["ok"])
        raise plans.PlanError(f"not published: {run} does not pass {plan_id}: {failed}")
    link = result_link(plan_id, run)
    block = "\n".join([BEGIN.format(plan=plan_id), f"### Coding ({plan_id}, {plan['item']})", "",
                       claim(plan, entry["data"]["summary"], link), "",
                       table(entry["data"]["summary"], plan["conditions"], link), END.format(plan=plan_id)])
    text = page.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(BEGIN.format(plan=plan_id)) + r".*?" + re.escape(END.format(plan=plan_id)), re.S)
    if pattern.search(text):
        text = pattern.sub(lambda _: block, text)
    elif "## Quality\n" in text:
        text = text.replace("## Quality\n", f"## Quality\n\n{block}\n", 1)
    else:
        text = text.rstrip() + f"\n\n## Quality\n\n{block}\n"
    page.write_text(text, encoding="utf-8")
    return block
