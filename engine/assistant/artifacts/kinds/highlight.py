"""
Code highlighting for the kinds: Pygments' lexers when Pygments is installed, the token classes of theme.py
(tk-k keyword, tk-s string, tk-n number, tk-c comment, tk-f function / class / builtin); plain escaped code otherwise
or when the language is unknown. Never guesses the language.
"""

from __future__ import annotations

import importlib.util
from html import escape

MAX_HIGHLIGHT_CHARS = 200_000            # a huge block is shown plain: lexing it would cost more than it gives

_CLASSES = (("Comment", "tk-c"), ("Literal.String", "tk-s"), ("Literal.Number", "tk-n"), ("Keyword", "tk-k"),
            ("Name.Function", "tk-f"), ("Name.Class", "tk-f"), ("Name.Builtin", "tk-f"), ("Name.Decorator", "tk-f"))


def available() -> bool:
    return importlib.util.find_spec("pygments") is not None


def _token_class(token_type) -> str:
    name = str(token_type).removeprefix("Token.")
    return next((css for prefix, css in _CLASSES if name == prefix or name.startswith(prefix + ".")), "")


def highlight(code: str, language: str) -> str:
    """The code as safe HTML (the inside of a <code>), coloured when a lexer for `language` exists."""
    if not language or len(code) > MAX_HIGHLIGHT_CHARS or not available():
        return escape(code)
    from pygments import lex
    from pygments.lexers import get_lexer_by_name
    from pygments.util import ClassNotFound
    try:
        lexer = get_lexer_by_name(language.lower(), stripnl=False, ensurenl=False)
    except ClassNotFound:
        return escape(code)
    parts = []
    for token_type, value in lex(code, lexer):
        css = _token_class(token_type)
        parts.append(f'<span class="{css}">{escape(value)}</span>' if css and value.strip() else escape(value))
    return "".join(parts)
