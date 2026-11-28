"""
The measure that decides agent.present_world_check (TODO.md item 40): the model judge of
engine/agents/review/present_world.py run on the hand-labelled set (scripts/eval/present_world_set.py ->
data/eval/present_world/candidates.jsonl, local only), against the word rule it must beat (a candidate sentence of
a turn with no tool result: 56 flagged, 47 false alarms = 84 %, all 9 claims caught on 2026-10-25). One model call
per sentence, with that sentence's own evidence (the person's message, the turn's tool results). Prints both
measures and writes data/eval/present_world/judge_<model>.json (the labels per id; the owner's words stay local).
Needs a running Ollama and a free GPU: the owner's run.

    python scripts/eval/present_world_judge.py --model qwen3.5:4b [--url http://127.0.0.1:11434] [--limit 0]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.agents.review import present_world  # noqa: E402

SET = ROOT / "data" / "eval" / "present_world" / "candidates.jsonl"
NO_TEXT = "(a tool ran in this turn; its result was not kept in the set: rebuild it with present_world_set.py)"


def labelled(path: Path) -> list[dict]:
    items = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [item for item in items if item.get("label") in present_world.LABELS]


def evidence_of(item: dict) -> present_world.Evidence:
    tools = str(item.get("tool_results") or "") or (NO_TEXT if item.get("tool_result_in_turn") else "")
    return present_world.Evidence(user=str(item.get("user") or ""), tool_results=tools)


def word_rule(item: dict) -> str:
    """The baseline: every candidate carries a cue word by construction, so the rule flags those with no tool result."""
    return "habitual" if item.get("tool_result_in_turn") else "claim"


async def run(items: list[dict], ask: present_world.Ask) -> dict:
    found = []
    for item in items:
        labels = await present_world.judge([item["sentence"]], evidence_of(item), ask)
        found.append(labels[0] if labels else None)
    gold = [item["label"] for item in items]
    return {"judge": present_world.measure(gold, found),
            "word_rule": present_world.measure(gold, [word_rule(item) for item in items]),
            "labels": {item["id"]: label for item, label in zip(items, found)}}


def http_ask(url: str, model: str) -> present_world.Ask:
    class Client:
        async def chat(self, name, messages, think=None, options=None, format=None):
            body = json.dumps({"model": name, "messages": messages, "stream": False, "think": think,
                               "options": options or {}, "format": format}).encode()
            request = urllib.request.Request(f"{url.rstrip('/')}/api/chat", body, {"Content-Type": "application/json"})

            def send() -> dict:
                with urllib.request.urlopen(request, timeout=300) as response:   # noqa: S310 (a local Ollama)
                    return json.loads(response.read()).get("message") or {}
            return await asyncio.to_thread(send)
    return present_world.ollama_ask(Client(), model)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    parser.add_argument("--set", type=Path, default=SET)
    parser.add_argument("--limit", type=int, default=0, help="the first N labelled items only (0 = all)")
    args = parser.parse_args(argv)
    items = labelled(args.set)
    items = items[:args.limit] if args.limit > 0 else items
    if not items:
        print(f"no labelled item in {args.set}", file=sys.stderr)
        return 1
    result = asyncio.run(run(items, http_ask(args.url, args.model)))
    out = args.set.parent / f"judge_{args.model.replace(':', '_').replace('/', '_')}.json"
    out.write_text(json.dumps({"model": args.model, **result}, ensure_ascii=False, indent=1), encoding="utf-8")
    for name in ("judge", "word_rule"):
        print(name, json.dumps(result[name]))
    better = (result["judge"]["missed"] == 0
              and result["judge"]["false_alarm_rate"] < result["word_rule"]["false_alarm_rate"])
    print("beats the word rule with no claim missed:" if better else "does NOT beat the word rule:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
