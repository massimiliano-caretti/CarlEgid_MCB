"""
Export of a conversation as readable Markdown. With chat spaces each heading is the speaker's "First.Last:" label
(conversation_timeline.speaker), else "User" / "Assistant" as before; the kept earlier versions only when the caller
passes them (`hidden`, ConversationStore.hidden_messages).
"""

from __future__ import annotations

import json

from engine.core.awareness.time_awareness import compact_timestamp, parse_iso_to_local
from engine.storage.conversation_timeline import ANSWER, EarlierVersion, Turn, build

ROLE_TITLES = {"user": "User", "assistant": "Assistant"}


def _turn_lines(turn: Turn) -> list[str]:
    message = turn.message
    if message["role"] == "tool":
        output = (message.get("content") or "").strip()
        return [f"> **Tool `{message.get('tool_name')}`**", ">", *[f"> {line}" for line in output.splitlines()[:30]], ""]
    moment = parse_iso_to_local(message.get("created_at"))
    stamp = f" — {compact_timestamp(moment)}" if moment else ""
    title = f"{turn.speaker}:" if turn.speaker else ROLE_TITLES.get(message["role"], message["role"])
    lines = [f"### {title}{stamp}"]
    if message.get("content"):
        lines += ["", message["content"].strip()]
    for call in message.get("tool_calls") or []:
        lines += ["", f"*Uses the tool `{call['name']}`*: `{json.dumps(call.get('arguments', {}), ensure_ascii=False)[:300]}`"]
    for attachment in message.get("attachments") or []:
        if attachment.get("kind") == "speaker":
            continue                                      # the speaker card is the heading's label
        label = attachment.get("title") if attachment.get("kind") == "preview" else attachment.get("name")
        lines += ["", f"📎 {label} ({attachment.get('path') or attachment.get('source_url') or ''})"]
    lines.append("")
    return lines


def _version_lines(version: EarlierVersion) -> list[str]:
    what = "answer" if version.kind == ANSWER else "branch"
    lines = ["---", "", f"#### Earlier version {version.number} of the {what} (not shown in the chat)", ""]
    for turn in version.turns:
        lines += _turn_lines(turn)
    return lines + ["---", ""]


def conversation_to_markdown(conversation: dict, messages: list[dict], hidden: list[dict] | tuple = ()) -> str:
    lines = [f"# {conversation['title']}", ""]
    for item in build(conversation, messages, hidden):
        lines += _version_lines(item) if isinstance(item, EarlierVersion) else _turn_lines(item)
    return "\n".join(lines)
