"""
Why a chat turn re-read its prompt, ranked by the seconds lost, and how many breaks the frozen prompt still leaves.

    python scripts/bench/prefix_breaks.py [--root data/traces] [--since 20261025]

Reads the turn traces (one file per turn, requests rebuilt by replaying their records) and compares the first step
request of each turn with the LAST request of the previous traced turn of the same chat, agent and model:
  - msg0: the section holding the first changed character (the backend re-reads from there), and every changed section;
  - tools, num_ctx, history (the messages after msg0 no longer extend the previous request).
Seconds lost: the prefill time of the turn minus what reading only its new messages would have taken. A call that
loaded the model counts apart (load_duration >= 0.25 s): no cache was left to break. Time to the first token beyond
load and prefill is reported as queue wait (the call stood behind another request on the model).

--- after: replays the same pairs with the frozen inputs of engine/agents/prompts/prompt_snapshot.py: memory index,
summary, available models and the project map stay as they were until a cut, the complex-task section lives in the
note, and the snapshot survives a restart. A section outside those (text edited in the code, instructions) still breaks.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NS = 1e9
LOAD_S = 0.25
CHARS_PER_TOKEN = 3.5
SECTION = re.compile(r"(?:^|\n\n)(## [^\n]*)")
FROZEN = {"memory_index", "summary", "complex_task", "environment", "project_map"}


@dataclass
class Turn:
    chat: str
    name: str
    label: str
    model: str
    first: list[dict]                 # the turn's first step request
    last: list[dict]                  # its last step request
    record: dict
    calls: list[dict] = field(default_factory=list)
    compacted: bool = False           # a compaction ran inside the turn


def read_turns(root: Path, since: str) -> list[Turn]:
    turns = []
    for path in sorted(root.glob("*/*.jsonl")):
        if path.name[:8] < since:
            continue
        messages: list[dict] = []
        turn = None
        compacted = False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("type") != "call":
                continue
            messages = messages[:record.get("shared_prefix") or 0] + (record.get("messages") or [])
            if record.get("kind") == "compaction":
                compacted = True
            if record.get("kind") != "step":
                continue
            if turn is None:
                label = "_".join(path.stem.split("_")[2:])
                turn = Turn(path.parent.name, path.name, label, record["model"], list(messages), [], record)
            turn.last = list(messages)
            turn.calls.append(record)
        if turn is not None and turn.first:
            turn.compacted = compacted
            turns.append(turn)
    return sorted(turns, key=lambda t: t.name)


def sections(text: str) -> dict[str, str]:
    """{heading: body}; the text before the first heading is "identity"."""
    marks = list(SECTION.finditer(text))
    found = {"identity": text[:marks[0].start()] if marks else text}
    for mark, following in zip(marks, [*marks[1:], None]):
        found[mark.group(1)] = text[mark.end():following.start() if following else len(text)]
    return found


def section_class(heading: str) -> str:
    for needle, name in (("Long-term memory index", "memory_index"), ("Summary of the earlier", "summary"),
                         ("Complex task mode", "complex_task"), ("Environment", "environment"),
                         ("Open code project", "project_map")):
        if needle in heading:
            return name
    return "prompt_text"


def changed_sections(old: str, new: str) -> tuple[str, list[str]]:
    """The class of the section of the first changed character, and the classes of every changed section."""
    before, after = sections(old), sections(new)
    classes = sorted({section_class(h) for h in {*before, *after} if before.get(h) != after.get(h)})
    position = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), min(len(old), len(new)))
    headings = [m.group(1) for m in SECTION.finditer(old[:position + 1])]
    first = section_class(headings[-1]) if headings else "prompt_text"
    around = position - 3 if position >= 3 else 0
    if "## Complex" in new[around:position + 10] or "## Complex" in old[around:position + 10]:
        first = "complex_task"
    return first, classes


def extends(old: list[dict], new: list[dict]) -> bool:
    return len(new) >= len(old) and old[1:] == new[1:len(old)]


def compare(previous: Turn, turn: Turn) -> dict:
    old, new = previous.last, turn.first
    old_zero = str(old[0].get("content") or "")
    new_zero = str(new[0].get("content") or "")
    first, classes = ("", [])
    if old_zero != new_zero:
        first, classes = changed_sections(old_zero, new_zero)
    record, ahead = turn.record, previous.calls[-1]
    durations = record.get("durations_ns") or {}
    read_s, load_s = durations.get("prompt_eval_duration", 0) / NS, durations.get("load_duration", 0) / NS
    prompt = record.get("prompt_eval_count") or 0
    added = sum(len(str(m.get("content") or "")) for m in new[len(old):]) / CHARS_PER_TOKEN
    lost = max(0.0, read_s * (1 - added / prompt)) if prompt else 0.0
    wait = max(0.0, (record.get("first_token_s") or 0) - read_s - load_s)
    window = (ahead.get("options") or {}).get("num_ctx"), (record.get("options") or {}).get("num_ctx")
    return {"first": first, "classes": classes, "tools": ahead.get("tools_hash") != record.get("tools_hash"),
            "num_ctx": window[0] != window[1], "history": not extends(old, new),
            "restart": (record.get("prefix_break") or {}).get("reasons") == ["unknown"],
            "cold": load_s >= LOAD_S, "cut_before": previous.compacted, "lost_s": lost, "wait_s": wait, "name": turn.name, "model": turn.model}


def cause(row: dict) -> str:
    """The cause that sets where the re-read starts: msg0 first, then what follows it."""
    if row["first"]:
        return f"msg0: {row['first']}"
    for name in ("tools", "num_ctx", "history"):
        if row[name]:
            return name
    return "none"


def still_breaks(row: dict, tools_held: bool = False) -> str:
    """
    The cause left with the frozen inputs ("" = the turn now extends the previous request). Assumes that the window
    saved at the end of a turn gives the same history after a restart (a non-restart history break stays); a summary
    rewritten after a mid-turn compaction still breaks: the cut moved, so it is adopted.
    """
    if set(row["classes"]) - FROZEN:
        return "msg0: prompt_text"
    for name in ("tools", "num_ctx"):
        if row[name] and not (name == "tools" and tools_held):
            return name
    if row["history"] and not row["restart"]:
        return "history"
    if "summary" in row["classes"] and row["cut_before"]:
        return "summary after a trim"
    return ""


def pairs(turns: list[Turn]) -> list[dict]:
    previous: dict[tuple, Turn] = {}
    rows = []
    for turn in turns:
        key = (turn.chat, turn.label, turn.model)
        if key in previous:
            rows.append(compare(previous[key], turn))
        previous[key] = turn
    return rows


def table(rows: list[dict], name_of) -> list[str]:
    totals: dict[str, list] = defaultdict(lambda: [0, 0.0, 0])
    for row in rows:
        entry = totals[name_of(row) or "none"]
        if row["cold"]:
            entry[2] += 1
        else:
            entry[0] += 1
            entry[1] += row["lost_s"]
    lines = [f"{'cause':<22}{'warm turns':>11}{'lost s':>9}{'cold turns':>12}"]
    for name, (count, lost, cold) in sorted(totals.items(), key=lambda item: -item[1][1]):
        lines.append(f"{name:<22}{count:>11}{lost:>9.0f}{cold:>12}")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT / "data" / "traces")
    parser.add_argument("--since", default="20261025", help="first day, yyyymmdd")
    args = parser.parse_args()
    turns = read_turns(args.root, args.since)
    rows = pairs(turns)
    broken = [row for row in rows if cause(row) != "none"]
    print(f"{len(turns)} traced turns, {len(rows)} pairs with a previous turn, {len(broken)} broke the prefix")
    print("\n--- before, by the cause that sets where the re-read starts")
    print("\n".join(table(rows, cause)))
    print("\n--- changed sections of msg0 (a turn counts once per section)")
    print(Counter(name for row in rows for name in row["classes"]).most_common())
    print(f"\nrestart between the two turns: {sum(r['restart'] for r in rows)} pairs; "
          f"queue wait over 10 s: {sum(r['wait_s'] > 10 for r in rows)} turns, {sum(r['wait_s'] for r in rows):.0f} s")
    after = [row for row in rows if still_breaks(row)]
    warm = [row for row in broken if not row["cold"]]
    warm_after = [row for row in after if not row["cold"]]
    print("\n--- after, the same pairs replayed with the frozen inputs")
    print("\n".join(table(rows, still_breaks)))
    print(f"\nbroke: {len(broken)} -> {len(after)} turns (warm: {len(warm)} -> {len(warm_after)}); warm seconds lost: "
          f"{sum(r['lost_s'] for r in warm):.0f} -> {sum(r['lost_s'] for r in warm_after):.0f}")
    msg0 = [row for row in rows if row["first"]]
    print(f"msg0 changed: {len(msg0)} -> {sum(still_breaks(row).startswith('msg0') for row in rows)} turns")
    held = [row for row in rows if still_breaks(row, tools_held=True)]
    print(f"not built, what the tool list costs: with it held too, {len(held)} turns would break, "
          f"{sum(r['lost_s'] for r in held if not r['cold']):.0f} warm seconds lost")


if __name__ == "__main__":
    main()
