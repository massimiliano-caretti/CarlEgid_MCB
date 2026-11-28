"""
Terminal rendering of the streamed Markdown answer.

The answer arrives in small fragments: the renderer keeps the current line in a buffer and
writes it as soon as it is safe (complete line, or a word boundary with balanced ** and `
markers), so the text still appears progressively. Supported: headings, bold, italics,
inline code, links, bullets, quotes, rules and fenced code blocks with a simple
keyword/string/comment/number highlighter.

When the output is not a terminal (pipe, file) the text is written unchanged.
"""

from __future__ import annotations

import re
from typing import TextIO

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
ITALIC = "\033[3m"
UNDERLINE = "\033[4m"
RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
CYAN = "\033[36m"
GREY = "\033[90m"

# Control characters of untrusted text (the model's answer, tool arguments, engine messages): on a terminal an escape
# sequence could rewrite the screen, change the window title or set the clipboard (OSC 52), so they are removed
# before anything is written there. Tab and newline stay; the CLI adds its own colours afterwards.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def terminal_safe(text: str) -> str:
    """The text without terminal control characters (escape sequences, carriage returns, C1 codes)."""
    return _CONTROL.sub("", text)


# --------------------------------------------------------------------------- #
# Code highlighting
# --------------------------------------------------------------------------- #

_PYTHON = {
    "False", "None", "True", "and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del",
    "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
    "not", "or", "pass", "raise", "return", "try", "while", "with", "yield", "match", "case", "self",
}
_JS = {
    "async", "await", "break", "case", "catch", "class", "const", "continue", "default", "delete", "do", "else",
    "export", "extends", "false", "finally", "for", "function", "if", "import", "in", "instanceof", "let", "new",
    "null", "return", "super", "switch", "this", "throw", "true", "try", "typeof", "undefined", "var", "void",
    "while", "yield", "from", "of", "interface", "type", "enum", "implements", "public", "private", "readonly",
}
_SHELL = {
    "if", "then", "else", "elif", "fi", "for", "while", "do", "done", "case", "esac", "in", "function", "return",
    "export", "local", "set", "unset", "echo", "exit", "source", "cd", "sudo",
}
_C_LIKE = {
    "auto", "bool", "break", "case", "char", "class", "const", "continue", "default", "do", "double", "else",
    "enum", "extern", "false", "float", "for", "fn", "if", "impl", "int", "let", "long", "match", "mut", "namespace",
    "new", "nullptr", "pub", "return", "self", "short", "signed", "sizeof", "static", "struct", "switch", "template",
    "true", "typedef", "union", "unsigned", "use", "void", "while", "func", "package", "import", "var", "go",
}
_KEYWORDS = {
    "python": _PYTHON, "py": _PYTHON, "python3": _PYTHON,
    "javascript": _JS, "js": _JS, "typescript": _JS, "ts": _JS, "jsx": _JS, "tsx": _JS,
    "bash": _SHELL, "sh": _SHELL, "shell": _SHELL, "zsh": _SHELL, "console": _SHELL,
    "c": _C_LIKE, "cpp": _C_LIKE, "c++": _C_LIKE, "rust": _C_LIKE, "rs": _C_LIKE, "go": _C_LIKE,
    "java": _C_LIKE | _JS, "csharp": _C_LIKE, "cs": _C_LIKE,
}
_HASH_COMMENT = {"python", "py", "python3", "bash", "sh", "shell", "zsh", "console", "yaml", "yml", "toml", "ruby",
                 "rb", "r", "perl", "dockerfile", "makefile", "ini", "conf", ""}

_DASH_COMMENT = {"sql", "lua", "haskell", "hs"}

_TOKEN = re.compile(
    r"(?P<string>\"(?:\\.|[^\"\\])*\"?|'(?:\\.|[^'\\])*'?)"
    r"|(?P<comment>(?://|#|--(?=\s)).*)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<word>[A-Za-z_][A-Za-z0-9_]*)"
)


def _is_comment(marker: str, language: str, hash_comments: bool) -> bool:
    if marker == "#":
        return hash_comments
    if marker == "--":
        return language in _DASH_COMMENT
    return not hash_comments or language == ""


def highlight(line: str, language: str) -> str:
    """Colors one line of code (keywords, strings, comments, numbers)."""
    language = language.lower()
    keywords = _KEYWORDS.get(language, _PYTHON | _JS)
    hash_comments = language in _HASH_COMMENT
    out, position = [], 0
    for match in _TOKEN.finditer(line):
        kind, text = match.lastgroup, match.group()
        if kind == "comment":
            marker = "#" if text.startswith("#") else text[:2]
            if not _is_comment(marker, language, hash_comments):
                continue                      # e.g. '//' in Python, '#' in JS: plain text, rest left uncolored
        out.append(line[position:match.start()])
        position = match.end()
        if kind == "string":
            out.append(f"{GREEN}{text}{RESET}")
        elif kind == "comment":
            out.append(f"{GREY}{text}{RESET}")
            break
        elif kind == "number":
            out.append(f"{YELLOW}{text}{RESET}")
        elif text in keywords:
            out.append(f"{MAGENTA}{text}{RESET}")
        else:
            out.append(text)
    out.append(line[position:])
    return "".join(out)


# --------------------------------------------------------------------------- #
# Inline Markdown
# --------------------------------------------------------------------------- #

_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*|__(?=\S)(.+?)(?<=\S)__")
_ITALIC = re.compile(r"(?<![*\w])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![*\w])")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_FENCE = re.compile(r"^\s*(```|~~~)\s*([\w+#.-]*)")


