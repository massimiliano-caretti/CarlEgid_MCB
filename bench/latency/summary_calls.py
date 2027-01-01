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
  prepared       PERF-1b: summaries prepared for the next cut and what became of each at the following turn starts:
                 adopted, past_cut (it went past the real cut), base_changed (the stored summary changed meanwhile),
                 replaced (a newer prepared one took its place), discarded (an edit, a reset or /compact forgot it),
                 pending (the run ended first); wasted_model_calls (pending ones aside):
                 the model calls of the prepared summaries never adopted whose reply nothing else reused
  updates        the updates after a turn (fold + prepare) and how many started while another of the same chat ran
  turns          the turn starts with a summary (with_cut), those whose cut passed what their summary covers
                 (uncovered: messages neither in the window nor in the summary) and the summary changes at a turn
                 whose cut did not move (a second break of the prompt prefix); digests: each turn's summary hashed,
                 per chat in the order the chats were first seen (to compare two runs turn by turn)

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


class Ledger:
    """The prepared summaries, their fates, the updates after a turn and the summary of each turn start."""

    def __init__(self):
        self.prepared: list[dict] = []           # {chat, base, to, calls, fate}
        self.live: dict[str, dict] = {}          # chat -> its prepared summary waiting for a turn start
        self.reused_keys: set[str] = set()
        self.updates = self.overlapping = 0
        self.active: Counter = Counter()
        self.chats: dict[str, int] = {}
        self.turns: list[dict] = []              # {chat, digest, cut, covered}

    def counts(self) -> dict:
        fates = Counter(entry["fate"] or "pending" for entry in self.prepared)
        wasted = sum(1 for entry in self.prepared if entry["fate"] not in ("adopted", None)    # pending: not yet
                     for key in entry["calls"] if key not in self.reused_keys)
        per_chat: dict[int, list[dict]] = {}
        for turn in self.turns:
            per_chat.setdefault(turn["chat"], []).append(turn)
        changes = sum(1 for turns in per_chat.values() for before, after in zip(turns, turns[1:])
                      if after["cut"] == before["cut"] and after["digest"] != before["digest"])
        return {"prepared": {"count": len(self.prepared), **{fate: fates.get(fate, 0) for fate in FATES},
                             "model_calls": sum(len(entry["calls"]) for entry in self.prepared),
                             "wasted_model_calls": wasted},
                "updates": {"count": self.updates, "overlapping": self.overlapping},
                "turns": {"with_cut": sum(1 for turn in self.turns if turn["cut"]),
                          "uncovered": sum(1 for turn in self.turns if turn["covered"] < turn["cut"]),
                          "changes_without_cut_move": changes,
                          "digests": {str(chat): [turn["digest"] for turn in turns] for chat, turns in per_chat.items()}}}


FATES = ("adopted", "past_cut", "base_changed", "replaced", "discarded", "pending")


def instrument_prepared(ledger: Ledger) -> None:
    """Follows prepare_next, the adoption at each turn start (current_summary) and the updates after a turn."""
    from engine.agents.chat import post_turn
    from engine.memory import short_term_memory as stm

    calls = contextvars.ContextVar("prepared_calls", default=None)
    reply_once, prepare_next, current = (stm.ShortTermMemory._reply_once, stm.ShortTermMemory.prepare_next,
                                         stm.ShortTermMemory.current_summary)

    async def counted_reply(self, model, prompt, options):
        key = hashlib.sha256(json.dumps([model, options, prompt], sort_keys=True, default=str).encode()).hexdigest()
        before = self.reused
        reply = await reply_once(self, model, prompt, options)
        if self.reused != before:
            ledger.reused_keys.add(key)
        elif calls.get() is not None:
            calls.get().append(key)
        return reply

    async def prepared(self, chat, *args, **kwargs):
        made: list[str] = []
        token = calls.set(made)
        try:
            done = await prepare_next(self, chat, *args, **kwargs)
        finally:
            calls.reset(token)
        entry = self._prepared.get(chat)
        if done and entry is not None:
            if chat in ledger.live:
                ledger.live[chat]["fate"] = "replaced"
            ledger.live[chat] = {"chat": chat, "base": entry[2], "to": entry[1], "calls": made, "fate": None}
            ledger.prepared.append(ledger.live[chat])
        return done

    def adopted(self, chat, dropped):
        entry = ledger.live.get(chat)
        if dropped and entry is not None:
            covered, cut = self.get_summary(chat)[1], dropped[-1]["seq"]
            if self._prepared.get(chat) is None:            # an edit, a reset or /compact forgot it
                entry["fate"] = "discarded"
                del ledger.live[chat]
            elif covered < cut:                  # the cut moved: current_summary adopts it or drops it now
                entry["fate"] = ("base_changed" if entry["base"] != covered else
                                 "past_cut" if entry["to"] > cut else "adopted")
                del ledger.live[chat]
        summary = current(self, chat, dropped)
        ledger.chats.setdefault(chat, len(ledger.chats))
        ledger.turns.append({"chat": ledger.chats[chat], "digest": hashlib.sha256(summary.encode()).hexdigest()[:12],
                             "cut": dropped[-1]["seq"] if dropped else 0,
                             "covered": self.get_summary(chat)[1] if dropped else 0})
        return summary

    name = "_fold_and_prepare" if hasattr(post_turn.PostTurnMixin, "_fold_and_prepare") else "_update_summary"
    update = getattr(post_turn.PostTurnMixin, name)

    async def watched(self, chat, *args, **kwargs):
        ledger.updates += 1
        ledger.overlapping += bool(ledger.active[chat])
        ledger.active[chat] += 1
        try:
            return await update(self, chat, *args, **kwargs)
        finally:
            ledger.active[chat] -= 1

    stm.ShortTermMemory._reply_once = counted_reply
    stm.ShortTermMemory.prepare_next = prepared
    stm.ShortTermMemory.current_summary = adopted
    setattr(post_turn.PostTurnMixin, name, watched)


def main(argv: list[str] | None = None) -> int:
    from bench.latency import engine_overhead as harness

    argv = list(sys.argv[1:] if argv is None else argv)
    out = ""
    if "--json" in argv:
        at = argv.index("--json")
        out = argv[at + 1]
        del argv[at:at + 2]
    records: list[dict] = []
    ledger = Ledger()
    instrument_prepared(ledger)
    instrument(records)
    report = harness.report

    def with_counts(results: dict) -> str:
        counts = tally(records, sum(n for origin, n in (results.get("side_origins") or {}).items()
                                    if "short_term_memory" in origin))
        counts.update(ledger.counts())
        if out:
            Path(out).write_text(json.dumps(counts, indent=1) + "\n", encoding="utf-8")
        shown = {**counts, "turns": {key: value for key, value in counts["turns"].items() if key != "digests"}}
        return report(results) + "\nsummary requests: " + json.dumps(shown)

    harness.report = with_counts
    return harness.main(argv)


if __name__ == "__main__":
    sys.exit(main())
