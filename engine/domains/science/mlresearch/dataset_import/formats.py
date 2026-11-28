"""
Record formats: detection from the first records and conversion of one record into a training example.

  chat examples  {"messages": [{"role", "content"}, ...]} (+ "tools" when the source had them): the layout
                 scripts/training/lora_worker.py trains on, rendered with the base model's own chat template
  text examples  {"text": "..."}: text-only rows for continued pre-training; no question / answer pair is invented

Every rejected record gets one reason (report.py counts them); a conversation is checked for empty turns and for
the role order the chat templates expect (system first, user / assistant alternating, the assistant last).
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field

from engine.domains.science.mlresearch.dataset_import.options import ImportOptionsError, mapping_kind

DETECT_SAMPLE = 50
SHAREGPT_ROLES = {"human": "user", "user": "user", "gpt": "assistant", "assistant": "assistant", "chatgpt": "assistant",
                  "bard": "assistant", "bing": "assistant", "model": "assistant", "system": "system"}
CHAT_ROLES = ("system", "user", "assistant", "tool")
MESSAGE_KEYS = ("role", "content", "tool_calls", "name", "tool_call_id")
# Column pairs read as user / assistant, in the order they are tried
PAIR_COLUMNS = (("prompt", "response"), ("prompt", "completion"), ("question", "answer"), ("query", "response"),
                ("input", "output"), ("user", "assistant"))
ALPACA_ALIASES = {"output": ("output", "response"), "input": ("input", "context")}
CHAT_KIND, TEXT_KIND = "chat", "text"


@dataclass
class Layout:
    """How the records of this import are read: the format and the source column of each target."""
    format: str
    columns: dict[str, str] = field(default_factory=dict)
    evidence: str = ""
    forced: bool = False

    @property
    def kind(self) -> str:
        return TEXT_KIND if self.format == "text" else CHAT_KIND


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def _turns(value) -> list[dict] | None:
    return value if isinstance(value, list) and value and all(isinstance(t, dict) for t in value) else None


def _record_layout(record: dict) -> Layout | None:
    """The format one record looks like, with its columns (None: not recognised)."""
    for key in ("messages", "conversations", "conversation"):
        turns = _turns(record.get(key))
        if turns is None:
            continue
        if all("role" in t for t in turns):
            return Layout("messages", {"messages": key}, f"column {key!r} holds role / content turns")
        if all("from" in t and "value" in t for t in turns):
            return Layout("sharegpt", {"conversations": key}, f"column {key!r} holds from / value turns")
    if "instruction" in record:
        output = next((c for c in ALPACA_ALIASES["output"] if c in record), "")
        if output:
            columns = {"instruction": "instruction", "output": output}
            given = next((c for c in ALPACA_ALIASES["input"] if c in record), "")
            if given:
                columns["input"] = given
            if "system" in record:
                columns["system"] = "system"
            return Layout("alpaca", columns, "columns " + ", ".join(columns.values()))
    for user, assistant in PAIR_COLUMNS:
        if user in record and assistant in record:
            columns = {"user": user, "assistant": assistant}
            if "system" in record:
                columns["system"] = "system"
            return Layout("prompt_response", columns, "columns " + ", ".join(columns.values()))
    if isinstance(record.get("text"), str):
        return Layout("text", {"text": "text"}, "a 'text' column only")
    return None


def detect(sample: list[dict], forced: str = "auto", mapping: dict[str, str] | None = None) -> Layout:
    """The layout of the import: from the mapping, the forced format, or the majority of the first records."""
    implied = mapping_kind(mapping or {}, forced)
    if implied:
        _check_columns(sample, mapping or {})
        return Layout(implied, dict(mapping or {}), "the column mapping given", forced=True)
    votes = Counter()
    found: dict[str, Layout] = {}
    for record in sample[:DETECT_SAMPLE]:
        layout = _record_layout(record)
        if layout is not None:
            key = layout.format + json.dumps(layout.columns, sort_keys=True)
            votes[key] += 1
            found.setdefault(key, layout)
    candidates = [found[key] for key, _ in votes.most_common()]
    if forced != "auto":
        chosen = next((layout for layout in candidates if layout.format == forced), None)
        if chosen is None:
            raise ImportOptionsError(f"format {forced}: its columns are not in the records ({_columns(sample)}); "
                                     "give a mapping")
        chosen.forced = True
        return chosen
    if not candidates:
        raise ImportOptionsError(f"record format not recognised (columns: {_columns(sample)}); give format and "
                                 "mapping, e.g. mapping {user: <column>, assistant: <column>}")
    best = candidates[0]
    share = votes.most_common(1)[0][1] / max(1, min(len(sample), DETECT_SAMPLE))
    best.evidence += f" ({share:.0%} of the first {min(len(sample), DETECT_SAMPLE)} records)"
    return best


def _columns(sample: list[dict]) -> str:
    seen = dict.fromkeys(key for record in sample[:DETECT_SAMPLE] for key in record)
    return ", ".join(seen) or "none"


def _check_columns(sample: list[dict], mapping: dict[str, str]) -> None:
    if not sample:
        return
    present = set().union(*(record.keys() for record in sample[:DETECT_SAMPLE]))
    missing = [column for column in mapping.values() if column not in present]
    if missing:
        raise ImportOptionsError(f"mapping: column(s) {', '.join(missing)} not in the records ({_columns(sample)})")


# --------------------------------------------------------------------------- #
# Conversion
# --------------------------------------------------------------------------- #

def _text(value) -> str | None:
    """A cell as text (None: not text, e.g. a nested object)."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return None


