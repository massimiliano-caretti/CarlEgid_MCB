"""
Self-review note at the end of a coding turn: the turn's diff and a short quality checklist, one extra model round.

A large model re-reads its own diff before answering; a small one declares itself done. Here the machine puts the
diff in front of the model once, with the checks a reviewer makes that the deterministic verification does not: dead
code and leftover instrumentation, logic duplicated from existing helpers, names and error handling that differ from
the file, comment noise, unrelated hunks, tests and docs. The model either edits or answers "reviewed, nothing to
change": one round at most per turn, never in lean or fast turns.

  due(settings, effort, verification_level, changed_lines)   whether the note is due for this turn
  diff_line_count(changes)                                   added + removed source lines (tests not counted)
  duplicate_helpers(tool_outputs)                            existing helpers the "search before writing" notes named
  review_note(diff_text, duplicates, truncated)              the note

Setting agent.self_review: auto (verification standard or thorough and more than agent.self_review_min_lines changed
lines) | on (every turn that changed files) | off. The note is appended to the request like every other turn note
(prompt cache: earlier messages never change).
"""

from __future__ import annotations

import difflib
import logging
import re
from pathlib import Path
from typing import Iterable

from engine.coding.assist.model_profile import setting

logger = logging.getLogger(__name__)

MODE_AUTO, MODE_ON, MODE_OFF = "auto", "on", "off"
DEFAULT_MIN_LINES = 30
DIFF_CHARS = 6000                   # the diff shown to the model at most
MAX_FILE_BYTES = 400_000
REVIEW_LEVELS = ("standard", "thorough")
REVIEWED_ANSWER = "reviewed, nothing to change"
REVIEWED_REPLY = re.compile(r"^\W*reviewed\W+nothing\s+to\s+change\W*$", re.IGNORECASE)
# One "[Search before writing]" note: "new function `slug`: similar existing helpers: slugify (utils.py:12) — reuse..."
DUPLICATE_NOTE = re.compile(r"similar existing (?:helpers|classes): (.+?) — reuse", re.S)
CHECKLIST = (
    "leftover debugging code, TODO / FIXME placeholders, bare `pass` bodies, print or logging instrumentation",
    "logic duplicated from existing helpers{duplicates}",
    "names consistent with the rest of the file (casing, vocabulary, prefixes)",
    "error handling done the way the module does it (same exceptions, same logging or return pattern)",
    "docstrings and comments only where the file already has them; no comment that repeats the code",
    "no unrelated hunks: no reformatting, renaming or refactoring of lines the request did not need",
    "tests and documentation updated where the project keeps them",
    "no existing test weakened, deleted or skipped to make it pass (fix the code, or say why the test is wrong)",
)


def mode(settings) -> str:
    """agent.self_review as auto | on | off (booleans and unknown values accepted: true = on, false = off)."""
    value = str(setting(settings, "self_review", MODE_AUTO)).strip().lower()
    if value in ("1", "true", "yes"):
        return MODE_ON
    if value in ("0", "false", "no", "none", ""):
        return MODE_OFF
    return value if value in (MODE_AUTO, MODE_ON, MODE_OFF) else MODE_AUTO


def due(settings, effort: str, verification_level: str, changed_lines: int, lean: bool = False) -> bool:
    """Never in lean or fast turns; auto needs verification standard+ and a diff over self_review_min_lines."""
    kind = mode(settings)
    if kind == MODE_OFF or lean or effort == "fast" or changed_lines <= 0:
        return False
    if kind == MODE_ON:
        return True
    try:
        min_lines = int(setting(settings, "self_review_min_lines", DEFAULT_MIN_LINES))
    except (TypeError, ValueError):
        min_lines = DEFAULT_MIN_LINES
    return verification_level in REVIEW_LEVELS and changed_lines > min_lines


def diff_line_count(changes: Iterable[tuple[Path, str | None]]) -> int:
    """
    Added + removed SOURCE lines over the turn's changes (original -> current file); unreadable files and test files
    are not counted. Measured 2026-11-23 (lean-9b m01): 62 changed lines, mostly a new test file, made a 9-line fix
    pay a full review round (~40 s) at the end of a turn that then timed out.
    """
    from engine.coding.verification.impact import is_test_file

    total = 0
    for path, original in changes:
        if is_test_file(str(path)):
            continue
        current = read_current(Path(path))
        if current is not None:
            total += changed_line_total(original or "", current)
    return total


def changed_line_total(before: str, after: str) -> int:
    matcher = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines(), autojunk=False)
    return sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal")


def read_current(path: Path) -> str | None:
    """Current text of a changed file ("" when it was deleted; None when it cannot be read now)."""
    try:
        if not path.exists():
            return ""
        if path.stat().st_size > MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.debug("Changed file not read for the self-review: %s", exc)
        return None


def duplicate_helpers(tool_outputs: Iterable[str], limit: int = 6) -> list[str]:
    """`name (path:line)` of the existing helpers the turn's "[Search before writing]" notes pointed at."""
    found: list[str] = []
    for output in tool_outputs:
        if "[Search before writing]" not in (output or ""):
            continue
        for match in DUPLICATE_NOTE.finditer(output):
            for item in match.group(1).split(", "):
                item = item.strip()
                if item and item not in found:
                    found.append(item)
    return found[:limit]


def review_note(diff_text: str, duplicates: list[str] | None = None, truncated: bool = False) -> str:
    about = f" (the search-before-writing notes of this turn found: {', '.join(duplicates)})" if duplicates else ""
    items = "\n".join(f"- {item.format(duplicates=about)}" for item in CHECKLIST)
    cut = "\n[... diff cut]" if truncated else ""
    return ("[Self-review before your final answer] Read the diff of this turn once, as a reviewer would, and check:\n"
            f"{items}\n\nDiff of the turn:\n{diff_text}{cut}\n\n"
            f"Either make the edits now, or answer exactly \"{REVIEWED_ANSWER}\".")


def capped(diff_text: str, budget: int = DIFF_CHARS) -> tuple[str, bool]:
    """(diff cut at a line boundary within the budget, whether it was cut)."""
    if len(diff_text) <= budget:
        return diff_text, False
    return diff_text[:budget].rsplit("\n", 1)[0], True


async def reviewed_reply(loop, text: str, message_id: str) -> str:
    """
    The model's "reviewed, nothing to change" after the self-review note is a reply to CarlEgid, not to the user.
    Live 2026-11-20 (FACE_TAG): it was saved after the real answer as the last message of the turn, so the chat ended
    on it. Here the streamed copy is withdrawn, the saved row (the chat's last) dropped, and the turn ends with the
    answer given before the note. Any other text, or no answer before the note: returned unchanged.
    """
    session = getattr(loop, "assist", None)
    before = getattr(session, "answer_before_review", None)
    if not (before or "").strip() or not REVIEWED_REPLY.match(text or ""):
        return text
    session.answer_before_review = None
    try:
        if getattr(loop._config, "stream_to_user", False):
            from engine.agents.loop.answer_rewrite import withdraw
            await withdraw(loop, message_id)
        drop = getattr(loop._transcript, "drop_last_assistant", None)
        if drop is not None:
            drop(message_id)
    except Exception as exc:                        # the reply stays in the chat: never lose the turn's answer
        logger.warning("Self-review reply not withdrawn: %s", exc)
    loop._last_answer_text = before
    return before
