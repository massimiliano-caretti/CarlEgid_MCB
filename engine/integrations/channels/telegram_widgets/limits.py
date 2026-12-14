"""
The documented limits of a Telegram widget (Bot API 10.4, https://core.telegram.org/bots/api#sendwidget and the widget
guide https://core.telegram.org/bots/widgets "Limits"), checked here before anything is sent.

  HTML                 1-32768 bytes of UTF-8, no NUL character (INPUT_MEDIA_WIDGET_TOO_LARGE / _HTML_INVALID)
  compressed HTML      at most 4096 bytes after zlib at level 9: "Python's zlib counts exactly as the server does"
                       (the guide's "Counting the size"), so len(zlib.compress(html, 9)) is the number checked
  state                chat_data and public_data: at most 1024 bytes of UTF-8 each (INPUT_MEDIA_WIDGET_DATA_TOO_LARGE)
  caption              0-1024 characters
  requests             a widget sent without allow_queries cannot send any request (NOT_ALLOWED in the widget, nothing
                       reaches the bot): CarlEgid's widgets never pass allow_queries, so the 15-second answer and the 5
                       requests per 5 seconds have nothing to apply to. QUERY_ANSWER_S and QUERIES_PER_5_S keep the
                       numbers for the day a widget asks the bot.
The runtimes keep their own state in the message's localStorage (4 KB per area on the device): they save at most
STATE_BYTES of it, the same budget as the Bot API state.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass

HTML_BYTES = 32768
ZLIB_BYTES = 4096
ZLIB_LEVEL = 9
STATE_BYTES = 1024
CAPTION_CHARS = 1024
QUERY_ANSWER_S = 15
QUERIES_PER_5_S = 5


@dataclass(frozen=True)
class Size:
    raw: int                                  # bytes of UTF-8
    packed: int                               # bytes after zlib at level 9, as the server counts

    @property
    def fits(self) -> bool:
        return 1 <= self.raw <= HTML_BYTES and self.packed <= ZLIB_BYTES


def measure(html: str) -> Size:
    data = html.encode("utf-8")
    return Size(len(data), len(zlib.compress(data, ZLIB_LEVEL)))


def problem(html: str, chat_data: str | None = None) -> str:
    """Why Telegram would refuse this widget ("" when it fits every limit)."""
    if "\x00" in html:
        return "the HTML holds a NUL character"
    size = measure(html)
    if not size.raw:
        return "the HTML is empty"
    if size.raw > HTML_BYTES:
        return f"{size.raw} bytes of HTML (at most {HTML_BYTES})"
    if size.packed > ZLIB_BYTES:
        return f"{size.packed} bytes after zlib (at most {ZLIB_BYTES})"
    if chat_data is not None and (len(chat_data.encode("utf-8")) > STATE_BYTES or "\x00" in chat_data):
        return f"a state over {STATE_BYTES} bytes"
    return ""
