"""
Two offline looks at the recorded coding steps (coding_step_traces.py); no model, nothing written, nothing changed.

  lost calls    calls that ended at the output limit (done_reason "length") with no usable call: seconds per night and
                task, the limit each one hit and what chose it (the step output cap under the turn's deadline,
                engine/agents/loop/step_output_cap.py limit(), or another num_predict)
  silent stop   would a shorter limit on SILENCE have saved time? While a model writes a tool call Ollama sends
                nothing: the silent seconds of a call are the tokens in neither its text nor its thinking (four
                characters a token, as cut_call.py counts), at the call's own speed. For each limit: the seconds saved
                on the lost calls, and the good calls it would have cut with the seconds they had cost. The traces hold
                no arrival times: the silence is an estimate, taken as one stretch at the end of the call.

    python scripts/bench/coding_step_losses.py FOLDER [FOLDER ...]        (run folders, "*" allowed)
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from coding_step_traces import Call, Turn, load_turns  # noqa: E402
from engine.agents.loop.cut_call import CHARS_PER_TOKEN  # noqa: E402

LIMITS_S = (15, 20, 30, 45, 60, 90, 120)
_LEFT = re.compile(r"(\d+) s left")


def silent_s(call: Call) -> float:
    """Seconds of the call spent on tokens that no text or thinking shows."""
    record = call.record
    tokens = record.get("eval_count") or 0
    visible = ((record.get("content_chars") or 0) + (record.get("thinking_chars") or 0)) / CHARS_PER_TOKEN
    return max(0.0, tokens - visible) / tokens * call.gen_s if tokens else 0.0


def cap_before(turn: Turn, call: Call) -> dict | None:
    """The last step_output_cap event before the call."""
    events = turn.before if call.index == 0 else turn.calls[call.index - 1].events
    return next((item for item in reversed(events) if item.get("kind") == "step_output_cap"), None)


def lost_calls(turns: list[Turn]) -> list[dict]:
    found = []
    for turn in turns:
        for call in turn.calls:
            record = call.record
            if record.get("kind") != "step" or record.get("done_reason") != "length" or call.calls:
                continue
            event, limit = cap_before(turn, call), call.options.get("num_predict")
            by_cap = bool(event) and event.get("cap") == limit
            left = _LEFT.search(str(event.get("text") or "")) if by_cap else None
            found.append({"night": turn.night, "task": turn.task, "call": call.index + 1, "limit": limit,
                          "tokens": record.get("eval_count"), "seconds": float(record.get("wall_s") or call.gen_s),
                          "silent_s": silent_s(call), "chosen_by": "step output cap" if by_cap else "other",
                          "left_s": int(left.group(1)) if left else None})
    return found


def silence(turns: list[Turn], limits=LIMITS_S) -> list[dict]:
    """Per limit: seconds saved on the lost calls; the good calls cut and what they had cost when stopped there."""
    lost, good = [], []
    for turn in turns:
        for call in turn.calls:
            if call.record.get("kind") == "step" and call.record.get("eval_count"):
                if call.calls:
                    good.append((silent_s(call), turn.task))
                elif call.record.get("done_reason") == "length":
                    lost.append(silent_s(call))
    rows = []
    for limit in limits:
        cut = [item for item in good if item[0] > limit]
        rows.append({"limit_s": limit, "saved_s": sum(max(0.0, value - limit) for value in lost),
                     "lost_calls_cut": sum(value > limit for value in lost), "lost_calls": len(lost),
                     "good_calls_cut": len(cut), "good_calls": len(good), "good_tasks": len({task for _, task in cut}),
                     "wasted_s": limit * len(cut)})         # written, then thrown away; the call must be made again
    return rows


def report(turns: list[Turn]) -> str:
    lost = lost_calls(turns)
    per: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in lost:
        per[(row["night"], row["task"])].append(row)
    lines = [f"{len(turns)} turns, {sum(turn.unreadable for turn in turns)} calls not rebuilt",
             f"lost calls: {len(lost)}, {sum(row['seconds'] for row in lost):.0f} s"]
    for (night, task), rows in sorted(per.items()):
        what = ", ".join(f"#{row['call']} {row['seconds']:.0f} s at {row['limit']} tokens ({row['chosen_by']}"
                         + (f", {row['left_s']} s left" if row["left_s"] is not None else "") + ")" for row in rows)
        lines.append(f"  {night} {task}: {sum(row['seconds'] for row in rows):.0f} s: {what}")
    for name, key in (("night", "night"), ("task", "task")):
        total: dict[str, float] = defaultdict(float)
        for row in lost:
            total[row[key]] += row["seconds"]
        lines.append(f"  per {name}: " + ", ".join(f"{item} {value:.0f} s" for item, value in sorted(total.items())))
    lines.append("stop after so many silent seconds:")
    for row in silence(turns):
        lines.append(f"  {row['limit_s']:>4} s: saves {row['saved_s']:.0f} s on {row['lost_calls_cut']} of "
                     f"{row['lost_calls']} lost calls; cuts {row['good_calls_cut']} of {row['good_calls']} good calls "
                     f"({row['good_tasks']} tasks), {row['wasted_s']:.0f} s thrown away")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("folders", nargs="+", help="run folders of the coding bench")
    print(report(load_turns(parser.parse_args(argv).folders)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
