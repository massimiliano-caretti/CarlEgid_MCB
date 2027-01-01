"""
Answers in Telegram's MarkdownV2 (engine/integrations/channels/telegram.py): only well-formed Markdown becomes formatting,
everything else is escaped; long answers are split at line boundaries under the 4096-character limit of a message.
"""

from __future__ import annotations

import re

from engine.integrations.channels.common import split_plain as _split_plain

MESSAGE_LIMIT = 4096                              # Telegram limit of one message
SOURCE_CHUNK_CHARS = 3000                         # markdown chunk before escaping (escaping makes it longer)

# ---------------------------------------------------------------------------
# Markdown -> Telegram MarkdownV2
# ---------------------------------------------------------------------------

_SPECIAL = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")
_CODE_SPECIAL = re.compile(r"([`\\])")
_LINK_SPECIAL = re.compile(r"([)\\])")
_INLINE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    r"|\[(?P<label>[^\]\n]+)\]\((?P<url>https?://[^)\s]+)\)"
    r"|\*\*(?P<bold>[^*\n]+?)\*\*"
    r"|__(?P<bold2>[^_\n]+?)__"
    r"|~~(?P<strike>[^~\n]+?)~~"
    r"|(?<![\w*])\*(?P<italic>[^*\s](?:[^*\n]*?[^*\s])?)\*(?![\w*])"
    r"|(?<![\w_])_(?P<italic2>[^_\s](?:[^_\n]*?[^_\s])?)_(?![\w_])"
)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")


def escape_markdown_v2(text: str) -> str:
    """Plain text safe for parse_mode=MarkdownV2 (every reserved character escaped)."""
    return _SPECIAL.sub(r"\\\1", text)


def _escape_code(text: str) -> str:
    return _CODE_SPECIAL.sub(r"\\\1", text)


def _inline(text: str) -> str:
    out, position = [], 0
    for match in _INLINE.finditer(text):
        out.append(escape_markdown_v2(text[position:match.start()]))
        groups = match.groupdict()
        if groups["code"] is not None:
            out.append(f"`{_escape_code(groups['code'])}`")
        elif groups["url"] is not None:
            url = _LINK_SPECIAL.sub(r"\\\1", groups["url"])
            out.append(f"[{escape_markdown_v2(groups['label'])}]({url})")
        elif groups["bold"] is not None or groups["bold2"] is not None:
            out.append(f"*{escape_markdown_v2(groups['bold'] or groups['bold2'])}*")
        elif groups["strike"] is not None:
            out.append(f"~{escape_markdown_v2(groups['strike'])}~")
        else:
            out.append(f"_{escape_markdown_v2(groups['italic'] or groups['italic2'])}_")
        position = match.end()
    out.append(escape_markdown_v2(text[position:]))
    return "".join(out)


def markdown_to_telegram(text: str) -> str:
    """
    Converts the Markdown of the answers to MarkdownV2. Only well-formed constructs become
    formatting (code blocks, inline code, bold, italic, strikethrough, links, headings, bullets);
    everything else is escaped, so the result is always valid for Telegram.
    """
    out: list[str] = []
    code: list[str] | None = None
    language = ""
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```"):
            if code is None:
                code, language = [], re.sub(r"[^A-Za-z0-9_+-]", "", stripped[3:])[:20]
            else:
                out.append(f"```{language}\n{_escape_code(chr(10).join(code))}\n```")
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        heading = _HEADING.match(line)
        bullet = _BULLET.match(line)
        if heading:
            out.append(f"*{escape_markdown_v2(heading.group(1).replace('**', ''))}*")
        elif bullet:
            out.append(f"{bullet.group(1)}• {_inline(bullet.group(2))}")
        else:
            out.append(_inline(line))
    if code is not None:                                   # unterminated block: closed here
        out.append(f"```{language}\n{_escape_code(chr(10).join(code))}\n```")
    return "\n".join(out)


def split_markdown(text: str, limit: int = SOURCE_CHUNK_CHARS) -> list[str]:
    """
    Splits a long answer at line boundaries into chunks of at most about `limit` characters.
    A code block cut in two is closed at the end of a chunk and reopened in the next one.
    """
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    fence: str | None = None                       # opening line of the code block in progress
    step = max(1, limit // 2)
    for line in text.split("\n"):
        for piece in [line[i:i + step] for i in range(0, len(line), step)] or [""]:
            if current and size + len(piece) + 1 > limit:
                chunks.append("\n".join(current) + ("\n```" if fence else ""))
                current = [fence] if fence else []
                size = sum(len(part) + 1 for part in current)
            current.append(piece)
            size += len(piece) + 1
        if line.strip().startswith("```"):
            fence = None if fence else line.strip()[:24]
    if current and "".join(current).strip():
        chunks.append("\n".join(current))
    return chunks or [""]


def split_plain(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Plain text in pieces under the Telegram limit (at newlines when possible)."""
    return _split_plain(text, limit)


def telegram_messages(answer: str) -> list[tuple[str, str | None]]:
    """(text, parse_mode) of the messages that carry an answer."""
    messages: list[tuple[str, str | None]] = []
    for chunk in split_markdown(answer):
        converted = markdown_to_telegram(chunk)
        if len(converted) <= MESSAGE_LIMIT:
            messages.append((converted, "MarkdownV2"))
        else:
            messages += [(piece, None) for piece in split_plain(chunk)]
    return messages
