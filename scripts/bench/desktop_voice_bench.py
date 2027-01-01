"""
DESK-10: the desktop voice's latencies, measured on the REAL path (the endpointer, the recogniser, VoiceChat, the chat
turn, the desktop session, the gate) by the acceptance tests themselves, run `--repeats` times in fresh processes:

  end_to_input   from the end of the utterance (the endpoint decided; live also from the owner's last word) to the
                 first input sent to the program, for "scorri in basso" (an instant command: no model call); with
                 the scripted speech-to-text and, when the Piper voice and faster-whisper "small" are on this
                 computer, with the REAL local STT on the CPU (test_desktop_voice_live.py, real speech streamed at
                 real time)
  barge_in       from the owner's first sound (the push-to-talk press) to: no new step (hold_ms) and the input in
                 flight finished (quiet_ms), with every element action of the fixture app costing 150 ms

Nothing real is touched: no display, no microphone, no speakers, no model, no GPU (CUDA hidden from the processes).

    python scripts/bench/desktop_voice_bench.py [--repeats 10] [--no-live] [--out FILE]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTED = ("tests/unit/tools/desktop/test_desktop_voice.py::test_a_spoken_scroll_runs_without_a_model_once_the_"
            "utterance_ends",
            "tests/unit/tools/desktop/test_desktop_voice.py::test_barge_in_pauses_the_actions_within_the_running_"
            "input_and_continua_resumes")
LIVE = ("tests/unit/tools/desktop/test_desktop_voice_live.py::test_real_speech_scorri_in_basso_scrolls_with_no_"
        "model_call",)


def _run(tests: tuple[str, ...], out: Path, base: Path) -> int:
    env = {**os.environ, "CARLEGID_VOICE_BENCH": str(out), "CUDA_VISIBLE_DEVICES": ""}
    command = [sys.executable, "-m", "pytest", *tests, "-q", "-p", "no:cacheprovider", "--basetemp", str(base)]
    return subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode


def _summary(rows: list[dict]) -> dict:
    def stats(values: list[float]) -> dict:
        values = sorted(values)
        return {"n": len(values), "p50": round(statistics.median(values), 2),
                "p90": round(values[min(len(values) - 1, int(0.9 * len(values)))], 2), "max": round(values[-1], 2)}
    found: dict = {}
    for kind, stt in (("end_to_input", "scripted"), ("end_to_input", "faster-whisper small cpu int8")):
        chosen = [row for row in rows if row["kind"] == kind and row.get("stt") == stt]
        if chosen:
            keys = [key for key in ("to_final_ms", "to_input_ms", "word_to_input_ms") if key in chosen[0]]
            found[f"{kind} ({stt})"] = {key: stats([row[key] for row in chosen]) for key in keys}
    barges = [row for row in rows if row["kind"] == "barge_in"]
    if barges:
        found["barge_in (act 150 ms)"] = {key: stats([row[key] for row in barges]) for key in ("hold_ms", "quiet_ms")}
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--no-live", action="store_true", help="skip the real local STT on the CPU")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    out = args.out or ROOT / "eval" / "results" / "desk-10" / f"{stamp}_voice.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="carlegid_voicebench_", dir="/tmp"))
    failed = 0
    try:
        for repeat in range(args.repeats):
            failed += _run(SCRIPTED, out, base / f"s{repeat}") != 0
            if not args.no_live:
                failed += _run(LIVE, out, base / f"l{repeat}") not in (0, 5)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()] \
        if out.exists() else []
    print(json.dumps({"out": str(out.relative_to(ROOT) if out.is_relative_to(ROOT) else out),
                      "load_average": round(os.getloadavg()[0], 1), "failed_runs": failed,
                      "summary": _summary(rows)}, indent=1))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
