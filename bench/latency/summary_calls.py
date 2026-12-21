"""
The long-chat summary requests of the offline harness (TODO_LIST PERF-1): bench/latency/engine_overhead.py run as it
is, every summary request of engine/memory/short_term_memory.py counted (counts and hashes only, never a text).

  attempts       summary requests made by the summary paths (each chunk folded, reused or not)
  model_calls    the requests the scripted model really received (the harness's side calls)
  accepted       replies with something left after the check (an empty one keeps the previous summary)
  repeats        requests byte-identical to an earlier one (same model, options, previous summary and folded text):
                 same_chat when the folded messages are the same stored messages, other_chat when another chat holds
                 the same texts (the harness's repeats build identical chats)
  by_caller      prepare_next (the summary prepared for the next cut) and summary_for (the update after a turn)

The harness's arguments pass through, e.g. --repeats 1 or --setting SECTION.KEY=VALUE.

    python bench/latency/summary_calls.py [--json out.json] [engine_overhead arguments...]
"""

from __future__ import annotations

import contextvars
import functools
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CALLERS = ("prepare_next", "summary_for", "compact", "summarize_messages")


def request_key(model: str, options: dict | None, previous: str, texts: list[str]) -> str:
    """The hash of a summary request's inputs (the prompt is a function of them and of the summary's constants)."""
    return hashlib.sha256(json.dumps([model, options or None, previous or "", texts], sort_keys=True, default=str)
                          .encode()).hexdigest()


def tally(records: list[dict], model_calls: int) -> dict:
    """The counts of the recorded requests ({key, seqs, caller, accepted} each)."""
    seen: set[str] = set()
    spans: set[tuple] = set()
    same_chat = other_chat = 0
    for record in records:
        span = (record["key"], tuple(record["seqs"]))
        if span in spans:
            same_chat += 1
        elif record["key"] in seen:
            other_chat += 1
        seen.add(record["key"])
        spans.add(span)
    return {"attempts": len(records), "model_calls": model_calls,
            "accepted": sum(1 for record in records if record["accepted"]),
            "repeats": {"same_chat": same_chat, "other_chat": other_chat}, "distinct": len(seen),
            "by_caller": dict(Counter(record["caller"] for record in records))}


def instrument(records: list[dict]) -> None:
    """Records every ShortTermMemory._summary_reply call and the path that asked for it."""
    from engine.llm.context.context_builder import stored_message_as_text
    from engine.memory import short_term_memory as stm

    caller = contextvars.ContextVar("summary_caller", default="?")
    original = stm.ShortTermMemory._summary_reply

    async def counted(self, previous, messages, model=None, options=None, *args, **kwargs):
        key = request_key(model or self._model, options, previous,
                          [stored_message_as_text(message) for message in messages])
        reply = await original(self, previous, messages, model, options, *args, **kwargs)
        records.append({"key": key, "seqs": [message.get("seq") for message in messages], "caller": caller.get(),
                        "accepted": bool(reply)})
        return reply

    def tagged(name: str):
        method = getattr(stm.ShortTermMemory, name)

        @functools.wraps(method)
        async def wrapper(self, *args, **kwargs):
            token = caller.set(name)
            try:
                return await method(self, *args, **kwargs)
            finally:
                caller.reset(token)
        return wrapper

    stm.ShortTermMemory._summary_reply = counted
    for name in CALLERS:
        setattr(stm.ShortTermMemory, name, tagged(name))


def main(argv: list[str] | None = None) -> int:
    from bench.latency import engine_overhead as harness

    argv = list(sys.argv[1:] if argv is None else argv)
    out = ""
    if "--json" in argv:
        at = argv.index("--json")
        out = argv[at + 1]
        del argv[at:at + 2]
    records: list[dict] = []
    instrument(records)
    report = harness.report

    def with_counts(results: dict) -> str:
        counts = tally(records, sum(n for origin, n in (results.get("side_origins") or {}).items()
                                    if "short_term_memory" in origin))
        if out:
            Path(out).write_text(json.dumps(counts, indent=1) + "\n", encoding="utf-8")
        return report(results) + "\nsummary requests: " + json.dumps(counts)

    harness.report = with_counts
    return harness.main(argv)


if __name__ == "__main__":
    sys.exit(main())
