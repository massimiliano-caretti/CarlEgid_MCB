"""
RSN-M2's analysis (eval/plans/rsn-m2-pilot.yaml), from the pilot's kept runs: no model, no GPU, deterministic.

A unit is (problem, seed); every arm runs every unit. A run killed at its hard limit counts as failed (and is listed).

  arms          passes per arm (Wilson 95 %), per family too; seconds, tokens and hint tokens
  vs N          for D, A and G against N: rescues (the arm passed, N failed), losses (the reverse), net = (rescues -
                losses) / units, its 95 % interval by resampling PROBLEMS (their seeds together: three seeds are not
                three problems; scripts/bench/paired_stats.py paired_bootstrap, seed 42)
  recoverable   per family: the units where D fails and an admissible alternative (A or N) passes, over the family's
                units (an optimistic ceiling, sampling noise included), and the units each alternative LOSES where D
                passed; a problem's rescue is repeatable when it holds on >= thresholds.repeatable_seeds seeds
  collapsed     units where A had no second admissible card (A = D) and where D sent no hint (D = N)
  hints         D's choice per problem against the problem's expected methods: a hint on a silence problem, the
                obvious (wrong) method on a contrast problem, a library gap
  decision      in this order: incomplete (fewer runs than planned); STOP, the generic cue explains D's gain (net G >=
                net D - margin, net D > 0); STOP, a fixed action explains the gains (oracle of D/N/A - the best single
                arm <= margin units: implement "always that arm" and retest, no learned ranker); CONTINUE to RSN-M3
                (repeatable recoverable misses in >= min_families families); else DEFER (no repeatable difference)
  RSN-DATA      the D, N and A runs through the existing builder (engine/agents/reasoning/learning_data.py: scrubber,
                leak guard, signed effects against N); G is a control and never a learning row
"""

from __future__ import annotations

import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

ARMS = ("D", "N", "A", "G")
ALTERNATIVES = ("A", "N")                         # the admissible alternatives to D (G is a control)
COMPARED = ("D", "A", "G")                        # each against N
BOOTSTRAP_SAMPLES, BOOTSTRAP_SEED = 10_000, 42


def units(runs: list[dict], arm: str, cases: set[str] | None = None) -> dict[tuple[str, int], dict]:
    """paired_stats' units of one arm: (case, seed) -> {"passed", "seconds"}."""
    return {(r["case"], int(r["seed"])): {"passed": bool(r.get("passed")), "seconds": float(r.get("seconds") or 0)}
            for r in runs if r["arm"] == arm and (cases is None or r["case"] in cases)}


def versus(runs: list[dict], arm: str, baseline: str = "N", cases: set[str] | None = None) -> dict[str, Any]:
    """Rescues, losses and net of `arm` against `baseline` on the units both ran, with the problems-resampled 95 %
    interval of the net (= the difference of pass rates)."""
    from paired_stats import paired_bootstrap

    base, other = units(runs, baseline, cases), units(runs, arm, cases)
    keys = sorted(set(base) & set(other))
    rescues = sum(other[k]["passed"] and not base[k]["passed"] for k in keys)
    losses = sum(base[k]["passed"] and not other[k]["passed"] for k in keys)
    found = paired_bootstrap({k: base[k] for k in keys}, {k: other[k] for k in keys}, samples=BOOTSTRAP_SAMPLES,
                             seed=BOOTSTRAP_SEED) if keys else {}
    return {"units": len(keys), "rescues": rescues, "losses": losses,
            "net": round((rescues - losses) / len(keys), 4) if keys else None,
            "net_lo": found.get("pass_diff_lo"), "net_hi": found.get("pass_diff_hi")}


def arm_table(runs: list[dict], cases_by_family: dict[str, set[str]]) -> dict[str, dict]:
    from paired_stats import wilson

    table = {}
    for arm in ARMS:
        mine = [r for r in runs if r["arm"] == arm]
        passes = sum(bool(r.get("passed")) for r in mine)
        low, high = wilson(passes, len(mine)) if mine else (None, None)
        table[arm] = {"runs": len(mine), "passes": passes, "low": low, "high": high,
                      "families": {family: sum(bool(r.get("passed")) for r in mine if r["case"] in cases)
                                   for family, cases in cases_by_family.items()},
                      "seconds_median": statistics.median([float(r.get("seconds") or 0) for r in mine]) if mine
                      else None,
                      "tokens_median": statistics.median([int(r.get("tokens") or 0) for r in mine]) if mine else None,
                      "hint_tokens_mean": round(statistics.mean([int((r.get("hint") or {}).get("tokens") or 0)
                                                                 for r in mine]), 1) if mine else None,
                      "capped": sum(bool(r.get("capped")) for r in mine),
                      "killed": sum(bool(r.get("killed")) for r in mine)}
    return table