def render_inline(text: str, base: str = "") -> str:
    """Bold, italics, `code` and [links](url); `base` is the style of the line (restored after each span)."""
    restore = RESET + base
    parts = text.split("`")
    if len(parts) % 2 == 0:                    # unpaired backtick: leave the last one as text
        parts[-2] += "`" + parts.pop()
    out = []
    for index, part in enumerate(parts):
        if index % 2:
            out.append(f"{CYAN}{part}{restore}")
            continue
        part = _LINK.sub(lambda m: f"{UNDERLINE}{m.group(1)}{restore} {GREY}({m.group(2)}){restore}", part)
        part = _BOLD.sub(lambda m: f"{BOLD}{m.group(1) or m.group(2)}{restore}", part)
        part = _ITALIC.sub(lambda m: f"{ITALIC}{m.group(1)}{restore}", part)
        out.append(part)
    return "".join(out)


def _balanced(text: str) -> bool:
    """True when no inline marker is left open (it is safe to render this piece on its own)."""
    if text.count("`") % 2 or text.count("**") % 2 or text.count("__") % 2:
        return False
    return text.replace("**", "").count("*") % 2 == 0 and "[" not in text.rsplit("]", 1)[-1]


def _line_prefix(line: str) -> tuple[str, str, str] | None:
    """(rendered prefix, style of the rest of the line, rest) for headings, bullets and quotes."""
    heading = re.match(r"^(#{1,6})\s+(.*)$", line)
    if heading:
        style = BOLD + UNDERLINE if len(heading.group(1)) == 1 else BOLD + BLUE
        return style, style, heading.group(2)
    bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
    if bullet:
        return f"{bullet.group(1)}• ", "", bullet.group(2)
    numbered = re.match(r"^(\s*\d+[.)])\s+(.*)$", line)
    if numbered:
        return f"{BOLD}{numbered.group(1)}{RESET} ", "", numbered.group(2)
    quote = re.match(r"^>\s?(.*)$", line)
    if quote:
        return f"{GREY}│ ", GREY + ITALIC, quote.group(1)
    return None


class MarkdownStream:
    """
    Writes the streamed answer to `out`, rendering Markdown when `color` is True. sanitize: `out` is a terminal, the
    control characters of the answer are removed (always with color; a pipe receives the text unchanged).
    """

    def __init__(self, out: TextIO, color: bool, sanitize: bool = False):
        self.out = out
        self.color = color
        self.sanitize = sanitize or color
        self.buffer = ""
        self.code_language: str | None = None    # inside a fenced block: its language ("" = none)
        self.line_open = False                   # part of the current line already written
        self.line_style = ""
        self.wrote_anything = False
        self.ends_with_newline = True

    # -- public -------------------------------------------------------------

    def feed(self, text: str) -> None:
        if self.sanitize:
            text = terminal_safe(text)
        if not text:
            return
        self.wrote_anything = True
        if not self.color:
            self._write(text)
            return
        self.buffer += text
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            self._finish_line(line)
        self._flush_partial()

    def finish(self) -> None:
        """End of the answer: writes what is left and makes sure the output ends with a newline."""
        if self.color and (self.buffer or self.line_open):
            self._finish_line(self.buffer)
            self.buffer = ""
        if self.color and self.code_language is not None:
            self._write(RESET)
            self.code_language = None
        if self.wrote_anything and not self.ends_with_newline:
            self._write("\n")
        self.out.flush()

    # -- internals ----------------------------------------------------------

    def _write(self, text: str) -> None:
        if text:
            self.out.write(text)
            self.ends_with_newline = text.endswith("\n")
            self.out.flush()

    def _finish_line(self, line: str) -> None:
        if self.line_open:
            self._write(render_inline(line, self.line_style) + (RESET if self.line_style else "") + "\n")
            self.line_open, self.line_style = False, ""
            return
        self._write(self._render_line(line) + "\n")

    def _render_line(self, line: str) -> str:
        fence = _FENCE.match(line)
        if fence:
            if self.code_language is None:
                self.code_language = fence.group(2)
            else:
                self.code_language = None
            return f"{GREY}{line}{RESET}"
        if self.code_language is not None:
            return highlight(line, self.code_language)
        if re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
            return f"{GREY}{'─' * 40}{RESET}"
        prefix = _line_prefix(line)
        if prefix:
            rendered_prefix, style, rest = prefix
            return rendered_prefix + render_inline(rest, style) + RESET
        return render_inline(line)

    def _flush_partial(self) -> None:
        """Writes the safe part of an unfinished line (only prose, never code or a possible fence)."""
        if self.code_language is not None or not self.buffer:
            return
        if not self.line_open:
            stripped = self.buffer.lstrip()
            # Wait until the start of the line is unambiguous (fence, heading, bullet, rule, table)
            if len(stripped) < 4 or stripped[0] in "`~|" or " " not in self.buffer.strip():
                return
            if re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", self.buffer):
                return
            prefix = _line_prefix(self.buffer)
            if prefix:
                rendered_prefix, self.line_style, rest = prefix
                self._write(rendered_prefix + self.line_style)
                self.buffer = rest
            self.line_open = True
        cut = self.buffer.rfind(" ")
        while cut > 0 and not _balanced(self.buffer[:cut]):
            cut = self.buffer.rfind(" ", 0, cut)
        if cut > 0:
            piece, self.buffer = self.buffer[:cut + 1], self.buffer[cut + 1:]
            self._write(render_inline(piece, self.line_style))
