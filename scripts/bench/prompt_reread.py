"""
How much of every prompt the backend reads again, and why, from the turn traces; and the same requests replayed with
the stable-prefix changes of INF-2 / INF-3 (docs/research/2026-11-25-inference-speed-study.md).

    python scripts/bench/prompt_reread.py [--root data/traces] [--since 20261101] [--model 9b]

Run it on a COPY of data/traces (read-only). Every traced call is rebuilt (messages from the diffs, tools carried
until they change) and rendered in the order a chat template sends it: the system message, the tool definitions, then
the messages. A call is compared with the previous request of the same chat, agent label and model:
  - inside a turn file, the call before it;
  - the first call of a turn, the last call of the previous traced turn when no turn of the chat is missing between
    them (its history holds exactly one more user request), else the pair is not counted.
Re-read = the characters after the common prefix (a num_ctx change re-reads it all: a reload). The share is summed
over every counted call: re-read characters / prompt characters.

The first changed piece names the cause: system, tools, num_ctx, a note dropped or moved ("note"), another message
of the history ("history"). After ("--- after"): the same requests with
  - one context per loaded model (performance.one_context_per_model): no num_ctx change while it stays loaded;
  - the note of now moved after the history (a variant measured and NOT built: it re-reads the note at every step,
    more than the one re-read per turn it saves);
  - the first request after a restart with the chat's tool list saved across it (agent.tool_list_survives_restart).
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTE_HEAD = "[Context provided by the system"
CHARS_PER_TOKEN = 3.5


@dataclass
class Call:
    chat: str
    label: str
    file: str
    index: int                      # position in its file
    model: str
    num_ctx: int
    messages: list[dict]
    tools: list[dict]
    record: dict


def read_calls(root: Path, since: str, model_part: str) -> list[list[Call]]:
    """The calls of every trace file (one list per file, in file order), only the model names holding model_part."""
    files = []
    for path in sorted(root.glob("*/*.jsonl")):
        if path.name[:8] < since:
            continue
        label = "_".join(path.stem.split("_")[2:])
        messages: list[dict] = []
        tools: list[dict] = []
        calls = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if record.get("type") != "call":
                continue
            messages = messages[:record.get("shared_prefix") or 0] + (record.get("messages") or [])
            if "tools" in record:
                tools = record.get("tools") or []
            if model_part not in str(record.get("model")):
                continue
            calls.append(Call(path.parent.name, label, path.name, len(calls), record["model"],
                              int((record.get("options") or {}).get("num_ctx") or 0), list(messages), list(tools),
                              record))
        if calls:
            files.append(calls)
    return files


# --------------------------------------------------------------------------- #
# Rendering and comparison
# --------------------------------------------------------------------------- #

def is_note(message: dict) -> bool:
    return message.get("role") == "system" and str(message.get("content") or "").startswith(NOTE_HEAD)


def pieces(messages: list[dict], tools: list[dict]) -> list[tuple[str, str]]:
    """(kind, text) in template order: system, tools, then every message."""
    out = []
    if messages and messages[0].get("role") == "system":
        out.append(("system", str(messages[0].get("content") or "")))
        messages = messages[1:]
    out.append(("tools", json.dumps(tools, ensure_ascii=False, sort_keys=False)))
    for message in messages:
        kind = "note" if is_note(message) else "history"
        text = f"{message.get('role')}\n{message.get('content') or ''}"
        if message.get("tool_calls"):
            text += json.dumps(message["tool_calls"], ensure_ascii=False)
        out.append((kind, text))
    return out


def compare(old: list[tuple[str, str]], new: list[tuple[str, str]]) -> tuple[int, int, str]:
    """(prompt characters, characters re-read, cause of the first change: "" when the new request extends the old)."""
    total = sum(len(text) for _, text in new)
    kept = 0
    for (old_kind, old_text), (new_kind, new_text) in zip(old, new):
        if old_text == new_text:
            kept += len(new_text)
            continue
        shared = next((i for i, (a, b) in enumerate(zip(old_text, new_text)) if a != b), min(len(old_text), len(new_text)))
        cause = "note" if "note" in (old_kind, new_kind) else old_kind
        return total, total - kept - shared, cause
    if len(new) < len(old):
        return total, 0, "shorter"            # the new request is a prefix of the old one (a side call)
    return total, total - kept, ""


def user_requests(messages: list[dict]) -> int:
    return sum(1 for m in messages if m.get("role") == "user" and str(m.get("content") or "").startswith("[")
               and "] " in str(m.get("content") or "")[:30])


# --------------------------------------------------------------------------- #
# The changes, replayed on a request
# --------------------------------------------------------------------------- #

def note_after_history(messages: list[dict]) -> list[dict]:
    """The note of now moved after the last message (the variant measured and not built, see the docstring)."""
    notes = [m for m in messages if is_note(m)]
    if not notes:
        return messages
    return [m for m in messages if not is_note(m)] + notes[-1:]


@dataclass
class Totals:
    total: int = 0
    reread: int = 0
    pairs: int = 0
    causes: Counter = None
    chars: Counter = None

    def __post_init__(self):
        self.causes, self.chars = Counter(), Counter()

    def add(self, total: int, reread: int, cause: str) -> None:
        self.total += total
        self.reread += reread
        self.pairs += 1
        if cause:
            self.causes[cause] += 1
            self.chars[cause] += reread

    def report(self, title: str) -> list[str]:
        share = self.reread / self.total if self.total else 0
        lines = [f"--- {title}: {self.pairs} calls, {self.total / CHARS_PER_TOKEN / 1e6:.2f} M prompt tokens, "
                 f"re-read {self.reread / CHARS_PER_TOKEN / 1e6:.2f} M = {100 * share:.1f}%",
                 f"  {'cause':<10}{'calls':>7}{'re-read M tok':>15}"]
        for cause, count in self.causes.most_common():
            lines.append(f"  {cause:<10}{count:>7}{self.chars[cause] / CHARS_PER_TOKEN / 1e6:>15.3f}")
        return lines


def measure(files: list[list[Call]], note_last: bool, one_context: bool) -> Totals:
    totals = Totals()
    last: dict[tuple, Call] = {}
    loaded: dict[str, int] = {}                    # model -> the context it holds (one_context: the largest asked)
    for calls in sorted(files, key=lambda c: c[0].record.get("time") or 0):
        previous = None
        for call in calls:
            key = (call.chat, call.label, call.model)
            if previous is None:
                before = last.get(key)
                if before is not None and user_requests(call.messages) != user_requests(before.messages) + 1:
                    before = None                  # an untraced turn of the chat in between: not comparable
            else:
                before = previous
            asked = call.num_ctx
            held = max(loaded.get(call.model, 0), asked) if one_context else asked
            reload = call.model in loaded and loaded[call.model] != held
            loaded[call.model] = held
            if before is not None:
                shape = note_after_history if note_last else (lambda m: m)
                old = pieces(shape(before.messages), before.tools)
                new = pieces(shape(call.messages), call.tools)
                total, reread, cause = compare(old, new)
                if reload:
                    reread, cause = total, "num_ctx"
                totals.add(total, reread, cause)
            previous = call
            last[key] = call
    return totals


def restored_tools(old: list[dict], new: list[dict]) -> list[dict]:
    """The tool list of the first turn after a restart with agent.tool_list_survives_restart: the chat's saved list,
    with the tools it lacks appended (the selector's sticky rule; an essential new tool still changes the list)."""
    names = {tool.get("function", {}).get("name") for tool in old}
    return old + [tool for tool in new if tool.get("function", {}).get("name") not in names]


def restart_pairs(files: list[list[Call]]) -> tuple[int, int, int, int]:
    """(pairs, prompt characters, re-read before, re-read after) of the first requests after a restart that have the
    chat's previous turn traced just before them; after = with the tool list saved across the restart."""
    last: dict[tuple, Call] = {}
    pairs = total = before = after = 0
    for calls in sorted(files, key=lambda c: c[0].record.get("time") or 0):
        first = calls[0]
        key = (first.chat, first.label, first.model)
        previous = last.get(key)
        restart = (first.record.get("prefix_break") or {}).get("reasons") in (["unknown"], ["restart"])
        if restart and previous is not None and user_requests(first.messages) == user_requests(previous.messages) + 1:
            old = pieces(previous.messages, previous.tools)
            size, reread, _ = compare(old, pieces(first.messages, first.tools))
            _, kept, _ = compare(old, pieces(first.messages, restored_tools(previous.tools, first.tools)))
            pairs, total, before, after = pairs + 1, total + size, before + reread, after + kept
        for call in calls:
            last[(call.chat, call.label, call.model)] = call
    return pairs, total, before, after


def context_changes(files: list[list[Call]], hold: bool) -> int:
    """num_ctx changes between consecutive traced calls of a model (each one an Ollama reload). hold: the size a call
    is sent with never drops below the one the model holds; a load over 1 s at the same size (an eviction by another
    model) lets the next load start again from what that call asked."""
    held: dict[str, int] = {}
    changes = 0
    for call in sorted((c for calls in files for c in calls), key=lambda c: c.record.get("time") or 0):
        evicted = ((call.record.get("durations_ns") or {}).get("load_duration") or 0) > 1e9
        before = held.get(call.model)
        size = max(call.num_ctx, before or 0) if hold and not (evicted and before == call.num_ctx) else call.num_ctx
        if before is not None and size != before:
            changes += 1
        held[call.model] = size
    return changes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=ROOT / "data" / "traces")
    parser.add_argument("--since", default="20261101", help="first day, yyyymmdd")
    parser.add_argument("--model", default="", help="only the models whose name holds this text")
    args = parser.parse_args()
    files = read_calls(args.root, args.since, args.model)
    print(f"{sum(len(c) for c in files)} calls in {len(files)} trace files")
    for title, note_last, one_context in (("before", False, False), ("after: one context per model", False, True),
                                          ("variant, not built: note of now at the end", True, False)):
        print("\n".join(measure(files, note_last, one_context).report(title)))
    pairs, total, before, after = restart_pairs(files)
    if pairs:
        print(f"\n--- the first request after a restart ({pairs} with the previous turn traced): re-read "
              f"{100 * before / total:.1f}% -> {100 * after / total:.1f}% with the tool list saved across it "
              f"({before / CHARS_PER_TOKEN / 1e6:.3f} -> {after / CHARS_PER_TOKEN / 1e6:.3f} M tokens)")
    print(f"\nnum_ctx changes between consecutive traced calls of a model (Ollama reloads): "
          f"{context_changes(files, False)} -> {context_changes(files, True)} with one context per loaded model")
    reloads = defaultdict(int)
    for calls in files:
        for call in calls:
            if ((call.record.get("durations_ns") or {}).get("load_duration") or 0) > 1e9:
                reloads[call.model] += 1
    print(f"\nloads over 1 s in the traced calls: {dict(reloads)}")


if __name__ == "__main__":
    main()