def _content(value) -> str | None:
    """A message content: text, or OpenAI content parts whose text parts are joined (None: no text in it)."""
    if isinstance(value, list):
        parts = [part.get("text", "") for part in value if isinstance(part, dict) and part.get("type") == "text"]
        return "\n".join(parts) if parts else None
    return _text(value)


def convert(record: dict, layout: Layout, system_prompt: str = "",
            keep: tuple[str, ...] = ()) -> tuple[dict | None, str, int]:
    """(example or None, the reason it was rejected, empty turns found); keep: record fields copied as they are."""
    example, reason, empty = _convert(record, layout, system_prompt)
    if keep and example is not None:
        example.update((name, record[name]) for name in keep if name in record)
    return example, reason, empty


def _convert(record: dict, layout: Layout, system_prompt: str) -> tuple[dict | None, str, int]:
    if layout.kind == TEXT_KIND:
        text = _text(record.get(layout.columns["text"]))
        if text is None:
            return None, "text column is not text", 0
        return ({"text": text}, "", 0) if text.strip() else (None, "empty text", 0)
    messages, reason = _messages(record, layout)
    if messages is None:
        return None, reason, 0
    if system_prompt and not (messages and messages[0]["role"] == "system"):
        messages.insert(0, {"role": "system", "content": system_prompt})
    reason, empty = check_messages(messages)
    if reason:
        return None, reason, empty
    example: dict = {"messages": messages}
    if layout.format == "messages" and isinstance(record.get("tools"), list):
        example["tools"] = record["tools"]
    return example, "", 0


def _messages(record: dict, layout: Layout) -> tuple[list[dict] | None, str]:
    columns = layout.columns
    if layout.format == "messages":
        turns = _turns(record.get(columns["messages"]))
        if turns is None:
            return None, "no messages list"
        out = []
        for turn in turns:
            content = _content(turn.get("content"))
            if content is None:
                return None, "a message without text content"
            out.append({key: turn[key] for key in MESSAGE_KEYS if key in turn} | {"content": content})
        return out, ""
    if layout.format == "sharegpt":
        turns = _turns(record.get(columns["conversations"]))
        if turns is None:
            return None, "no conversation list"
        out = []
        for turn in turns:
            role = SHAREGPT_ROLES.get(str(turn.get("from", "")).lower())
            if role is None:
                return None, f"unknown speaker {str(turn.get('from'))[:30]!r}"
            content = _text(turn.get("value"))
            if content is None:
                return None, "a turn without text"
            out.append({"role": role, "content": content})
        return out, ""
    values = {target: _text(record.get(column)) for target, column in columns.items()}
    if any(value is None for value in values.values()):
        return None, "a mapped column is not text"
    if layout.format == "alpaca":
        user = values["instruction"] + (f"\n\n{values['input']}" if values.get("input", "").strip() else "")
        pairs = [("system", values.get("system", "")), ("user", user), ("assistant", values["output"])]
    else:
        pairs = [("system", values.get("system", "")), ("user", values["user"]), ("assistant", values["assistant"])]
    return [{"role": role, "content": text} for role, text in pairs if role != "system" or text.strip()], ""


def check_messages(messages: list[dict]) -> tuple[str, int]:
    """("" or the first problem, empty turns): roles known, no empty turn, system first, user / assistant alternate,
    a tool result after a tool call, the assistant last."""
    empty = sum(1 for m in messages if not str(m.get("content") or "").strip() and not m.get("tool_calls"))
    roles = [m.get("role") for m in messages]
    unknown = next((r for r in roles if r not in CHAT_ROLES), None)
    if unknown is not None:
        return f"unknown role {str(unknown)[:30]!r}", empty
    if empty:
        return "empty turn", empty
    body = roles[1:] if roles and roles[0] == "system" else roles
    if "system" in body:
        return "role order: a system message after the first turn", 0
    if not body or body[0] != "user":
        return "role order: the first turn is not the user's", 0
    if body[-1] != "assistant":
        return "role order: the last turn is not the assistant's", 0
    for previous, current in zip(body, body[1:]):
        if current == "tool" and previous not in ("assistant", "tool"):
            return "role order: a tool result without a tool call", 0
        if current == previous and current != "tool":
            return f"role order: two {current} turns in a row", 0
    return "", 0
