"""
The native reader's sheet of each other language of the corrections (TODO_LIST R28.5, as R15.13): one Markdown page
per language, docs/review/R28.5-<code>.md, generated from its words module (scripts/dev/correction_review.py writes
them, --check fails on a stale one), so the sheet and the words never part.

  render(code)   the sheet: per correction its rule, its words, what is never caught, its note to the model, its
                 invented sentences (caught -> corrected), a remark, a box to tick and a line for the reader's note
  path(root, code)  where the sheet lives
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.assistant.corrections import languages
from engine.assistant.corrections.languages import phrases
from engine.core.i18n import LANGUAGE_NAMES

# (the rule's key, the cue lists shown, the example kinds shown)
SECTIONS = (
    ("formal_you", ("formal_you",), ("formal_you",)),
    ("illness", ("illness",), ("illness",)),
    ("heat_body", ("heat_body",), ("heat_body",)),
    ("machine_body", ("machine_body",), ("machine_body",)),
    ("ending", ("ending",), ("ending",)),
    ("name_talk", ("name_talk",), ("name_talk",)),
    ("introduced", ("introduced",), ("introduced", "wrong_name")),
    ("denied", ("denied", "charged"), ("unasked",)),
    ("note_reply", ("note_reply",), ("note_reply",)),
    ("attributed", ("attributed", "attributed_after", "attributed_framed"), ("misquote",)),
    ("function", ("function",), ("foreign_line",)),
    ("script", ("script",), ("foreign_line",)),
    ("ask_back", ("ask_back", "asked"), ("deflection",)),
    ("heard_nothing", ("heard_nothing",), ("sense_denial",)),
)
LABEL = {"charged": "her friend's words that charge her (then nothing is caught)",
         "attributed_after": "the content BEFORE them", "attributed_framed": "the content between the words",
         "asked": "a direct request (\"tell me...\")"}


def path(root: Path, code: str) -> Path:
    return Path(root) / "docs" / "review" / f"R28.5-{code}.md"


def _words(source) -> list[str]:
    out = []
    for one in source if isinstance(source, tuple) else (source,):
        if isinstance(one, re.Pattern):
            out.append(f"a pattern, read by its code: `{one.pattern}`")
        elif one:
            out.append(" · ".join(f"`{phrase}`" for phrase in phrases.split(one)))
    return out


def _section(number: int, rule: str, keys: tuple, kinds: tuple, words) -> list[str]:
    cues, remark = getattr(words, "WORDS", {}), getattr(words, "REMARKS", {}).get(rule, "")
    lines = [f"## {number}. {rule}", "", languages.RULES[rule], ""]
    if not any(key in cues for key in keys):
        return lines + [f"Not written. {remark}".strip(), "", "- [ ] agreed that it is not needed",
                        "", "Note:", ""]
    lines.append("- [ ] the words are correct, natural and enough")
    lines.append("")
    for key in keys:
        if key in cues:
            label = LABEL.get(key, "words")
            lines += [f"**{label.capitalize()}**: " + "; ".join(_words(cues[key])), ""]
    excepted = [getattr(words, "EXCEPT", {}).get(key) for key in keys]
    if any(excepted):
        lines += ["**Never caught**: " + "; ".join(part for source in excepted if source for part in _words(source)),
                  ""]
    note = next((getattr(words, "NOTES", {}).get(kind) for kind in kinds if kind in getattr(words, "NOTES", {})), "")
    if note:
        lines += [f"**Its note to the model** (English, with this language's examples): {note}", ""]
    examples = [pair for kind in kinds for pair in getattr(words, "EXAMPLES", {}).get(kind, ())]
    if examples:
        lines += ["| caught | corrected |", "|---|---|"] + [f"| {wrong} | {right} |" for wrong, right in examples]
        lines.append("")
    if remark:
        lines += [f"**Remark**: {remark}", ""]
    return lines + ["Note:", ""]


def render(code: str) -> str:
    words, name = languages.module(code), LANGUAGE_NAMES.get(code, code)
    context = words.CONTEXT
    lines = [f"# R28.5 — the persons' corrections in {name}: the native reader's check", "",
             "Written by me, a lower bound, never yet read by a native speaker. The language stays OFF "
             f"(`personality.correction_languages.{code}: false`) until a native reader has ticked every box below "
             "(TODO_LIST R28.5, as R15.13). Generated from `engine/assistant/corrections/languages/"
             f"{code}.py` by `python scripts/dev/correction_review.py`: write the fixes there, never here.", "",
             "How to read it: each correction gives its words (phrases separated by \"·\"; a final \"*\" = any "
             "ending; {name} = her friend's name), what is never caught, its note to the model and invented "
             "sentences: on the left what is caught, on the right its corrected wording, which passes. Tick the box "
             "when the words are correct, natural and enough; write what is wrong or missing on the \"Note:\" line.",
             "", f"The talk of the examples: two friends, {context['me']} speaking to {context['friend']}, who has "
             f"just said: \"{context['friend_said']}\"", ""]
    shown = [section for section in SECTIONS if section[0] != "formal_you" or "formal_you" in words.WORDS
             or "formal_you" in getattr(words, "REMARKS", {})]
    shown = [section for section in shown if section[0] not in ("function", "script") or section[0] in words.WORDS]
    for number, (rule, keys, kinds) in enumerate(shown, 1):
        lines += _section(number, rule, keys, kinds, words)
    lines += [f"## {len(shown) + 1}. Sentences that must pass", "",
              "- [ ] none of these is caught, and each is natural", ""] + [f"- {sentence}" for sentence in words.KEEP]
    return "\n".join(lines).rstrip() + "\n"


__all__ = ["SECTIONS", "path", "render"]
