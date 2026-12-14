"""
The faithful-news step of artifact_publish (engine/assistant/faithful_news.py): in a turn about news, the Markdown
files of the AppliCE say only what the headlines read in this chat say (lines that go beyond them are set back to the
headline, lines no headline supports are removed), before anything is published.

    checked(files, context)   (the files, the note for the tool result: "" when nothing changed)
"""

from __future__ import annotations

from typing import Any

from engine.assistant import faithful_news
from engine.assistant.factual_requests import about_news

TEXT_ENTRIES = (".md", ".markdown", ".txt")


def _request(context: Any) -> str:
    return str(getattr(getattr(context, "delegation", None), "request_text", "") or "")


def checked(files: list[dict], context: Any) -> tuple[list[dict], str]:
    """The files with every Markdown entry checked against the chat's headlines, when the request is about news."""
    if not about_news(_request(context)):
        return files, ""
    headlines = faithful_news.recent(str(getattr(context, "conversation_id", "") or ""))
    if not headlines:
        return files, ""
    changes: list[str] = []
    out = []
    for item in files:
        content = item.get("content")
        if isinstance(content, str) and str(item.get("path") or "").lower().endswith(TEXT_ENTRIES):
            content, found = faithful_news.faithful(content, headlines)
            changes += found
            item = {**item, "content": content}
        out.append(item)
    return out, faithful_news.result_note(changes)


__all__ = ["checked"]