def recoverable(runs: list[dict], cases: dict[str, dict], repeatable_seeds: int) -> dict[str, dict]:
    """Per family (module docstring)."""
    by_arm = {arm: units(runs, arm) for arm in ARMS}
    keys = sorted(set.intersection(*(set(by_arm[arm]) for arm in ("D", *ALTERNATIVES))) if by_arm["D"] else set())
    found: dict[str, dict] = {}
    for family in sorted({c["family"] for c in cases.values()}):
        mine = [k for k in keys if cases.get(k[0], {}).get("family") == family]
        misses = [k for k in mine if not by_arm["D"][k]["passed"] and any(by_arm[a][k]["passed"] for a in ALTERNATIVES)]
        per_problem: dict[str, int] = {}
        for case, _seed in misses:
            per_problem[case] = per_problem.get(case, 0) + 1
        found[family] = {
            "units": len(mine), "recoverable": len(misses),
            "share": round(len(misses) / len(mine), 4) if mine else None,
            "rescued_by": {a: sum(1 for k in misses if by_arm[a][k]["passed"]) for a in ALTERNATIVES},
            "lost_by": {a: sum(1 for k in mine if by_arm["D"][k]["passed"] and not by_arm[a][k]["passed"])
                        for a in ALTERNATIVES},
            "repeatable": sorted(case for case, count in per_problem.items() if count >= repeatable_seeds)}
    return found


def collapsed(runs: list[dict]) -> dict[str, int]:
    pilot = [(r["arm"], r.get("pilot") or {}) for r in runs]
    return {"A_equals_D": sum(1 for arm, p in pilot if arm == "A" and p.get("collapsed") == "D"),
            "D_silent": sum(1 for arm, p in pilot if arm == "D" and p.get("default") == "silence"),
            "no_record": sum(1 for _arm, p in pilot if not p)}


def hints(runs: list[dict], cases: dict[str, dict]) -> list[dict]:
    """D's choice per problem, against the problem's expected methods (module docstring)."""
    rows = []
    for case_id, case in sorted(cases.items()):
        chosen = [str((r.get("pilot") or {}).get("default") or "silence") for r in runs
                  if r["arm"] == "D" and r["case"] == case_id]
        expected = case.get("expected") or []
        method_ids = [c.split("@", 1)[0] for c in chosen]
        rows.append({"case": case_id, "family": case["family"], "contrast": case.get("contrast", False),
                     "expected": expected, "chosen": chosen,
                     "fits": sum(1 for m in method_ids if m in expected),
                     "hint_on_silence": sum(1 for m in method_ids if not expected and m != "silence"),
                     "obvious_chosen": sum(1 for m in method_ids if case.get("obvious") and m == case["obvious"]),
                     "gap": [e for e in expected if e.startswith("gap:")]})
    return rows


def decide(report: dict, thresholds: dict, planned: int) -> dict[str, str]:
    """The pre-registered decision (module docstring)."""
    if report["graded"] < planned:
        return {"decision": "incomplete", "why": f"{report['graded']} of {planned} runs: no decision before all ran"}
    net = {arm: (report["vs_silence"][arm]["net"] or 0.0) for arm in COMPARED}
    if net["D"] > 0 and net["G"] >= net["D"] - float(thresholds["generic_cue_margin"]):
        return {"decision": "stop_generic_cue",
                "why": f"the generic cue's net {net['G']:+.3f} matches the method hint's {net['D']:+.3f}: any extra "
                       "text explains the gain; implement that rule instead and stop (no learned ranker)"}
    oracle, best_arm, best = report["oracle"], report["best_fixed_arm"], report["best_fixed"]
    if oracle - best <= int(thresholds["fixed_action_margin"]):
        return {"decision": "stop_fixed_action",
                "why": f"always {best_arm} passes {best} of the {oracle} units any of D/N/A passes: a fixed action "
                       f"explains the gains; implement 'always {best_arm}' and retest, no learned ranker"}
    families = [family for family, row in report["recoverable"].items() if row["repeatable"]]
    if len(families) >= int(thresholds["min_families"]):
        return {"decision": "continue_rsn_m3",
                "why": f"repeatable recoverable misses in {len(families)} families ({', '.join(families)}): RSN-M3 "
                       "may learn from these rows (validated on separate families)"}
    return {"decision": "defer", "why": f"repeatable recoverable misses in {len(families)} family(ies), fewer than "
                                        f"{thresholds['min_families']}: the differences do not repeat across seeds; "
                                        "defer training and report why"}


