"""
Shell lexer of the destructive command guard (security/destructive_guard.py).

parse_shell() splits a bash command line into SimpleCommand objects without running anything: quotes,
escapes, comments, here-documents, operators (&& || ; | & newlines), subshells ( ), groups { },
command substitutions $(...) and `...` (also inside double quotes), process substitutions <(...) and
redirections with file descriptors (2>&1, &>, >>). The commands inside substitutions are returned too,
up to MAX_DEPTH nested levels.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_DEPTH = 6                       # nested bash -c / $( ) levels followed
# Program name of the command that stands for a text nested deeper than MAX_DEPTH (argv: [TOO_DEEP, text]): it is not
# analysed, so the destructive guard asks for it instead of treating the hidden commands as harmless
TOO_DEEP = "<nested deeper than the guard follows>"


# ---------------------------------------------------------------------------
# Shell lexer
# ---------------------------------------------------------------------------

@dataclass
class SimpleCommand:
    argv: list[str]
    redirects: list[tuple[str, str]] = field(default_factory=list)
    heredocs: list[str] = field(default_factory=list)          # bodies of its here-documents (its stdin)
    piped_from: "SimpleCommand | None" = None                  # the command whose output is its stdin (a | b)
    substitutions: list[str] = field(default_factory=list)     # texts of its $(...) / `...` (each word is "$(...)")
    process_substitutions: list[str] = field(default_factory=list)   # texts of its <(...) / >(...) ("/dev/fd/63")
    # argv given as a list (run_python's subprocess calls, internal argv commands): the words are literal, not shell
    # words, so a `$` in them is not an expansion
    literal: bool = False


FUNCTION_HEADER = re.compile(r"^[A-Za-z_][\w.:-]*\(\)$")

_SEPARATORS = ("&&", "||", "|&", ";;&", ";;", ";&", "|", ";", "&", "(", ")")
_REDIRECTS = ("&>>", "&>", ">>", ">|", ">&", "<<<", "<<-", "<<", "<&", "<>", ">", "<")
_OPERATORS = sorted(_SEPARATORS + _REDIRECTS, key=len, reverse=True)


def _matching_paren(text: str, start: int) -> int:
    """Index of the ')' closing the '(' at `start` (quote-aware); len(text) when unbalanced."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'":
            end = text.find("'", i + 1)
            i = n if end < 0 else end + 1
            continue
        if c == '"':
            i = _skip_double_quoted(text, i + 1)
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _skip_double_quoted(text: str, i: int) -> int:
    n = len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == '"':
            return i + 1
        if c == "$" and text.startswith("$(", i):
            i = _matching_paren(text, i + 1) + 1
            continue
        i += 1
    return n


def _backtick_end(text: str, i: int) -> int:
    n = len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "`":
            return i
        i += 1
    return n


def _substitutions(text: str) -> list[str]:
    """The $(...) / `...` command texts bash runs while expanding `text` (an arithmetic body, an unquoted here-doc)."""
    found, i, n = [], 0, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text.startswith("$(", i):
            end = _matching_paren(text, i + 1)
            inner = text[i + 2:end]
            arithmetic = inner.startswith("(") and inner.endswith(")")
            found.extend(_substitutions(inner[1:-1]) if arithmetic else [inner])
            i = end + 1
            continue
        if text[i] == "`":
            end = _backtick_end(text, i + 1)
            found.append(text[i + 1:end])
            i = end + 1
            continue
        i += 1
    return found


_ANSI_C_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|.)", re.DOTALL)
_ANSI_C_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
                  "\\": "\\", "'": "'", '"': '"', "?": "?"}


def _ansi_c_end(text: str, i: int) -> int:
    """Index of the quote closing a $'...' string whose body starts at `i` (backslash escapes skipped)."""
    n = len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == "'":
            return i
        i += 1
    return n


def _ansi_c_decode(body: str) -> str:
    """The value of a $'...' string (bash ANSI-C quoting: \\n, \\xHH, \\nnn, \\uHHHH, \\cX...)."""
    def replace(match: re.Match) -> str:
        escape = match.group(1)
        try:
            if escape[0] in "xuU" and len(escape) > 1:
                return chr(int(escape[1:], 16))
            if escape[0] in "01234567":
                return chr(int(escape, 8) & 0xFF)
            if escape[0] == "c" and len(escape) == 2:
                return chr(ord(escape[1].upper()) & 0x1F)
        except (ValueError, OverflowError):
            return match.group(0)
        return _ANSI_C_SIMPLE.get(escape, match.group(0))
    return _ANSI_C_ESCAPE.sub(replace, body)


