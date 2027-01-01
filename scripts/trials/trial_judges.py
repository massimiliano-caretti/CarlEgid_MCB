"""
Trial judge-validation (scripts/trials/run_all.py): the validation of the model judges that have not been validated
yet (README "Not implemented yet"), reduced to the two the trials use:

  1  the screens' judge (screen_runner.OllamaJudge, qwen3.5:9b, temperature 0) on eval/trials/judge_calibration.jsonl:
     20 hand-labelled answers to the exact questions the screens ask (written 2026-12-11, before any run; invented
     texts, no private data). Pre-registered: the judge is VALID when Cohen's kappa >= KAPPA_MIN and it gave a yes or
     no to every item; the screens count a judge check only when it is valid (else those switches are not_measured).
  2  the present-world judge (engine/agents/review/present_world.py) on its local labelled set
     (scripts/eval/present_world_judge.py --model qwen3.5:4b; data/eval/present_world, the owner's own set, read
     only): agent.present_world_check (on = caveat) is adopted when it misses no claim AND has fewer false alarms
     than the word rule (its on_when); without the set it is not_measured.
Not covered here: the RAG judge (already validated: kappa 1.0 on 70 labels, docs/CLAIMS.md) and the judges of plans
not in this run. A reduced validation: 20 items give a wide interval; it gates the screens, it is not a claim.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import screen_runner as sr  # noqa: E402
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

ROOT = common.ROOT
CALIBRATION = ROOT / "eval" / "trials" / "judge_calibration.jsonl"
PRESENT_WORLD_SET = ROOT / "data" / "eval" / "present_world" / "candidates.jsonl"
KAPPA_MIN = 0.6
TRIAL = "judge-validation"


def kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa of two yes / no raters (None for no pair; 1.0 when both always agree on one class)."""
    if not pairs:
        return None
    n = len(pairs)
    observed = sum(1 for a, b in pairs if a == b) / n
    yes_a, yes_b = sum(1 for a, _ in pairs if a) / n, sum(1 for _, b in pairs if b) / n
    expected = yes_a * yes_b + (1 - yes_a) * (1 - yes_b)
    return 1.0 if expected >= 1.0 else round((observed - expected) / (1 - expected), 3)


def calibrate(items: list[dict], judge) -> dict:
    answers = [judge(item["question"], item["message"], item["answer"], item.get("tools") or []) for item in items]
    pairs = [(bool(item["label"]), answer) for item, answer in zip(items, answers) if answer is not None]
    value = kappa(pairs)
    agreement = round(sum(1 for a, b in pairs if a == b) / len(pairs), 3) if pairs else None
    unanswered = sum(1 for answer in answers if answer is None)
    valid = value is not None and value >= KAPPA_MIN and unanswered == 0
    return {"screens_judge_kappa": value, "screens_judge_agreement": agreement, "screens_judge_items": len(items),
            "screens_judge_unanswered": unanswered, "screens_judge_valid": valid}


def present_world_verdict(result: dict | None, why: str = "") -> dict:
    if not result:
        return vd.row("agent.present_world_check", TRIAL, "not_measured", why or "no result", "", "caveat")
    judge, rule = result.get("judge") or {}, result.get("word_rule") or {}
    alarms, baseline = judge.get("false_alarm_rate"), rule.get("false_alarm_rate")
    figure = (f"judge: {judge.get('missed')} missed, false alarms {judge.get('false_alarm_rate')}; word rule: "
              f"{rule.get('false_alarm_rate')}")
    missed = judge.get("missed")
    return trial_rule.row("agent.present_world_check", TRIAL, no_loss=None if missed is None else missed == 0,
                          gain=None if alarms is None or baseline is None else alarms < baseline,
                          figure=f"no claim missed and fewer false alarms than the word rule needed: {figure}",
                          evidence=figure, value="caveat")


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default="qwen3.5:9b", help="the screens' judge")
    parser.add_argument("--present-world-model", default="qwen3.5:4b")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    out = args.facts.parent
    numbers: dict = {}
    status, text, rows = "failed", "", []
    try:
        items = [json.loads(line) for line in CALIBRATION.read_text(encoding="utf-8").splitlines() if line.strip()]
        numbers.update(calibrate(items, sr.OllamaJudge(args.model)))
        result, why = None, f"the labelled set {PRESENT_WORLD_SET.relative_to(ROOT)} is not on this computer"
        if PRESENT_WORLD_SET.is_file():
            done = subprocess.run([sys.executable, str(ROOT / "scripts" / "eval" / "present_world_judge.py"),
                                   "--model", args.present_world_model], cwd=str(ROOT), capture_output=True, text=True,
                                  timeout=1800)
            path = PRESENT_WORLD_SET.parent / f"judge_{args.present_world_model.replace(':', '_')}.json"
            result = json.loads(path.read_text(encoding="utf-8")) if done.returncode == 0 and path.is_file() else None
            why = "" if result else f"present_world_judge.py exited {done.returncode}: {done.stdout[-200:]}"
        rows = [present_world_verdict(result, why)]
        numbers["present_world"] = {key: (result or {}).get(key) for key in ("judge", "word_rule")}
        status = "passed"
        text = (f"screens' judge: kappa {numbers['screens_judge_kappa']} on {numbers['screens_judge_items']} items "
                f"({'valid' if numbers['screens_judge_valid'] else 'NOT valid'}); present world: {rows[0]['reason']}")
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        if rows:
            vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
