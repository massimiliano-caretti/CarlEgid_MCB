"""
Exact mode: old_text and new_text are both ONE whole definition of the same name, and old_text is that function as the
model remembers it, not as it is now. The edit is what replace_symbol does (the whole definition, by its name), so it
is done, and the result says which lines of the file old_text did not have.

A small model that rewrites a function sends it whole twice, and misremembers a line of its own earlier version: the
edit was refused and the same hundreds of tokens written again (v2/18, 2026-12-24: four refusals of one function, about
a fifth of the run's time). What is to be replaced is in no doubt there; what could be lost is shown.

Never (None here, the error of always): a name the file defines more than once or not at all; a fragment, or a
definition with anything around it; old_text too far from the function of the file (SIMILAR), which then is not the one
the model had in mind; a definition of a few lines (MIN_LINES: quoting it again costs little).
"""

from __future__ import annotations

import textwrap
from difflib import SequenceMatcher
from pathlib import PurePath

MIN_LINES = 6
SIMILAR = 0.6                        # of the lines, without their edge spaces
MAX_LOST = 6                         # lines quoted in the note
NOTE = ("(old_text was not the current text of {name}. Both texts are its whole definition, so lines {first}-{last} were "
        "replaced by new_text, as replace_symbol does.{lost})")
LOST = " The file had these lines, in neither text: {lines}. If one is still needed, add it back."


def _definitions(path: PurePath, text: str) -> list:
    from engine.tools.files import symbol_edit

    if path.suffix.lower() in (".py", ".pyi"):
        return symbol_edit.python_definitions(text)
    return symbol_edit.other_definitions(path, text)


def _only_definition(path: PurePath, text: str) -> str:
    """The name of the one definition the text is, from its first line to its last; "" for anything else."""
    from engine.tools.files.edit import EditError

    lines = textwrap.dedent(text.strip("\n")).rstrip().split("\n")
    if sum(1 for line in lines if line.strip()) < MIN_LINES:
        return ""
    try:
        found = _definitions(path, "\n".join(lines) + "\n")
    except EditError:                                    # not parsed, or a language without known ranges
        return ""
    if path.suffix.lower() not in (".py", ".pyi", ".rb") and not lines[-1].lstrip().startswith("}"):
        return ""                                        # cut: its last brace is missing
    outer = [d for d in found if d.start == 1 and d.end == len(lines)]
    return outer[0].qualname if len(outer) == 1 and "." not in outer[0].qualname else ""


def _content_lines(text: str) -> list[str]:
    return [line.strip() for line in text.split("\n") if line.strip()]


def replacement(content: str, old: str, new: str, name: str) -> tuple[str, str] | None:
    """(new content, note) when the edit is the replacement of one whole definition, else None."""
    path = PurePath(name)
    if not path.suffix or not (defined := _only_definition(path, old)) or _only_definition(path, new) != defined:
        return None
    from engine.tools.files import symbol_edit
    from engine.tools.files.edit import EditError

    try:
        after, place = symbol_edit.build_after(path, content, defined, new, "replace")
    except EditError:                                    # no such definition, several, or nothing to change
        return None
    current = _content_lines("\n".join(content.split("\n")[place.start - 1:place.end]))
    wanted = _content_lines(old)
    if SequenceMatcher(None, current, wanted, autojunk=False).ratio() < SIMILAR:
        return None
    kept = {*wanted, *_content_lines(new)}
    lost = [line for line in dict.fromkeys(current) if line not in kept and any(c.isalnum() for c in line)]
    quoted = "; ".join(f"`{line[:120]}`" for line in lost[:MAX_LOST]) + (
        f" and {len(lost) - MAX_LOST} more" if len(lost) > MAX_LOST else "")
    return after, NOTE.format(name=defined, first=place.start, last=place.end,
                              lost=LOST.format(lines=quoted) if lost else "")


__all__ = ["replacement"]
