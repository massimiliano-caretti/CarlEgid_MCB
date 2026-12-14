"""
Rich messages on Telegram (integrations.telegram.rich_messages, off by default).

Task reports, long answers and answers with a table are sent with sendRichMessage (Bot API 10.1) as rich Markdown, which
Telegram renders with real tables, headings and lists. A long one (over LONG_ANSWER_CHARS) shows a short summary first
(its opening paragraphs) and the rest in a collapsed <details> block (RichBlockDetails): the detail opens with a tap.

  - The model's text is never trusted as markup: outside code, "<" is escaped (no HTML tag, so no button, link button or
    media block can come from an answer), images become plain links (Telegram would fetch them) and "$" before a digit
    is escaped (an amount is not a formula). An open code block is closed, so it cannot swallow the closing tag.
  - Over the documented limits (32768 characters, 500 blocks, 20 table columns) the message goes the MarkdownV2 way.
  - Any API error: that message is sent the MarkdownV2 way of today (telegram_format.py). A server without the method
    (404) turns rich messages off until the bridge restarts; the first failure is logged once as a warning.
  - With stream_drafts on, the drafts use sendRichMessageDraft (tables render while they stream); a refused rich draft
    falls back to the plain draft for the rest of that turn. The final message is always the normal one above, which
    removes the draft.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.i18n import msg

logger = logging.getLogger(__name__)

RICH_CHARS = 30000                                # the API allows 32768 characters: room for what is added here
MAX_BLOCKS = 450                                  # the API allows 500 blocks (rows, list items and quotations count)
MAX_TABLE_COLUMNS = 20
LONG_ANSWER_CHARS = 1500                          # longer than this: a summary first, the rest expandable
SUMMARY_CHARS = 600

_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_INLINE_CODE = re.compile(r"(`+)[^`\n]*?\1")
_IMAGE = re.compile(r"!\[([^\]\n]*)\]\(([^)\s]+)(?:\s+\"[^\"\n]*\")?\)")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def _plain(segment: str) -> str:
    """Text outside code: no HTML, no media fetched by Telegram, no amount read as a formula."""
    segment = segment.replace("<", "&lt;")
    segment = _IMAGE.sub(lambda m: f"[{m.group(1) or m.group(2)}]({m.group(2)})", segment)
    return re.sub(r"(?<!\\)\$(?=\d)", r"\\$", segment)


def _line(line: str) -> str:
    out, position = [], 0
    for match in _INLINE_CODE.finditer(line):
        out.append(_plain(line[position:match.start()]))
        out.append(match.group(0))
        position = match.end()
    out.append(_plain(line[position:]))
    return "".join(out)


def sanitize(text: str) -> str:
    """The answer as rich Markdown that carries only Markdown formatting (code blocks kept as they are)."""
    out: list[str] = []
    fence = ""
    for line in text.split("\n"):
        opening = _FENCE.match(line)
        if fence:
            out.append(line)
            if opening and opening.group(1) == fence:
                fence = ""
            continue
        if opening:
            fence = opening.group(1)
            out.append(line)
            continue
        out.append(_line(line))
    if fence:                                         # an open block is closed: it cannot swallow what follows
        out.append(fence)
    return "\n".join(out)


def _paragraphs(text: str) -> list[str]:
    """Blank-line separated blocks; a code block is never split."""
    blocks, current, fence = [], [], ""
    for line in text.split("\n"):
        opening = _FENCE.match(line)
        if opening and (not fence or opening.group(1) == fence):
            fence = "" if fence else opening.group(1)
        if not line.strip() and not fence:
            if current:
                blocks.append("\n".join(current))
                current = []
            continue
        current.append(line)
    if current:
        blocks.append("\n".join(current))
    return blocks


def shape(text: str) -> tuple[bool, int, int]:
    """(has a table, most table columns, blocks estimated) of rich Markdown."""
    table, columns, blocks, fence, previous = False, 0, 0, "", ""
    for line in text.split("\n"):
        opening = _FENCE.match(line)
        if opening:
            fence = "" if fence == opening.group(1) else (fence or opening.group(1))
            blocks += 1
            continue
        if fence:
            continue
        if _TABLE_RULE.match(line) and "|" in line and previous.strip().startswith("|"):
            table = True
            columns = max(columns, len([cell for cell in line.strip().strip("|").split("|")]))
        if line.strip():
            blocks += 1
        previous = line
    return table, columns, blocks


def split_summary(text: str) -> tuple[str, str]:
    """(summary, detail): the opening paragraphs under SUMMARY_CHARS; when even the first is longer, its first
    sentences with "…" and the whole text as the detail."""
    paragraphs = _paragraphs(text)
    taken: list[str] = []
    size = 0
    for paragraph in paragraphs:
        head = paragraph.lstrip()
        if _FENCE.match(head) or head.startswith("|") or size + len(paragraph) > SUMMARY_CHARS:
            break
        taken.append(paragraph)
        size += len(paragraph) + 2
    if taken:
        return "\n\n".join(taken), "\n\n".join(paragraphs[len(taken):])
    first = paragraphs[0] if paragraphs else ""
    if _FENCE.match(first.lstrip()) or first.lstrip().startswith("|"):
        return "", text
    summary = ""
    for sentence in _SENTENCE_END.split(first):
        if summary and len(summary) + len(sentence) + 1 > SUMMARY_CHARS:
            break
        summary = f"{summary} {sentence}".strip()
    return (summary[:SUMMARY_CHARS].rstrip() + " …"), text


def rich_markdown(answer: str, label: str, report: bool = False) -> str | None:
    """
    The rich Markdown of an answer, None when it goes the MarkdownV2 way: a short answer without a table (unless it is
    a task report), or one over the limits of a rich message.
    """
    text = (answer or "").strip()
    if not text:
        return None
    safe = sanitize(text)
    table, columns, blocks = shape(safe)
    if len(safe) > RICH_CHARS or columns > MAX_TABLE_COLUMNS or blocks > MAX_BLOCKS:
        return None
    long = len(text) > LONG_ANSWER_CHARS
    if not (report or long or table):
        return None
    if not long:
        return safe
    summary, detail = split_summary(safe)
    if not detail.strip():
        return safe
    head = f"{summary}\n\n" if summary else ""
    return f"{head}<details><summary>{_plain(label)}</summary>\n\n{detail}\n\n</details>"


class TelegramRich:
    """The rich messages of the bridge (telegram.py creates one per bridge)."""

    def __init__(self, bridge: Any):
        self._bridge = bridge
        self._unsupported = False                     # the server has no sendRichMessage (404): off until a restart
        self._warned = False

    @property
    def enabled(self) -> bool:
        return bool(self._bridge.config.get("rich_messages", False)) and not self._unsupported

    def reset(self) -> None:
        """A new run of the bridge (start): the server is asked again."""
        self._unsupported = self._warned = False

    def failed(self, exc: Exception) -> None:
        if getattr(exc, "status_code", 0) == 404:
            self._unsupported = True
        if not self._warned:
            self._warned = True
            logger.warning("Telegram rich message refused, MarkdownV2 used instead: %s", exc)
        else:
            logger.debug("Telegram rich message refused: %s", exc)

    async def send(self, address: Any, answer: str, report: bool = False) -> bool:
        """The answer as one rich message; False = not sent (the caller sends it the MarkdownV2 way)."""
        api = getattr(self._bridge, "_api", None)
        if not self.enabled or api is None:
            return False
        label = self._bridge.say(msg("Full report") if report else msg("Full answer"))
        markdown = rich_markdown(answer, label, report)
        if markdown is None:
            return False
        try:
            await api.send_rich(address, markdown)
        except Exception as exc:                      # any error: today's way for this message
            self.failed(exc)
            return False
        return True

    @staticmethod
    def draft_markdown(text: str) -> str:
        """The answer so far as a rich draft (the same safety as the final message)."""
        return sanitize(text)
