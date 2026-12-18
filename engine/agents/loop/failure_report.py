"""
A chat turn that ends on a failed tool says so (agent.verified_results).

Found live 2026-10-20 (#9513): create_document failed on a missing `markdown`, the next answer had no
text, the turn ended with the PDF promised in the step before and never made; nobody was told. Since 10-17, 4 turns
ended on a failed tool with no text at all.

  open failures   the last calls of the turn that failed, and a write-type tool (WRITE_TOOLS) whose last call failed
                  even if others ran after it; a permission the person denied or a Stop is no failure to report
  named           the answer has a word of failure (TOLD) or the tool's name; a call whose receipt failed (SG-2,
                  receipt_check.py) stays open like a write, and an answer that still tells it as done is not named
  once            not named: the answer is withdrawn and one note asks for it (final_rewrites.review)
  closing         still not named, or still empty: the code adds one line with the tool and its error (closing)
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.loop.live_data_check import failures
from engine.core.i18n import localized, mark, msg

WRITE_TOOLS = frozenset({"write_file", "create_document", "generate_image", "generate_music", "download_file"})
NOT_FAILURES = re.compile(r"the user DENIED|interrupted by")
ERROR_CHARS = 120
# Multilingual model-output data
TOLD = re.compile(r"non (?:sono|è stato|ho potuto|riesco|posso|ha funzionato)|errore|fallit|impossibile|purtroppo|"
                  r"mi dispiace|problema|non riuscit|"
                  r"\b(?:failed|fails?|error|could not|couldn't|cannot|can't|unable|sorry|problem|did not work)\b|"
                  r"erreur|échou|impossible|fehler|fehlgeschlagen|nicht möglich|falló|fallo|no pude|falhou|erro\b",
                  re.IGNORECASE)
NOTE = ("[System note] A tool failed and your answer does not say it: {failures}. Write the final answer now: tell the "
        "person plainly what failed and what was not done, and give only what really worked.")
CLOSING = mark("Note: {tool} failed ({error}), so that step was not done.")


def open_failures(loop: Any) -> list[tuple[str, str]]:
    """(tool, error) the final answer must account for (module docstring)."""
    config = getattr(loop, "_config", None)
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if (getattr(config, "coding", False) or not getattr(config, "stream_to_user", False)
            or getattr(agent, "verified_results", True) is not True):
        return []
    log = list(getattr(loop, "tool_log", None) or [])
    outcome: dict[str, bool] = {}
    for name, ok in log:
        outcome[name] = ok
    trailing = 0
    for _, ok in reversed(log):
        if ok:
            break
        trailing += 1
    tail = {name for name, _ in log[len(log) - trailing:]}
    from engine.agents.loop.receipt_check import failed_tools
    lasting = WRITE_TOOLS | failed_tools(loop)                # a failed receipt (SG-2) stays open like a failed write
    wanted = tail | {name for name, ok in outcome.items() if not ok and name in lasting}
    errors = {name: error for name, error in failures(loop)}                # the last error of each tool
    return [(name, errors[name]) for name in errors if name in wanted and not NOT_FAILURES.search(errors[name])]


def named(text: str, failed: list[tuple[str, str]]) -> bool:
    return bool(TOLD.search(text or "")) or any(name in (text or "") for name, _ in failed)


def untold(loop: Any, text: str, failed: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Of `failed`, those the answer does not tell, or whose failed receipt it still tells as done (receipt_check)."""
    from engine.agents.loop.receipt_check import claimed, told
    if not failed or not (named(text, failed) or told(loop, text, failed)):
        return failed
    return claimed(loop, text, failed)


def unreported(loop: Any, text: str) -> list[tuple[str, str]]:
    return untold(loop, text, open_failures(loop))


def note_items(failed: list[tuple[str, str]]) -> str:
    return "; ".join(f"{name}: {error[:ERROR_CHARS]}" for name, error in failed)


def note(failed: list[tuple[str, str]]) -> str:
    return NOTE.format(failures=note_items(failed))


def closing(loop: Any, text: str, failed: list[tuple[str, str]]) -> str:
    """The answer with the one line that names the failure."""
    name, error = failed[-1]
    line = localized(msg(CLOSING, tool=name, error=error[:ERROR_CHARS]), getattr(getattr(loop, "_ctx", None), "language", "") or "")
    return f"{text.rstrip()}\n\n{line}" if (text or "").strip() else str(line)


__all__ = ["CLOSING", "WRITE_TOOLS", "closing", "named", "note", "note_items", "open_failures", "unreported", "untold"]
