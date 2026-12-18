"""
Trials screens-chat, screens-code, screens-engine and screens-media (scripts/trials/run_all.py): the switch screens
of one group (screens_<group>.py) on their own staging copies (one per distinct arm settings, an empty data folder
each, started and stopped here: the runner's shared copy is stopped before, Trial.own_staging), then the judge's
questions (if the trial judge-validation passed its calibration), then the pre-registered decision per switch
(screens.py). Writes <trial>.verdicts.json (the runner moves it into switch_verdicts.jsonl), <trial>.runs.json (every
run: the evidence) and the facts. While the GPU is busy (a chat on the live CarlEgid, or the owner's pause) it waits
before the next run. With --checkpoint, the runs are saved after each staging copy and a copy whose runs are all saved
is not started again: stopped by the owner's pause.py --free-gpu, the trial goes on from there (run_all.py keeps the
file across the pause and a --resume, and removes it before a fresh run).
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import screen_runner as sr  # noqa: E402
import trial_common as common  # noqa: E402
import verdicts as vd  # noqa: E402

GROUPS = ("chat", "code", "engine", "media")


def judge_valid(path: Path | None) -> bool:
    """The judge counts only when judge-validation recorded valid: true (kappa >= its threshold) in its facts."""
    if path is None or not path.is_file():
        return False
    try:
        return bool((json.loads(path.read_text(encoding="utf-8")).get("numbers") or {}).get("screens_judge_valid"))
    except (OSError, ValueError):
        return False


def serialise(result: sr.GroupRun) -> dict:
    return {"copies_started": result.copies_started, "failed": result.failed, "seconds": result.seconds,
            "runs": [{"copy": key[0], "arm": key[1], "probe": json.loads(key[2])[0][:120] or json.loads(key[2])[6],
                      "fields": key[3], **{k: v for k, v in run.items() if k != "memories"}}
                     for key, run in result.runs.items()]}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--group", choices=GROUPS, required=True)
    parser.add_argument("--trial", required=True, help="the trial id (the verdicts' trial field)")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--samples", type=Path, default=None, help="screen_samples.py's folder (media, uploads)")
    parser.add_argument("--judge-facts", type=Path, default=None, help="judge-validation's facts JSON")
    parser.add_argument("--model", default="", help="default: the group's MODEL")
    parser.add_argument("--judge-model", default="qwen3.5:9b")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--yarn-gguf", type=Path, default=None, help="the qwen3 GGUF of the YaRN screen (engine)")
    parser.add_argument("--slot-min", type=float, default=0.0,
                        help="no copy or run starts after it (their screens: not_measured); the verdicts are still "
                             "written before the runner's cap")
    parser.add_argument("--checkpoint", type=Path, default=None, help="the runs saved after each copy (resumable)")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    module = importlib.import_module(f"screens_{args.group}")
    model = args.model or module.MODEL
    out = args.facts.parent
    numbers: dict = {}
    status, text, rows = "failed", "", []
    from trial_staging import StagingCopy
    from supervise import gpu_busy_reason

    def make_copy(name: str, settings: list[str]):
        filled = [item.replace("{yarn_gguf}", str(args.yarn_gguf or "")) for item in settings]
        return StagingCopy(f"trials-{args.date}-{args.group}-{name}"[:60], [*filled, f"ollama.default_model={model}"],
                           out / f"{args.trial}.staging.log")

    def make_runner(copy):
        os.environ.update(copy.env)                       # the copy's authority and configuration for the client
        if args.group == "code":
            return sr.CodeRunner(copy.url, {**os.environ, **copy.env}, model, args.work / "bench",
                                 module.TASK_TIMEOUT_S)
        other = getattr(module, "EVICTOR", args.judge_model)
        return sr.ChatRunner(common.client(copy.url), model, args.work, args.samples or args.work,
                             evict=sr.evictor(other), data_dir=getattr(copy, "data_dir", None), other_model=other,
                             yarn_gguf=args.yarn_gguf)

    def busy_wait() -> float:
        return common.wait_while_busy(gpu_busy_reason, lambda: None, lambda: None)

    try:
        args.work.mkdir(parents=True, exist_ok=True)
        save = (lambda runs: sr.save_checkpoint(args.checkpoint, runs)) if args.checkpoint else None
        result = sr.run_group(module, make_copy, make_runner, busy_wait, log=lambda line: print(line, flush=True),
                              slot_s=args.slot_min * 60, restored=sr.load_checkpoint(args.checkpoint), save=save)
        valid = judge_valid(args.judge_facts)
        sr.judge_runs(module, result, sr.OllamaJudge(args.judge_model), valid)
        evidence = f"{args.trial}.runs.json"
        (out / evidence).write_text(json.dumps(serialise(result), indent=1, ensure_ascii=False, default=str),
                                    encoding="utf-8")
        rows = sr.decide_group(module, result, args.trial, valid, evidence)
        counted = vd.counts(rows)
        numbers = {"verdicts": counted, "copies": result.copies_started, "copies_failed": result.failed,
                   "copies_from_checkpoint": result.copies_restored,
                   "runs": len(result.runs), "judge_valid": valid, "minutes": round(result.seconds / 60, 1),
                   "slot_over": result.late}
        status = "passed" if result.copies_started + result.copies_restored and not result.failed else "failed"
        text = (f"{len(module.SCREENS)} screens in {result.copies_started} copies, {len(result.runs)} runs: "
                f"{counted['adopt']} adopt, {counted['keep_off']} keep off, {counted['not_measured']} not measured"
                + (" (the slot ran out before some runs)" if result.late else ""))
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        if rows:
            vd.write_trial(out, args.trial, rows)
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
