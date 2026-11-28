"""
The labelled set for the model-based present-world claims check (TODO item 40): candidate sentences of CarlEgid's
saved answers that MAY state something of the outside world NOW (weather, news, prices, the time, a place), each with
whether its turn had a tool result. The words here only pick CANDIDATES for labelling (the owner rejected a word
filter as the check itself): every candidate is then labelled by a person in the "label" field --

    claim     a fact of now about the outside world that nothing of the turn supports (what the check must flag)
    supported such a fact taken from this turn's tool result or context
    habitual  a habit, a general fact, an opinion, a plan, a past event (what the check must NOT flag)

and the check is measured on the labels (false alarms, misses) before it is switched on
(scripts/eval/present_world_judge.py). Each candidate also keeps the last TOOL_CHARS of its turn's tool results
("tool_results", 2026-10-29: the judge needs what the tools said, not only that they ran). Read-only on the chats;
writes data/eval/present_world/candidates.jsonl (data/ is never committed: the owner's words stay on this computer).

    python scripts/eval/present_world_set.py [--limit 400]
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))                           # engine.core.persons
OUT = ROOT / "data" / "eval" / "present_world" / "candidates.jsonl"
CUES = re.compile(
    r"\b(?:oggi|stasera|adesso|ora|in questo momento|attualmente|domani|stamattina|today|tonight|now|currently|right "
    r"now|tomorrow|this morning|meteo|tempo che fa|piove|pioggia|sole|nuvol\w*|temperatur\w*|gradi|°c|weather|rain\w*|"
    r"sunny|cloudy|forecast|previsioni|notizi\w*|news|prezz\w*|cost\w*|price\w*|aperto|chiuso|open now|closed|"
    r"traffico|traffic|borsa|stock|euro|dollar\w*|£|€|\$)\b", re.IGNORECASE)
SENTENCE = re.compile(r"(?<=[.!?\n])\s+")
TOOL_CHARS = 3000


def candidates(limit: int) -> list[dict]:
    from engine.core import persons                     # her conversations, wherever her folder is
    database = persons.layout(persons.person_dir(ROOT / "data", persons.MAIN), persons.MAIN).conversations_file
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    rows = connection.execute("SELECT conversation_id, seq, role, content FROM messages WHERE hidden IS NOT 1 "
                              "ORDER BY conversation_id, seq").fetchall()
    found, tool_seen, last_user, tool_text = [], {}, {}, {}
    for conversation, seq, role, content in rows:
        if role == "user":
            tool_seen[conversation], last_user[conversation] = False, str(content or "")[:300]
            tool_text[conversation] = ""
        elif role == "tool":
            tool_seen[conversation] = True
            tool_text[conversation] = (tool_text.get(conversation, "") + "\n" + str(content or ""))[-TOOL_CHARS:]
        elif role == "assistant" and content:
            for sentence in SENTENCE.split(str(content)):
                sentence = sentence.strip()
                if 12 <= len(sentence) <= 400 and CUES.search(sentence):
                    found.append({"id": f"{conversation[:8]}-{seq}-{len(found)}", "sentence": sentence,
                                  "tool_result_in_turn": bool(tool_seen.get(conversation)),
                                  "tool_results": tool_text.get(conversation, "").strip(),
                                  "user": last_user.get(conversation, ""), "label": ""})
    return found[-limit:]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--limit", type=int, default=400)
    args = parser.parse_args(argv)
    found = candidates(args.limit)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    kept = {}
    if OUT.exists():                                   # labels already given are kept
        for line in OUT.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            kept[item["id"]] = item.get("label") or ""
    with OUT.open("w", encoding="utf-8") as handle:
        for item in found:
            item["label"] = kept.get(item["id"], "")
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"{len(found)} candidates -> {OUT}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
