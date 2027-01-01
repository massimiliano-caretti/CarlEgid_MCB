"""
A chat as ONE self-contained HTML page that opens offline in any browser: styles inline, the files of its messages
embedded as data: URIs within the caps of embed.py (listed beyond them), code highlighted by the artifacts' Markdown
renderer (Pygments token classes, no script, no web font), the speaker's "First.Last:" label before every message
(conversation_timeline.speaker; "User" / "Assistant" in the export's language without chat spaces), a divider at
each new day, the reasoning and the tool results folded, the earlier versions folded when the export asks for them.
A Content-Security-Policy keeps the page from loading anything: an image the text shows from the web becomes a link.

  chat_page(conversation, items, embedder, words, printable=False, now=None) -> str
      items: conversation_timeline.build(...); printable (the PDF) opens the earlier versions so they are printed
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from html import escape, unescape

from engine.assistant.artifacts.kinds.markdown import render_markdown
from engine.assistant.artifacts.kinds.theme import BASE_CSS, TOKENS
from engine.core.awareness.calendar_names import spoken_date
from engine.core.awareness.time_awareness import compact_timestamp, parse_iso_to_local
from engine.formats.chat_export import words as w
from engine.formats.chat_export.embed import Embedder
from engine.formats.chat_export.html_style import CHAT_CSS, CSP
from engine.storage.conversation_timeline import ANSWER, EarlierVersion, Turn

TOOL_OUTPUT_CHARS = 20_000               # a tool result longer than this is cut in the page (the JSON keeps it whole)
ARGUMENT_CHARS = 2_000
_IMG = re.compile(r'<img src="([^"]*)" alt="([^"]*)"[^>]*>')
_FILE_ADDRESS = re.compile(r"^/api/files/([0-9a-f]{32})$")


class _Page:
    def __init__(self, embedder: Embedder, words: w.Words, printable: bool) -> None:
        self.embedder, self.words, self.printable = embedder, words, printable
        self.language = words.language
        self.day = None

    # ------------------------------------------------------------------ pieces

    def _image(self, match: re.Match) -> str:
        """An image of the message's text: a stored file embedded, a web image a link, anything else its text."""
        src, alt = unescape(match.group(1)), match.group(2)
        found = _FILE_ADDRESS.match(src)
        uri = self.embedder.src(found.group(1)) if found else None
        if uri:
            return f'<img src="{uri}" alt="{alt}">'
        if src.startswith(("http://", "https://")):
            return f'<a href="{match.group(1)}" rel="noopener noreferrer">{alt or match.group(1)}</a>'
        return alt

    def _markdown(self, text: str) -> str:
        html, _ = render_markdown(text)
        return _IMG.sub(self._image, html) if "<img " in html else html

    def _cut(self, text: str, limit: int) -> str:
        if len(text) <= limit:
            return escape(text)
        return f'{escape(text[:limit])}\n<span class="cut">{escape(self.words(w.CUT, count=len(text) - limit))}</span>'

    def _time(self, value: str | None) -> tuple[str, datetime | None]:
        moment = parse_iso_to_local(value)
        if moment is None:
            return "", None
        stamp = escape(compact_timestamp(moment, self.language or "en"))
        return f'<time datetime="{escape(str(value))}" title="{stamp}">{moment:%H:%M}</time>', moment

    def _day(self, moment: datetime | None) -> str:
        if moment is None or moment.date() == self.day:
            return ""
        self.day = moment.date()
        return f'<div class="day">{escape(spoken_date(self.day, self.language or "en", year=True))}</div>'

    def _tool(self, message: dict) -> str:
        name = str(message.get("tool_name") or "")
        failed = message.get("tool_ok") is False
        title = self.words(w.TOOL_FAILED if failed else w.TOOL, name=name)
        output = self._cut(str(message.get("content") or ""), TOOL_OUTPUT_CHARS)
        return (f'<article class="msg tool" id="m-{escape(str(message.get("id") or ""))}"><details class="tool">'
                f"<summary>{escape(title)}</summary><pre>{output}</pre></details></article>")

    def turn(self, turn: Turn, days: bool = True) -> str:
        message = turn.message
        role = str(message.get("role") or "")
        if role == "tool":
            return self._tool(message)
        default = w.USER if role == "user" else w.ASSISTANT
        who = f"{turn.speaker}:" if turn.speaker else f"{self.words(default)}:"
        stamp, moment = self._time(message.get("created_at"))
        parts = [self._day(moment) if days else "",
                 f'<article class="msg {"user" if role == "user" else "assistant"}" '
                 f'id="m-{escape(str(message.get("id") or ""))}">',
                 f'<div class="who"><span class="label">{escape(who)}</span>{stamp}</div>']
        thinking = str(message.get("thinking") or "").strip()
        if thinking:
            parts.append(f'<details class="thinking"><summary>{escape(self.words(w.REASONING))}</summary>'
                         f'<div class="text">{escape(thinking)}</div></details>')
        content = str(message.get("content") or "")
        if content.strip():
            body = escape(content.strip()) if role == "user" else self._markdown(content)
            parts.append(f'<div class="body">{body}</div>')
        calls = message.get("tool_calls") or []
        if calls:
            parts.append('<ul class="calls">')
            for call in calls:
                arguments = json.dumps(call.get("arguments", {}), ensure_ascii=False)
                label = escape(self.words(w.USES_TOOL, name=str(call.get("name") or "")))
                parts.append(f'<li>{label} <code class="args">{self._cut(arguments, ARGUMENT_CHARS)}</code></li>')
            parts.append("</ul>")
        files = [self.embedder.attachment(card) for card in message.get("attachments") or []]
        files = [item for item in files if item]
        if files:
            parts.append(f'<ul class="files">{"".join(files)}</ul>')
        parts.append("</article>")
        return "".join(parts)

    def version(self, version: EarlierVersion) -> str:
        template = w.EARLIER_ANSWER if version.kind == ANSWER else w.EARLIER_BRANCH
        title = f"{self.words(template, number=version.number)} · {self.words(w.NOT_SHOWN)}"
        body = "".join(self.turn(turn, days=False) for turn in version.turns)
        return (f'<details class="version"{" open" if self.printable else ""}><summary>{escape(title)}</summary>'
                f"{body}</details>")


def chat_page(conversation: dict, items: list, embedder: Embedder, words: w.Words, printable: bool = False,
              now: datetime | None = None) -> str:
    page = _Page(embedder, words, printable)
    title = str(conversation.get("title") or "Chat")
    shown = sum(1 for item in items if isinstance(item, Turn) and item.message.get("role") in ("user", "assistant"))
    moment = (now or datetime.now().astimezone())
    exported = words(w.EXPORTED, date=compact_timestamp(moment, words.language or "en"))
    body = "".join(page.version(item) if isinstance(item, EarlierVersion) else page.turn(item) for item in items)
    language = escape(words.language or "en", quote=True)
    return ("<!doctype html>\n"
            f'<html lang="{language}">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{CSP}">\n'
            '<meta name="generator" content="CarlEgid">\n'
            f"<title>{escape(title)}</title>\n<style>\n{TOKENS}{BASE_CSS}{CHAT_CSS}</style>\n</head>\n<body>\n"
            f'<main class="chat">\n<header class="export"><h1>{escape(title)}</h1>'
            f"<p>{escape(exported)} · {escape(words(w.MESSAGES, count=shown))}</p></header>\n"
            f"{body}\n</main>\n</body>\n</html>\n")
