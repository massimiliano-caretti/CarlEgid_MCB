"""
What a voice of the `speech` capability says (runtime/speech.py): the script cut into pieces with its pause markers
(speech_audio.marked_pieces), each piece cleaned for reading and rewritten by the page's own pronunciation list.

  spoken(text, language, cloned, words)   [(piece, pause after it, ends its paragraph)]
  page_words(words, language)             the page's list as one substitution, None when it has nothing to say
"""

from __future__ import annotations

from typing import Any

from engine.assistant.artifacts.runtime.speech_audio import marked_pieces

CLONED_PIECE_CHARS = 120
MAX_WORDS = 500                       # a page's own pronunciation list (pronunciation_entries.MAX_MINE)


def spoken(text: str, language: str, cloned: bool = False, words: Any = None) -> list[tuple[str, float, bool]]:
    """The pieces to say (piece, pause after it, whether it ends its paragraph), each cleaned for reading (Markdown,
    emoji, links) and with the page's pronunciation list applied: a piece left empty is dropped, its pause and its
    paragraph end go to the piece before. A saved voice gets one sentence (at most CLONED_PIECE_CHARS) per piece: on
    the CPU Chatterbox speaks about 20 times slower than real time, and its worker allows each request a few
    minutes."""
    from engine.assistant.speech.text_to_speech import markdown_to_speech_text
    reader = page_words(words, language)
    found: list[list] = []
    for piece, pause, ends in marked_pieces(text, CLONED_PIECE_CHARS if cloned else 0):
        clean = markdown_to_speech_text(piece, language)
        clean = reader(clean) if reader and clean else clean
        if clean:
            found.append([clean, pause, ends])
        elif found:
            found[-1][1] = max(found[-1][1], pause)
            found[-1][2] = found[-1][2] or ends
    return [(piece, pause, ends) for piece, pause, ends in found]


def page_words(words: Any, language: str) -> Any:
    """The page's pronunciation list as one substitution (pronunciation_reader.compile_reader, the respelling every
    voice reads), None when it has nothing for this language. A wrong entry is left out, never refused."""
    if not isinstance(words, list) or not words:
        return None
    from engine.assistant.speech.pronunciation_entries import clean_entries
    from engine.assistant.speech.pronunciation_reader import PLAIN, compile_reader
    entries = clean_entries(words[:MAX_WORDS], regex_allowed=False, strict=False, limit=MAX_WORDS)
    return compile_reader((entries, []), (language or "")[:2].lower(), PLAIN) if entries else None
