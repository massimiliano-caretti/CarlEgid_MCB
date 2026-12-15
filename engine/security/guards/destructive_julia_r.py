"""
Julia and R cells of a CodiCEBook (engine/assistant/artifacts/runtime/kernel.py, interface.notebook_julia_r) for the
destructive command guard: the same candidates the Python cells give (destructive_notebook.py), found by reading the
code's calls, never by running it.

    Julia   rm / unlink (recursive=true: a tree), mv (a move over its destination), cp(...; force=true) (an
            overwrite), a command in backticks (`rm -rf x`, run / pipeline / read of it: judged as a shell line), a
            cell in shell mode (";ls"), ccall / @ccall (a C call does anything: asked)
    R       unlink (recursive = TRUE), file.remove, fs::file_delete / dir_delete, file.rename, file.copy(overwrite =
            TRUE), system / system2 / shell (the command judged as a shell line), tools::pskill

A literal path is judged like the shell's; a computed one (a variable, an interpolated string, paste0) is confirmed,
fail closed, as a Python script's (data["python"]). Comments and the text inside strings never count as a call.

    julia_candidates(code) / r_candidates(code) / language_candidates(language, cells)
"""

from __future__ import annotations

import re

from engine.security.guards.destructive_commands import Candidate
from engine.security.shell.shell_unwrap import Invocation

MAX_CODE = 400_000                      # characters of one cell read; a longer cell is asked as a whole
# Julia: '...' is one character (an apostrophe after a name is the adjoint, not a string); R: '...' is a string
STRINGS = {"julia": re.compile(r'"""(?:[^"\\]|\\.|"(?!""))*"""|"(?:[^"\\\n]|\\.)*"|\'(?:\\[^\'\n]{1,9}|[^\'\\\n])\'|'
                               r'`(?:[^`\\]|\\.)*`', re.S),
           "r": re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|`(?:[^`\\\n]|\\.)*`', re.S)}
SLOT = "\x00{}\x00"
SLOT_RE = re.compile(r"\x00(\d+)\x00")
NAME = r"(?<![\w.:$@])"
JULIA_CALLS = re.compile(NAME + r"(?:Base\.(?:Filesystem\.)?)?(rm|unlink|mv|cp|run|pipeline|success)\s*\(")
JULIA_C = re.compile(NAME + r"@?ccall\b")
R_CALLS = re.compile(NAME + r"(?:base::|fs::|tools::)?(unlink|file\.remove|file_delete|dir_delete|file\.rename|"
                     r"file\.copy|system2?|shell|pskill)\s*\(")
TRUE = {"julia": re.compile(r"^\s*(\w+)\s*=\s*true\s*$"), "r": re.compile(r"^\s*(\w+)\s*=\s*(?:TRUE|T)\s*$")}


def _masked(code: str, language: str, comment: re.Pattern) -> tuple[str, list[str]]:
    """The code with every string literal replaced by a slot (its text kept aside) and the comments removed."""
    found: list[str] = []

    def keep(match: re.Match) -> str:
        found.append(match.group(0))
        return SLOT.format(len(found) - 1)

    text = STRINGS[language].sub(keep, code[:MAX_CODE])
    return comment.sub("", text), found


def _arguments(text: str, start: int) -> tuple[list[str], int]:
    """The top-level arguments of the call whose "(" is at start - 1 (Julia's ";" keywords split too), and its end."""
    depth, parts, current, at = 1, [], "", start
    while at < len(text) and depth:
        char = text[at]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        if depth == 1 and char in ",;":
            parts.append(current)
            current = ""
        elif depth:
            current += char
        at += 1
    parts.append(current)
    return [part.strip() for part in parts if part.strip()], at


def _literal(argument: str, strings: list[str]) -> str | None:
    """The value of an argument that is one plain string literal (no interpolation), else None."""
    match = SLOT_RE.fullmatch(argument.strip())
    if not match:
        return None
    raw = strings[int(match.group(1))]
    if raw.startswith(("`", '"""')):
        return None
    body = raw[1:-1]
    if "$" in body and raw.startswith('"'):                     # Julia's "$x" (R has no interpolation, "$" is text)
        return None
    return body.replace('\\"', '"').replace("\\'", "'").replace("\\\\", "\\")


def _keywords(arguments: list[str], language: str) -> set[str]:
    return {match.group(1) for argument in arguments if (match := TRUE[language].match(argument))}


def _positional(arguments: list[str]) -> list[str]:
    return [argument for argument in arguments if not re.match(r"^\s*\w+\s*=(?!=)", argument)]


def _unknown(kind: str, text: str, recursive: bool = False) -> Candidate:
    return Candidate(kind, Invocation([]), recursive=recursive, data={"unknown_targets": True, "text": text[:200]})


def _delete(target: str | None, text: str, recursive: bool) -> Candidate:
    if target is None:
        return _unknown("delete", text, recursive)
    return Candidate("delete", Invocation(["rm", "-r", target] if recursive else ["rm", target]), targets=[target],
                     recursive=recursive)


def _overwrite(source: str | None, destination: str | None, text: str, move: bool) -> Candidate:
    if destination is None:
        return _unknown("overwrite", text)
    return Candidate("overwrite", Invocation(["mv" if move else "cp", source or "$X", destination]),
                     targets=[destination], data={"sources": [source] if source is not None else [], "into": False,
                                                  "move": move, "no_clobber": False, "unknown_sources": source is None})


