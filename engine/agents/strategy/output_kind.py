"""
What a chat turn's answer mostly writes (INF-6): EDIT, QUOTE or CHAT (engine/llm/context/request_kind.py), so the
llama-server backend runs prompt-lookup n-gram speculation only where the answer repeats its prompt.

Deterministic, from facts the preparation already decided, never a model call:
  EDIT   a coding turn that may edit (not a read-only plan turn), or a follow-up of a program task (the program is
         written again with changes: most of it repeats the previous one)
  QUOTE  the message asks to rewrite, correct, translate, summarise or quote a text it gives: a rewriting verb of
         the interface languages AND a long message (QUOTE_MIN_CHARS) or an attached file
  CHAT   everything else (a new program, a question, free talk: little of the prompt is repeated)
Only computed with llamacpp.speculation_per_turn on (prepare.py); off, nothing is read or set.
"""

from __future__ import annotations

import re

from engine.llm.context.request_kind import CHAT, EDIT, QUOTE

QUOTE_MIN_CHARS = 600                 # about 150 tokens of given text: below it there is little to copy
REWRITE = re.compile(
    r"riscriv|correggi|corregg|rivedi|traduci|traduzion|riassum|sintetizz|parafras|cita\b|citando|"
    r"rewrite|re-write|rephrase|proofread|correct\b|fix the (?:text|grammar|typos)|translat|summari[sz]|paraphras|"
    r"\bquote\b|"
    r"réécri|reformul|corrige|tradui|résum|"
    r"reescrib|corrig|traduc|resum|"
    r"reescrev|traduz|"
    r"umschreib|korrigier|übersetz|zusammenfass|"
    r"перепиш|исправ|перевед|кратко изложи|"
    r"改写|修改|翻译|总结|摘要|引用|"
    r"書き直|添削|翻訳|要約|引用",
    re.IGNORECASE)


def of_turn(*, coding: bool, plan: bool, program_follow_up: bool, user_text: str, attached: bool) -> str:
    """The kind of the turn's answer (see the module docstring)."""
    if (coding and not plan) or program_follow_up:
        return EDIT
    text = user_text or ""
    if REWRITE.search(text) and (len(text) >= QUOTE_MIN_CHARS or attached):
        return QUOTE
    return CHAT
