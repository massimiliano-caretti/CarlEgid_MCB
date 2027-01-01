"""
A chat as JSON Lines: one message per line, for a fine-tuning set or an analysis. The top level of each line is the
turn layout of the training importer (engine/domains/science/mlresearch/dataset_import/formats.MESSAGE_KEYS: role,
content, tool_calls in the OpenAI form, tool_call_id, name); everything else is metadata under "meta":

  {"role": "assistant", "content": "...", "tool_calls": [{"id", "type": "function", "function": {"name", "arguments"}}],
   "meta": {"conversation_id", "message_id", "seq", "speaker": "First.Last" or "", "time": ISO-8601,
            "attachments": [...], "model", "thinking", "tool_ok", "hidden", "version": {"kind", "number", "group"}}}

The importer joins the consecutive lines of one conversation_id into one chat example and leaves the hidden lines
out (dataset_import/message_lines.py). An attachment keeps every field but its local path.
"""

from __future__ import annotations

import json

from engine.storage.conversation_timeline import EarlierVersion, Turn


def _attachments(message: dict) -> list[dict]:
    return [{key: value for key, value in card.items() if key != "path"}
            for card in message.get("attachments") or [] if isinstance(card, dict) and card.get("kind") != "speaker"]


def message_line(turn: Turn, version: EarlierVersion | None = None) -> dict:
    message = turn.message
    role = str(message.get("role") or "")
    line: dict = {"role": role, "content": message.get("content") or ""}
    if message.get("tool_calls"):
        line["tool_calls"] = [{"id": call.get("id") or "", "type": "function",
                               "function": {"name": call.get("name") or "", "arguments": call.get("arguments") or {}}}
                              for call in message["tool_calls"]]
    if role == "tool":
        line["tool_call_id"] = message.get("tool_call_id") or ""
        line["name"] = message.get("tool_name") or ""
    meta: dict = {"conversation_id": message.get("conversation_id"), "message_id": message.get("id"),
                  "seq": message.get("seq"), "speaker": turn.speaker, "time": message.get("created_at"),
                  "attachments": _attachments(message)}
    for key in ("model", "thinking"):
        if message.get(key):
            meta[key] = message[key]
    if message.get("tool_ok") is not None:
        meta["tool_ok"] = message["tool_ok"]
    if version is not None:
        meta["hidden"] = True
        meta["version"] = {"kind": version.kind, "number": version.number, "group": version.group}
    line["meta"] = meta
    return line


def chat_lines(items: list) -> str:
    """Every message of the timeline (conversation_timeline.build), one JSON object a line."""
    dumps = json.JSONEncoder(ensure_ascii=False, separators=(",", ":")).encode
    out: list[str] = []
    for item in items:
        if isinstance(item, EarlierVersion):
            out.extend(dumps(message_line(turn, item)) for turn in item.turns)
        else:
            out.append(dumps(message_line(item)))
    return "\n".join(out) + ("\n" if out else "")