def _shell(command: str | None, text: str) -> list[Candidate]:
    from engine.security.guards.destructive_rules import shell_candidates
    if command is None:
        return [Candidate("unknown", Invocation([]), data={"text": text[:200]})]
    found = shell_candidates(command)
    for candidate in found:
        candidate.variables = None                       # $X: a value of the cell, not a variable of a shell line
    return found


def _finish(found: list[Candidate]) -> list[Candidate]:
    for candidate in found:
        candidate.data["python"] = True                  # computed targets confirmed, as a Python script's
    return found


def julia_candidates(code: str) -> list[Candidate]:
    """Candidates of one Julia cell."""
    if len(code) > MAX_CODE:
        return [Candidate("unknown", Invocation([]), data={"text": code[:200]})]
    stripped = code.lstrip()
    if stripped.startswith(";"):                         # IJulia's shell mode: the whole cell is a shell command
        return _finish(_shell(stripped[1:], stripped))
    text, strings = _masked(code, "julia", re.compile(r"#=.*?=#|#[^\n]*", re.S))
    found: list[Candidate] = []
    for match in JULIA_CALLS.finditer(text):
        name = match.group(1)
        arguments, end = _arguments(text, match.end())
        shown = SLOT_RE.sub(lambda slot: strings[int(slot.group(1))], text[match.start():end])
        values = [_literal(argument, strings) for argument in _positional(arguments)]
        flags = _keywords(arguments, "julia")
        if name in ("rm", "unlink"):
            found.append(_delete(values[0] if values else None, shown, "recursive" in flags))
        elif name == "mv":
            found.append(_overwrite(values[0] if values else None, values[1] if len(values) > 1 else None, shown, True))
        elif name == "cp" and "force" in flags:
            found.append(_overwrite(values[0] if values else None, values[1] if len(values) > 1 else None, shown, False))
        elif name in ("run", "pipeline", "success"):
            command = _positional(arguments)[:1]
            slot = SLOT_RE.fullmatch(command[0]) if command else None
            if not slot or not strings[int(slot.group(1))].startswith("`"):
                found.append(Candidate("unknown", Invocation([]), data={"text": shown[:200]}))   # a computed command
    for raw in strings:                                 # every command in backticks, wherever it is used
        if raw.startswith("`"):
            body = raw[1:-1]
            found += _shell(re.sub(r"\$(\w+|\([^)]*\))", "$X", body), body)
    if JULIA_C.search(text):
        found.append(Candidate("unknown", Invocation([]), data={"text": "ccall: " + code[:180]}))
    return _finish(found)


def r_candidates(code: str) -> list[Candidate]:
    """Candidates of one R cell."""
    if len(code) > MAX_CODE:
        return [Candidate("unknown", Invocation([]), data={"text": code[:200]})]
    text, strings = _masked(code, "r", re.compile(r"#[^\n]*"))
    found: list[Candidate] = []
    for match in R_CALLS.finditer(text):
        name = match.group(1)
        arguments, end = _arguments(text, match.end())
        shown = SLOT_RE.sub(lambda slot: strings[int(slot.group(1))], text[match.start():end])
        positional = _positional(arguments)
        values = [_literal(argument, strings) for argument in positional]
        flags = _keywords(arguments, "r")
        first = values[0] if values else None
        if name in ("unlink", "file.remove", "file_delete", "dir_delete"):
            targets = values or [None]
            for target in targets:
                found.append(_delete(target, shown, "recursive" in flags or name == "dir_delete"))
        elif name == "file.rename":
            found.append(_overwrite(first, values[1] if len(values) > 1 else None, shown, True))
        elif name == "file.copy" and "overwrite" in flags:
            found.append(_overwrite(first, values[1] if len(values) > 1 else None, shown, False))
        elif name in ("system", "shell"):
            found += _shell(first, shown)
        elif name == "system2":
            found += _shell(_system2(first, positional[1:2] + _keyword(arguments, "args"), strings), shown)
        elif name == "pskill":
            pid = first or (positional[0] if positional and positional[0].isdigit() else "$X")
            found.append(Candidate("kill", Invocation(["kill", pid]), targets=[pid]))
    return _finish(found)


def _keyword(arguments: list[str], name: str) -> list[str]:
    return [value for argument in arguments
            for key, _, value in [argument.partition("=")] if key.strip() == name and not value.startswith("=")]


def _system2(program: str | None, rest: list[str], strings: list[str]) -> str | None:
    """system2(command, args): the command line when the program and every argument are literal strings (args a
    string or c("...", ...)), else None (computed: asked)."""
    if program is None:
        return None
    words = []
    for argument in rest:
        if SLOT_RE.sub("", argument).replace("c(", "").strip(" ,()"):
            return None
        for slot in SLOT_RE.findall(argument):
            value = _literal(SLOT.format(slot), strings)
            if value is None:
                return None
            words.append(value)
    return " ".join([program, *words])


def language_candidates(language: str, cells: list[str]) -> list[Candidate]:
    """The candidates of Julia ("julia") or R ("r") cells."""
    reader = julia_candidates if language == "julia" else r_candidates
    return [candidate for code in cells for candidate in reader(code)]