def analyse(runs: list[dict], cases: list[dict], plan: dict) -> dict[str, Any]:
    """The whole report of the kept runs (module docstring)."""
    by_id = {c["id"]: c for c in cases}
    families = {f: {c["id"] for c in cases if c["family"] == f} for f in sorted({c["family"] for c in cases})}
    graded = [r for r in runs if r["arm"] in ARMS and r["case"] in by_id]
    thresholds = plan["thresholds"]
    report: dict[str, Any] = {"graded": len(graded), "planned": int(thresholds["max_runs"]),
                              "arms": arm_table(graded, families)}
    report["vs_silence"] = {arm: versus(graded, arm) for arm in COMPARED}
    report["vs_silence_by_family"] = {family: {arm: versus(graded, arm, cases=ids) for arm in COMPARED}
                                      for family, ids in families.items()}
    report["recoverable"] = recoverable(graded, by_id, int(thresholds["repeatable_seeds"]))
    triples = {arm: units(graded, arm) for arm in ("D", *ALTERNATIVES)}
    keys = set.intersection(*(set(u) for u in triples.values())) if all(triples.values()) else set()
    report["oracle"] = sum(1 for k in keys if any(triples[a][k]["passed"] for a in triples))
    passes = {arm: sum(1 for k in keys if triples[arm][k]["passed"]) for arm in triples}
    report["best_fixed_arm"] = max(sorted(passes), key=lambda arm: passes[arm]) if passes else ""
    report["best_fixed"] = passes.get(report["best_fixed_arm"], 0)
    report["collapsed"] = collapsed(graded)
    report["hints"] = hints(graded, by_id)
    report["killed"] = sorted(f"{r['case']}#{r['seed']}/{r['arm']}" for r in graded if r.get("killed"))
    report["provenance"] = {key: sorted({str(r.get(key) or "") for r in graded} - {""})
                            for key in ("commit", "settings", "model_digest")}
    report.update(decide(report, thresholds, report["planned"]))
    return report


def learning_rows(runs: list[dict]) -> tuple[list[dict], dict]:
    """RSN-DATA rows of the D, N and A runs (module docstring); N's records last so that each hinted row is signed
    against N's silent run of the same problem and seed (learning_data.signed_effects keeps the last silent run)."""
    from engine.agents.reasoning import learning_data

    order = {"D": 0, "A": 1, "N": 2}
    records = [r["record"] for r in sorted(runs, key=lambda r: (order.get(r["arm"], 9), r["case"], r["seed"]))
               if r["arm"] in order and isinstance(r.get("record"), dict)]
    return learning_data.build(records)


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:+.1f}"


def text(report: dict) -> str:
    """The report in plain lines."""
    lines = [f"RSN-M2 pilot: {report['graded']} of {report['planned']} runs graded"]
    for arm, row in report["arms"].items():
        interval = f" [{row['low'] * 100:.0f}-{row['high'] * 100:.0f} %]" if row["low"] is not None else ""
        lines.append(f"  {arm}: {row['passes']}/{row['runs']} passed{interval}; by family "
                     + ", ".join(f"{f} {n}" for f, n in row["families"].items())
                     + f"; median {row['seconds_median'] or 0:.0f} s, {row['tokens_median'] or 0:.0f} tokens, hint "
                     f"{row['hint_tokens_mean'] or 0:.0f} tokens; capped {row['capped']}, killed {row['killed']}")
    for arm, row in report["vs_silence"].items():
        lines.append(f"  {arm} vs N: rescues {row['rescues']}, losses {row['losses']}, net {_pct(row['net'])} pp "
                     f"(95 % {_pct(row['net_lo'])} .. {_pct(row['net_hi'])}) on {row['units']} units")
    for family, row in report["recoverable"].items():
        lines.append(f"  {family}: recoverable {row['recoverable']}/{row['units']} (A {row['rescued_by']['A']}, "
                     f"N {row['rescued_by']['N']}); lost vs D: A {row['lost_by']['A']}, N {row['lost_by']['N']}; "
                     f"repeatable: {', '.join(row['repeatable']) or 'none'}")
    lines.append(f"  oracle D/N/A {report['oracle']}, best fixed {report['best_fixed_arm']} {report['best_fixed']}; "
                 f"collapsed: A=D {report['collapsed']['A_equals_D']}, D silent {report['collapsed']['D_silent']}")
    for row in report["hints"]:
        lines.append(f"  {row['case']}: expected {', '.join(row['expected']) or 'silence'}; D chose "
                     f"{', '.join(row['chosen']) or '-'}" + (f"; hint on a silence problem x{row['hint_on_silence']}"
                                                            if row["hint_on_silence"] else ""))
    provenance = report.get("provenance") or {}
    if len(provenance.get("commit") or []) > 1 or len(provenance.get("settings") or []) > 1:
        lines.append(f"  note: runs from {len(provenance.get('commit') or [])} commit(s) and "
                     f"{len(provenance.get('settings') or [])} settings digest(s) (sessions on different days)")
    lines.append(f"DECISION: {report['decision']} - {report['why']}")
    return "\n".join(lines)