def parse_shell(text: str, depth: int = 0) -> list[SimpleCommand]:
    """
    Splits a bash command line into simple commands (argv + redirections). Commands inside
    substitutions and subshells are returned too (they run as well). Never raises.
    """
    commands: list[SimpleCommand] = []
    if not text or not text.strip():
        return commands
    if depth > MAX_DEPTH:
        return [SimpleCommand([TOO_DEEP, text])]                 # never silently dropped: unknown, so it is asked
    argv: list[str] = []
    redirects: list[tuple[str, str]] = []
    word: list[str] = []
    in_word = False
    pending_redirect: str | None = None
    heredocs: list[tuple[str, bool, list[str], bool]] = []      # (delimiter, <<-, sink, delimiter quoted)
    redirect_at = 0                                            # where the word of the pending redirection starts
    bodies: list[str] = []                                     # here-document bodies of the command being read
    substitutions: list[str] = []                              # $(...) / `...` texts of the command being read
    process_substitutions: list[str] = []                      # <(...) / >(...) texts of the command being read
    pipe_source: SimpleCommand | None = None
    last_command: SimpleCommand | None = None
    i, n = 0, len(text)

    def flush_word() -> None:
        nonlocal word, in_word, pending_redirect
        if not in_word:
            return
        value = "".join(word)
        word, in_word = [], False
        if pending_redirect:
            if pending_redirect in ("<<", "<<-"):
                quoted = any(mark in text[redirect_at:i] for mark in "'\"\\")
                heredocs.append((value, pending_redirect == "<<-", bodies, quoted))
            else:
                redirects.append((pending_redirect, value))
            pending_redirect = None
        else:
            argv.append(value)

    def end_command() -> None:
        nonlocal argv, redirects, bodies, pipe_source, last_command, substitutions, process_substitutions
        flush_word()
        last_command = None
        if argv or redirects:
            last_command = SimpleCommand(argv, redirects, bodies, pipe_source, substitutions, process_substitutions)
            commands.append(last_command)
            pipe_source = None
        argv, redirects, bodies, substitutions, process_substitutions = [], [], [], [], []

    def nested(inner: str, kind: str = "$(") -> None:
        (process_substitutions if kind == "<(" else substitutions).append(inner)
        commands.extend(parse_shell(inner, depth + 1))

    while i < n:
        c = text[i]
        if c == "\\":
            if i + 1 < n and text[i + 1] != "\n":
                word.append(text[i + 1])
                in_word = True
            i += 2
            continue
        if c == "$" and text.startswith("$'", i):                 # $'\x72m': ANSI-C quoting, decoded like bash
            end = _ansi_c_end(text, i + 2)
            word.append(_ansi_c_decode(text[i + 2:end]))
            in_word = True
            i = end + 1
            continue
        if c == "$" and text.startswith('$"', i):                 # $"...": a translatable double-quoted string
            i += 1
            continue
        if c == "'":
            end = text.find("'", i + 1)
            end = n if end < 0 else end
            word.append(text[i + 1:end])
            in_word = True
            i = end + 1
            continue
        if c == '"':
            j, value = i + 1, []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    if text[j + 1] in '$`"\\':
                        value.append(text[j + 1])
                    elif text[j + 1] != "\n":
                        value.append(text[j:j + 2])
                    j += 2
                    continue
                if text.startswith("$((", j):
                    end = _matching_paren(text, j + 1)
                    for inner in _substitutions(text[j:end + 1]):   # $(( $(rm ...) )) runs it (review 2026-10-29)
                        nested(inner)
                    value.append(text[j:end + 1])
                    j = end + 1
                    continue
                if text.startswith("$(", j):
                    end = _matching_paren(text, j + 1)
                    nested(text[j + 2:end])
                    value.append("$(...)")
                    j = end + 1
                    continue
                if text[j] == "`":
                    end = _backtick_end(text, j + 1)
                    nested(text[j + 1:end])
                    value.append("$(...)")
                    j = end + 1
                    continue
                value.append(text[j])
                j += 1
            word.append("".join(value))
            in_word = True
            i = j + 1
            continue
        if text.startswith("$((", i):
            end = _matching_paren(text, i + 1)
            for inner in _substitutions(text[i:end + 1]):       # $(( $(rm ...) )) runs it (review 2026-10-29)
                nested(inner)
            word.append(text[i:end + 1])
            in_word = True
            i = end + 1
            continue
        if text.startswith("$(", i):
            end = _matching_paren(text, i + 1)
            nested(text[i + 2:end])
            word.append("$(...)")
            in_word = True
            i = end + 1
            continue
        if c == "`":
            end = _backtick_end(text, i + 1)
            nested(text[i + 1:end])
            word.append("$(...)")
            in_word = True
            i = end + 1
            continue
        if c in "<>" and i + 1 < n and text[i + 1] == "(":          # process substitution <( ) >( )
            end = _matching_paren(text, i + 1)
            nested(text[i + 2:end], "<(")
            flush_word()
            word, in_word = ["/dev/fd/63"], True
            i = end + 1
            continue
        if c == "#" and not in_word:
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if c in " \t\r":
            flush_word()
            i += 1
            continue
        if c == "\n":
            end_command()
            i += 1
            # Here-document bodies are data, not commands; they are kept as the stdin of their command
            # (`bash <<EOF` runs its body); an unquoted delimiter: bash runs the body's $(...) / `...` (review 2026-10-29)
            for delimiter, strip_tabs, sink, quoted in heredocs:
                lines = []
                while i < n:
                    end = text.find("\n", i)
                    line = text[i:] if end < 0 else text[i:end]
                    i = n if end < 0 else end + 1
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                    lines.append(line)
                sink.append("\n".join(lines))
                for inner in [] if quoted else _substitutions(sink[-1]):
                    commands.extend(parse_shell(inner, depth + 1))
            heredocs = []
            continue
        op = next((o for o in _OPERATORS if text.startswith(o, i)), None)
        if op:
            if op in _REDIRECTS:
                if in_word and "".join(word).isdigit():          # 2> : file descriptor, not a word
                    word, in_word = [], False
                else:
                    flush_word()
                pending_redirect, redirect_at = op, i + len(op)
            elif in_word and (op == "(" or (op == ")" and "".join(word).count("(") > "".join(word).count(")"))):
                word.append(c)                                   # e.g. a=(x) arrays, f(): part of the word
                i += 1
                if FUNCTION_HEADER.match("".join(word)):
                    end_command()                                # f(){ ...;} / f()(...): the body is parsed apart
                continue
            else:
                end_command()
                if op in ("|", "|&"):
                    pipe_source = last_command                   # its output is the stdin of the next command
            i += len(op)
            continue
        word.append(c)
        in_word = True
        i += 1
    end_command()
    return commands
