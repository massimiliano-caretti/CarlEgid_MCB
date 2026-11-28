"""
The names the API card finds missing, as an ERROR of the edit, and what the written code still gets wrong at the end of
the turn (split from loop_hooks.py, which may not grow past its size: the behaviour is the same).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.assist.loop_hooks import AssistSession


# "- cv2.CascadeClassifier: DOES NOT EXIST in cv2 5.0.0.93 ..." / "- x.y: NOT FOUND in the type declarations of ..."
MISSING_API = re.compile(r"^- (\S+?): (?:DOES NOT EXIST|NOT FOUND) ", re.MULTILINE)


def missing_api_names(card: str) -> set[str]:
    return set(MISSING_API.findall(card or ""))


def missing_api_warning(names: set[str]) -> str:
    """
    Live 2026-11-06 (FACE_TAG): the card said cv2.CascadeClassifier DOES NOT EXIST; the model wrote it again inside a
    try/except "to handle it gracefully", the tests passed and the detector could never find a face. The card alone
    reads as information: this line says it is an error.
    """
    listed = ", ".join(sorted(names))
    return (f"ERROR, this code calls names that do not exist in the installed libraries: {listed}. It cannot work, and a "
            "try/except around it only hides the failure (tests then pass on code that does nothing). Replace them with "
            "names that exist (the card below, lookup_api) before going on.")


def _used_names(path: Path, text: str) -> set[str]:
    """The identifiers the code uses (Python: names and attributes, never a comment or a string; else every word)."""
    if path.suffix.lower() in (".py", ".pyw"):
        import ast
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return set(re.findall(r"\w+", text))
        return {node.attr if isinstance(node, ast.Attribute) else node.id
                for node in ast.walk(tree) if isinstance(node, (ast.Attribute, ast.Name))}
    return set(re.findall(r"\w+", text))


def _written_code_problems(session: AssistSession, changes: list[tuple[Path, str | None]]) -> list[str]:
    """Problems still in the files as the turn leaves them: names that do not exist, the write smells."""
    from engine.coding.analysis.write_smells import smell_note

    problems = []
    for path, before in changes:
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        used = _used_names(path, text)
        still = sorted(name for name in session.missing_api.get(path, ()) if name.rsplit(".", 1)[-1] in used)
        if still:
            problems.append(f"{path.name} still calls names that do not exist: {', '.join(still)}")
        smells = smell_note(path, before, text, session.root)
        if smells:
            problems.append(f"{path.name}: " + smells)
    return problems


__all__ = ["MISSING_API", "missing_api_names", "missing_api_warning"]
