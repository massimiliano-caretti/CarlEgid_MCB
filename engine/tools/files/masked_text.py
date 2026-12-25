"""
The secret mask in the text an edit tool receives.

Every tool result shows a secret as "[secret masked: ******** [13 chars]]" (verification/loop_hooks.mask_tool_output).
A model that edits the line it read sends the mask back: old_text can never match the file, and the miss shows two
lines that look identical (v2/14, 2026-12-23: a test's own password, two refused edits in a row and two reads). A mask
in new_text was worse: it was written over the secret.

  unmask(content, old, new)   the mask of old_text stands for the value the file has there, of exactly the length the
                              mask states, when old_text then names one place only; the same mask in new_text gives
                              that value back to the file. A mask without a length (a private key) is left alone: a
                              guess would replace a part of the value and leave the rest in the file
  problem(text, original)     why a text that still holds a mask cannot be written (None = nothing to say)

The value goes from the file to the same file: it is never shown (the result of the edit is masked again).
"""

from __future__ import annotations

import re

MASK = re.compile(r"\[secret masked: [^\n]*?\[\d+ chars?\]\]|\[secret masked: [^\]\n]*\]")
LENGTH = re.compile(r"\[(\d+) chars?\]\]$")
REFUSAL = ("the text contains \"[secret masked: ...]\", which only hides a value in what you read: it is not the file's "
           "text and is never written. Leave that line out of the edit, or read the value from an environment variable.")


def unmask(content: str, old_text: str, new_text: str) -> tuple[str, str]:
    """(old_text, new_text) with the file's own values in place of the masks; unchanged when the place is not unique."""
    masks = MASK.findall(old_text)
    if not masks or old_text in content:
        return old_text, new_text
    lengths = [LENGTH.search(mask) for mask in masks]
    if not all(lengths):
        return old_text, new_text
    parts = [re.escape(part) for part in MASK.split(old_text)]
    pattern = parts[0] + "".join(f"([^\\n]{{{length.group(1)}}}){part}" for length, part in zip(lengths, parts[1:]))
    if not parts[-1]:                                     # nothing after the value: it must end there
        pattern += r"(?!\w)"
    found = list(re.finditer(pattern, content))
    if len(found) != 1:
        return old_text, new_text
    values: dict[str, list[str]] = {}
    for mask, value in zip(masks, found[0].groups()):
        values.setdefault(mask, []).append(value)

    def value_of(match: re.Match) -> str:
        known = values.get(match.group(0)) or []
        if len(known) > 1:                                # the same mask for several values: given back in their order
            return known.pop(0)
        return known[0] if known else match.group(0)
    return found[0].group(0), MASK.sub(value_of, new_text)


def problem(text: str, original: str | None = None) -> str | None:
    """The refusal for a text that would write a mask the file did not already have."""
    return REFUSAL if MASK.search(text or "") and not MASK.search(original or "") else None


__all__ = ["MASK", "REFUSAL", "problem", "unmask"]
