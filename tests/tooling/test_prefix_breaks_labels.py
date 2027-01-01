"""
scripts/bench/prefix_breaks.py --by-label (P3-20): turns are grouped per agent label, and a main chat turn that
follows a delegated run of the same chat is attributed to that run's label (the re-read it caused on the one slot).
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from tests.support.script_folders import add_script_folders  # noqa: E402

add_script_folders("bench")
prefix_breaks = importlib.import_module("prefix_breaks")

SYSTEM = {"role": "system", "content": "You are CarlEgid."}


def write_turn(folder: Path, name: str, messages: list[dict], prompt: int, prefill_s: float, load_s: float = 0.0,
               reasons: list[str] | None = None) -> None:
    record = {"type": "call", "kind": "step", "model": "qwen3.5:4b", "shared_prefix": 0, "messages": messages,
              "prompt_eval_count": prompt, "options": {"num_ctx": 8192}, "tools_hash": "t",
              "durations_ns": {"prompt_eval_duration": int(prefill_s * 1e9), "load_duration": int(load_s * 1e9)},
              "prefix_break": {"reasons": reasons or ["none"]}}
    (folder / f"{name}.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")


def test_main_turn_after_a_fork_is_attributed_to_the_fork(tmp_path, capsys):
    chat = tmp_path / "chat1"
    chat.mkdir()
    first = [SYSTEM, {"role": "user", "content": "hello"}]
    write_turn(chat, "20261201-100000_aaaaaa", first, 1000, 1.0, load_s=3.0, reasons=["new_chat"])
    write_turn(chat, "20261201-100010_bbbbbb_fork", [*first, {"role": "user", "content": "fork task"}], 1100, 1.2,
               reasons=["new_chat"])
    second = [*first, {"role": "assistant", "content": "hi"}, {"role": "user", "content": "follow-up"}]
    write_turn(chat, "20261201-100030_cccccc", second, 1020, 1.0)
    third = [*second, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "again"}]
    write_turn(chat, "20261201-100050_dddddd", third, 1040, 0.1)

    turns = prefix_breaks.read_turns(tmp_path, "20261025")
    rows = prefix_breaks.pairs(turns)
    assert [row["label"] for row in rows] == ["main", "main"]
    assert rows[0]["after"] == ["fork"] and rows[1]["after"] == []
    assert rows[0]["lost_s"] > rows[1]["lost_s"]         # the fork took the slot: the follow-up re-read its prompt

    report = "\n".join(prefix_breaks.label_report(turns, rows))
    fork_line = next(line for line in report.splitlines() if line.startswith("fork "))
    assert fork_line.split()[1:3] == ["1", "0"]           # one fork turn, warm
    after_fork = next(line for line in report.splitlines()[report.splitlines().index(
        "--- main chat turns after a delegated run of the same chat, by the run's label"):] if line.startswith("fork"))
    assert after_fork.split()[1] == "1"
