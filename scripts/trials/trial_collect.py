"""
How scripts/trials/run_all.py reads a trial back: its key numbers (COLLECTORS, by Trial.collect) and its per-switch
verdicts (VERDICT_READERS, by Trial.verdicts) for switch_verdicts.jsonl (verdicts.py). A wrapper that judges switches
writes <trial>.verdicts.json itself ("file"); for the existing benches the verdict is their own pre-registered rule,
read here from their output:

  pc51         bench_pc51.py's keep / drop per technique -> adopt / keep_off (error: keep_off, the rule's "no error")
  inf7         inf7_decode_bench.py: INF-7 KEEP -> steering.decode_loop = own; INF-8 KEEP with INF-7 KEEP ->
               steering.decode_int4 (it works only with the own loop); DROP / ERROR -> keep_off
  editor_live  editor_first_token_live.py: residency.prewarm_on_open adopted when the pre-warm arm's median time to the
               first token is at most PREWARM_SHARE x the cold arm's, every pre-warm actually loaded the model and no
               trial failed (its two other conditions, nothing loaded while Ollama is busy and never an eviction, are
               the engine's unit tests, not this run)
  proof_live   trial_proof_live.py's checks: agent.frontend_qa adopted when every check of the visual task holds and
               the bug task's checks (the control) hold too (verdicts_proof_live)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import trial_rule
import verdicts as vd

PREWARM_SHARE = 0.9
PC51_SWITCHES = {"compact_rows": "mlresearch.training_compact_rows", "precise_loss": "mlresearch.training_precise_loss",
                 "step_report": "mlresearch.training_step_report",
                 "recompute_measured": "mlresearch.training_recompute_measured"}


def _read_json(path: Path) -> dict | None:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


# --------------------------------------------------------------------------- #
# Key numbers
# --------------------------------------------------------------------------- #

def collect_facts(trial, ctx, exit_code: int | None, log: str) -> dict:
    facts = _read_json(ctx.facts(trial.id)) or {}
    status = facts.get("status") or ("passed" if exit_code == 0 else "failed")
    return {"status": status, "numbers": facts.get("numbers") or {}, "text": facts.get("text") or ""}


def collect_pc51(trial, ctx, exit_code: int | None, log: str) -> dict:
    found = _read_json(ctx.out / "pc51-techniques.bench.json") or {}
    lines = found.get("lines") or []
    verdicts = {f"{line['backend']}/{line['technique']}": line.get("verdict") or "baseline" for line in lines}
    numbers = {"verdicts": verdicts, "step_s": {f"{l['backend']}/{l['technique']}": l.get("step_s") for l in lines}}
    ran = bool(lines) and all(line.get("runs") for line in lines)
    errors = [name for name, verdict in verdicts.items() if verdict == "error"]
    text = ("verdicts: " + ", ".join(f"{k} {v}" for k, v in verdicts.items() if v != "baseline")) if lines else \
        "no table written"
    return {"status": "passed" if exit_code == 0 and ran and not errors else "failed", "numbers": numbers,
            "text": text}


def collect_editor_live(trial, ctx, exit_code: int | None, log: str) -> dict:
    summary = (_read_json(ctx.out / "pc24-editor-live.bench.json") or {}).get("summary") or {}
    cold, warm = (summary.get(arm, {}).get("median_ttft_s") for arm in ("cold", "prewarm"))
    text = f"median first token: cold {cold} s, pre-warm {warm} s" if cold is not None else "no rows"
    return {"status": "passed" if exit_code == 0 and cold is not None and warm is not None else "failed",
            "numbers": {"cold_median_ttft_s": cold, "prewarm_median_ttft_s": warm}, "text": text}


def collect_smoke(trial, ctx, exit_code: int | None, log: str) -> dict:
    start = log.rfind('{\n  "engine"')
    try:
        found = json.JSONDecoder().raw_decode(log[start:])[0] if start >= 0 else {}
    except ValueError:
        found = {}
    results = found.get("results") or []
    statuses = {str(r.get("number", r.get("scenario", "?"))): r.get("status") for r in results}
    passed = exit_code == 0 and found.get("ok") and "PASS" in statuses.values()     # a SKIP alone proves nothing
    return {"status": "passed" if passed else "failed",
            "numbers": {"scenarios": statuses}, "text": f"scenario 9: {', '.join(statuses.values()) or 'no result'}"}


def collect_docker(trial, ctx, exit_code: int | None, log: str) -> dict:
    found = re.findall(r"== (PASSED|FAILED) in (\d+) s", log)
    seconds = int(found[-1][1]) if found else None
    return {"status": "passed" if exit_code == 0 else "failed", "numbers": {"seconds": seconds},
            "text": f"docker_smoke.sh {found[-1][0] if found else 'ended'}" + (f" in {seconds} s" if seconds else "")}


def collect_inf7(trial, ctx, exit_code: int | None, log: str) -> dict:
    found = _read_json(ctx.out / "inf7-decode.bench.json") or {}
    verdicts = found.get("verdicts") or {}
    rates = {arm: (row or {}).get("median_tok_s") for arm, row in (found.get("arms") or {}).items()}
    text = ("decode tokens/s " + ", ".join(f"{arm} {rate}" for arm, rate in rates.items()) + "; verdicts "
            + ", ".join(f"{item} {verdict}" for item, verdict in verdicts.items())) if verdicts else "no result written"
    return {"status": "passed" if exit_code == 0 and verdicts and "ERROR" not in verdicts.values() else "failed",
            "numbers": {"tok_s": rates, "agreement": found.get("agreement") or {}, "verdicts": verdicts},
            "text": text}


def collect_review(trial, ctx, exit_code: int | None, log: str) -> dict:
    summary = (_read_json(ctx.out / "pc8-review-seeded.bench.json") or {}).get("summary") or {}
    recall, fp = summary.get("recall"), summary.get("fp_per_10_clean")
    text = (f"recall {recall} ({summary.get('found')}/{summary.get('seeds')}), {fp} false positives per 10 clean, "
            f"p50 {(summary.get('review_seconds') or {}).get('p50')} s a review") if summary else "no result written"
    return {"status": "passed" if exit_code == 0 and summary else "failed",
            "numbers": {"recall": recall, "fp_per_10_clean": fp, "by_kind": summary.get("by_kind"),
                        "targets_met": (summary.get("targets") or {}).get("met")}, "text": text}


def collect_localization(trial, ctx, exit_code: int | None, log: str) -> dict:
    found = _read_json(ctx.out / "pc8-localization.bench.json") or {}
    summary = found.get("summary") or {}
    return {"status": "passed" if exit_code == 0 and summary else "failed", "numbers": {"summary": summary},
            "text": ("summary: " + json.dumps(summary)[:300]) if summary else "no result written"}


COLLECTORS = {"facts": collect_facts, "pc51": collect_pc51, "editor_live": collect_editor_live, "inf7": collect_inf7,
              "smoke": collect_smoke, "docker": collect_docker, "review": collect_review,
              "localization": collect_localization}


# --------------------------------------------------------------------------- #
# Per-switch verdicts (the pre-registered rules of the benches, read from their output)
# --------------------------------------------------------------------------- #

def verdicts_file(trial, ctx) -> list[dict]:
    return vd.read_trial(ctx.out, trial.id)


def verdicts_pc51(trial, ctx) -> list[dict]:
    evidence = "pc51-techniques.bench.json"
    lines = (_read_json(ctx.out / evidence) or {}).get("lines") or []
    rows = []
    for line in lines:
        switch = PC51_SWITCHES.get(line.get("technique") or "")
        if switch is None:
            continue
        verdict = line.get("verdict")
        if verdict not in ("keep", "drop", "error"):
            continue
        reason = (f"{line['backend']}/{line['technique']}: the bench's rule says {verdict} (median step "
                  f"{line.get('step_s')} s, loss difference {line.get('loss_max_diff')})")
        judged = {"no_loss": False} if verdict == "error" else {"both": verdict == "keep"}     # an error: it broke
        rows.append(trial_rule.row(switch, trial.id, figure=reason, evidence=evidence, **judged))
    return rows


def verdicts_inf7(trial, ctx) -> list[dict]:
    evidence = "inf7-decode.bench.json"
    found = (_read_json(ctx.out / evidence) or {}).get("verdicts") or {}
    loop, int4 = found.get("INF-7"), found.get("INF-8")
    rows = []
    if loop in ("KEEP", "DROP", "ERROR"):
        judged = {"no_loss": False} if loop == "ERROR" else {"both": loop == "KEEP"}
        rows.append(trial_rule.row("steering.decode_loop", trial.id, evidence=evidence, value="own", **judged,
                                   figure=f"INF-7 {loop} (own loop at >= 1.5 x the current decode tokens/s, "
                                          "agreement >= 99 %)"))
    if int4 in ("KEEP", "DROP", "ERROR"):
        why = f"INF-8 {int4}" + ("" if loop == "KEEP" else f"; it works only with the own loop, which is {loop}")
        judged = {"no_loss": False} if int4 == "ERROR" else {"both": int4 == "KEEP" and loop == "KEEP"}
        rows.append(trial_rule.row("steering.decode_int4", trial.id, figure=why, evidence=evidence, **judged))
    return rows


def verdicts_editor_live(trial, ctx) -> list[dict]:
    evidence = "pc24-editor-live.bench.json"
    found = _read_json(ctx.out / evidence) or {}
    summary, rows = found.get("summary") or {}, found.get("rows") or []
    cold, warm = (summary.get(arm, {}).get("median_ttft_s") for arm in ("cold", "prewarm"))
    if cold is None or warm is None:
        return []
    skipped = [row for row in rows if row.get("arm") == "prewarm"          # engine/integrations/editor_prewarm.py
               and (row.get("prewarm") or {}).get("state") not in ("loading", "loaded")]
    gain = warm <= PREWARM_SHARE * cold
    reason = f"median first token cold {cold} s, pre-warm {warm} s (adopt at <= {PREWARM_SHARE:g} x cold)"
    if skipped:
        reason += f"; {len(skipped)} pre-warm(s) skipped by the engine ({(skipped[0].get('prewarm') or {}).get('state')})"
    return [trial_rule.row("residency.prewarm_on_open", trial.id, no_loss=True, gain=gain and not skipped,
                           figure=f"{reason} (a pre-warm loads the model earlier; the answer is the same model's)",
                           evidence=evidence)]


def verdicts_proof_live(trial, ctx) -> list[dict]:
    """agent.frontend_qa from PC-8 C's visual task. Its off arm gives no browser evidence by construction, so the
    probe is the visual task's B checks (the path fails before, passes after, two screenshots, console errors listed)
    and the control the bug task's A checks (a non-visual change, with frontend_qa on as well, still proved)."""
    evidence = f"{trial.id}.facts.json"
    checks = ((_read_json(ctx.facts(trial.id)) or {}).get("numbers") or {}).get("checks") or {}
    probe = {name: item for name, item in checks.items() if name.startswith("B.")}
    control = {name: item for name, item in checks.items() if name.startswith("A.")}
    if not probe or any(item.get("ok") is None for item in probe.values()):
        why = next((item.get("detail") for item in probe.values() if item.get("ok") is None), "no B check recorded")
        return [vd.row("agent.frontend_qa", trial.id, "not_measured", f"the visual task was not measured: {why}",
                       evidence)]
    failed = [name for name, item in probe.items() if item.get("ok") is False]
    worse = [name for name, item in control.items() if item.get("ok") is False]
    reason = (f"visual task: {len(probe) - len(failed)}/{len(probe)} B checks hold"
              + (f" (failed: {', '.join(failed)})" if failed else "")
              + (f"; control (bug task) failed: {', '.join(worse)}" if worse else "; control (bug task) holds"))
    return [trial_rule.row("agent.frontend_qa", trial.id, no_loss=bool(control) and not worse, gain=not failed,
                           figure=reason, evidence=evidence)]


VERDICT_READERS = {"file": verdicts_file, "pc51": verdicts_pc51, "inf7": verdicts_inf7,
                   "editor_live": verdicts_editor_live, "proof_live": verdicts_proof_live}


def trial_verdicts(trial, ctx, status: str, reason: str) -> list[dict]:
    """Every switch the trial covers has a line: its own verdict, else not_measured with why (verdicts.complete)."""
    if not trial.switches:
        return []
    found = VERDICT_READERS[trial.verdicts](trial, ctx) if status not in ("skipped",) else []
    why = {"skipped": f"the trial was skipped: {reason}", "stopped": f"the trial was stopped: {reason}"}.get(
        status, "the trial gave no verdict for it (see its log)")
    return vd.complete(trial.id, trial.switches, found, why)
