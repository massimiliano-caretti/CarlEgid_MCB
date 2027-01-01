"""
Files of one chat message per line (CarlEgid's JSONL chat export, engine/formats/chat_export/jsonl.py, and any
log of {"role", "content"} lines) read as chat records: the consecutive lines of one conversation (meta
.conversation_id, else a top-level conversation_id, else the whole run of lines) are joined into one
{"messages": [...]} record, so the "messages" format reads them as one training example each. A hidden line (an
earlier version of an answer, meta.hidden) is left out: the example is the chat as it was shown. Every other record
passes through unchanged, so a file that never had message lines reads exactly as before.
"""

from __future__ import annotations

from collections.abc import Iterator

from engine.domains.science.mlresearch.dataset_import.formats import CHAT_ROLES, MESSAGE_KEYS

RECORD_KEYS = ("messages", "conversations", "conversation", "instruction", "text")


def is_message_line(record: dict) -> bool:
    return (record.get("role") in CHAT_ROLES and "content" in record
            and not any(key in record for key in RECORD_KEYS))


def _conversation(record: dict):
    meta = record.get("meta")
    if isinstance(meta, dict) and meta.get("conversation_id") is not None:
        return meta["conversation_id"]
    return record.get("conversation_id")


def grouped(records: Iterator[dict]) -> Iterator[dict]:
    turns: list[dict] = []
    current = None
    for record in records:
        if not isinstance(record, dict) or not is_message_line(record):
            if turns:
                yield {"messages": turns}
                turns = []
            yield record
            continue
        meta = record.get("meta")
        if isinstance(meta, dict) and meta.get("hidden"):
            continue
        key = _conversation(record)
        if turns and key != current:
            yield {"messages": turns}
            turns = []
        current = key
        turns.append({name: record[name] for name in MESSAGE_KEYS if name in record})
    if turns:
        yield {"messages": turns}
