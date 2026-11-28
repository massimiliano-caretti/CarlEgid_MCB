"""
A request to make something BY WRITING A PROGRAM, in any chat: "voglio un'immagine di una montagna innevata,
costruiscila scrivendola in python", "draw a snowy mountain using Python", "用Python画一座雪山".

Live 2026-11-25 (a person's chat): that message had one ambiguous code word ("python") and asked for an image, so the
keyword rules (task_detection.is_coding_request) made it no coding request and the media rules a picture request. The
turn ran with thinking off, the whole personal history (157 messages, 34k prompt tokens) and the plain-talk length
rule; one run_python later the answer showed a white canvas of overlapping sand-coloured triangles, never looked at.

A program request is NOT a coding turn: the prompt, the tools and the self note stay those of the chat. Only what makes
a program well follows it, each part behind its own switch: the coding thinking policy (adaptive_thinking.think_mode,
agent.program_request_thinking), a compact history (runs/compact_history.py, agent.program_request_compact_context),
the plain-talk rules leaving its content alone (agent.program_request_free_content) and the visual check of the images
its scripts make (loop/visual_check.py, agent.visual_check).

  is_program_request(text, person=False)   a coding request (the keyword rules), or a MEANS phrase: the result made in
                                           or with a programming language, or with code / a program / a script, in
                                           the nine interface languages; work talk in a person's chat is never one
                                           (work_talk.is_work_talk: "today I programmed in python all day")

Patterns are multilingual user-input data (it, en, fr, es, de, pt, ru, zh, ja: keep all when editing), matched
case-insensitively. Pure text, no model. Languages that are also everyday words in an "in X" phrase (Java the island,
Ruby, Rust, Julia, Processing, a pillow, a turtle) are left out of LANGUAGES on purpose.
"""

from __future__ import annotations

import re

from engine.coding.turn.task_detection import FALSE_FRIENDS, is_coding_request

# --------------------------------------------------------------------------- #
# The words: programming languages and libraries, and the code nouns
# --------------------------------------------------------------------------- #

LANGUAGES = (r"(?:python|python3|pyhton|питон\w*|javascript|typescript|kotlin|golang|php|perl|matlab|c\+\+|c#|html5?|"
             r"css|svg|bash|powershell|p5\.js|three\.js|d3\.js|matplotlib|pygame|numpy|opencv|tikz)")
CODE_NOUNS = (r"(?:codice|code|codes|programma|program|programme|programm|script|skript|scripts|código|codigo|"
              r"programa|kod|кода?|программ\w*|скрипт\w*)")
ARTICLE = r"(?:(?:il|lo|la|un|uno|una|del|dello|della|a|an|the|some|du|le|el|o|um|uma|einem|einen|ein|dem|etwas)\s+)?"

# --------------------------------------------------------------------------- #
# The MEANS phrases, per language family
# --------------------------------------------------------------------------- #

_LANGUAGE = rf"(?<![\w+#.]){LANGUAGES}(?![\w+#])"
MEANS = re.compile(
    # "in / with / using / via <language>": it, en, fr, es, pt, de, ru
    rf"\b(?:in|con|usando|utilizzando|tramite|via|with|using|through|en|avec|en\s+utilisant|mediante|utilizando|em|"
    rf"com|mit|per|на|с\s+помощью|используя)\s+(?:(?:il|the|le|el|o|dem)\s+)?(?:(?:linguaggio|language|langage|"
    rf"lenguaje|linguagem|sprache)\s+)?{_LANGUAGE}|"
    # "with code / a program / a script"
    rf"\b(?:con|with|using|avec|mit|com|by|via|tramite|usando|mediante|с\s+помощью)\s+{ARTICLE}{CODE_NOUNS}\b|"
    # writing it: "scrivendola", "by writing code", "en écrivant du code", "escribiendo", "escrevendo", "programmando"
    r"\bscrivendo(?:l[aoei]|ne)?\b|\b(?:programmando|codificando|programando|escribiendo|escrevendo)\b|"
    r"\bby\s+(?:writing|coding|programming)\b|\bprogrammatically\b|\ben\s+(?:écrivant|codant|programmant)\b|"
    r"\bindem\s+du\b[^.?!]{0,40}\b(?:schreibst|programmierst)\b|\bнаписав\s+(?:код|программу|скрипт)|"
    # "write a program / a script / code that ...": fr, es, pt, de, ru (it and en: task_detection's strong words)
    r"\b(?:écri[sv]\w*|escrib\w*|escrev\w*|schreib\w*|напиши\w*)\s+(?:(?:un|une|du|el|um|o|ein|einen|das|den)\s+)?"
    r"(?:programme|script|code|programa|código|codigo|programm|skript|код|программу|скрипт)\b",
    re.IGNORECASE)
# Chinese and Japanese: no word boundaries
MEANS_CJK = re.compile(
    rf"用\s*(?:{LANGUAGES}|代码|程序|脚本)|(?:写|编写)(?:一个|个|一段|段)?(?:代码|程序|脚本)|编程|"
    rf"(?:{LANGUAGES}|パイソン|コード|プログラム|スクリプト)\s*(?:で|を使って|を使い)|(?:コード|プログラム|スクリプト)を(?:書|か)",
    re.IGNORECASE)


def has_means(text: str) -> bool:
    """The message says the result is made by code (a MEANS phrase), false friends ("codice fiscale") removed."""
    cleaned = FALSE_FRIENDS.sub(" ", str(text or ""))
    return bool(MEANS.search(cleaned) or MEANS_CJK.search(cleaned))


def is_program_request(text: str, person: bool = False) -> bool:
    """A coding request or a MEANS phrase; in a person's chat (`person`) never her friend's own work talk."""
    text = str(text or "")
    if not text.strip():
        return False
    if person:
        from engine.coding.turn.work_talk import is_work_talk
        if is_work_talk(text):
            return False
    return has_means(text) or is_coding_request(text)


__all__ = ["LANGUAGES", "CODE_NOUNS", "MEANS", "MEANS_CJK", "has_means", "is_program_request"]
