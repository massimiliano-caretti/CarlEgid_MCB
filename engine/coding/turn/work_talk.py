"""
Talk about the person's own work, in a chat with a synthetic person: a conversation, never a coding task.

Live 2026-11-22: in the owner's chat with his main person, a message that only told her what he was busy with (first
person, present tense, "I am solving some problems with local AI for coding with LoRA...") had the strong code word
"coding", so the keyword rules (task_detection.is_coding_request) made it a coding task: normal effort "code_change",
complex-task mode, the coding prompt and the code tools, no self note. She opened the answer with a greeting, listed
the chat's workspace three times, tried to read a log (the owner denied it) and the result check of the complex task
sent a second reply to the same message.

In a person's chat (the self takes part in the turn) a message is WORK TALK, and so not a coding request, when it:
  - tells what the speaker is doing or did (a first-person statement: "sto lavorando", "ho passato la giornata",
    "sono impegnato / impegnata", "I'm working on", "I spent the day"), and
  - asks nothing of her: no question mark, no request to act or to help ("puoi", "aiutami", "guarda", "correggi",
    "can you", "help me", "please", "fix"...), no wish for her to do something ("vorrei che", "I want you to"), and
  - carries nothing concrete to work on: no code block, traceback, source file, inline code or path.
Anything else keeps the keyword rules exactly as before (a request stays a coding request). Pure text, no model.
Patterns are multilingual user-input data (Italian and English, keep both when editing), matched on lower-cased text.
"""

from __future__ import annotations

import re

from engine.coding.turn.task_detection import INLINE_CODE, SOURCE_FILE, TRACEBACK, is_coding_request

# The speaker tells what they are doing / did (first person; masculine and feminine forms both)
FIRST_PERSON_ACTIVITY = re.compile(
    r"\b(?:sto|stavo|stiamo|stavamo|mi sto|mi stavo|ci sto|sono (?:ancora |sempre |tutto il giorno )?"
    r"(?:a|al|in|dietro|alle prese|impegnat[oa]|occupat[oa]|concentrat[oa])|ero (?:a|al|impegnat[oa]|alle prese)|"
    r"ho (?:passato|trascorso|lavorato|finito|iniziato|cominciato|risolto|provato|perso)|abbiamo (?:lavorato|passato)|"
    r"lavoro (?:a|su|ancora|sempre|da)|oggi (?:ho|sono|lavoro)|"
    r"i'?m|i am|i was|we'?re|we are|i'?ve been|i have been|i spent|i worked|i'?ve worked|i work on|"
    r"i'?m still|i finished|i started|i solved|today i)\b",
    re.IGNORECASE)
# A request to her: a question, help, an action asked of her, a wish that she does something
REQUEST = re.compile(
    r"\?|\b(?:puoi|potresti|riesci|riusciresti|sapresti|sai (?:come|dirmi|se)|mi (?:aiuti|dai una mano|spieghi|dici|"
    r"mostri|scrivi|fai|guardi|controlli)|aiuta(?:mi|rmi|ci)|dammi|dimmi|fammi|mostrami|spiegami|scrivimi|"
    r"vorrei che|voglio che|ti chiedo|ti va di|per favore|per piacere|perfavore|"
    r"guarda|controlla|leggi|apri|esegui|lancia|correggi|sistemalo|sistemala|sistema il|sistema la|scrivi|crea|"
    r"genera|implementa|aggiungi|modifica|cambia|prova a|cerca|trova|analizza|verifica|fai (?:un|una|il|la|lo)|"
    r"can you|could you|would you|will you|please|help me|show me|tell me|explain|look at|check|read|open|run|"
    r"fix|write|create|generate|implement|add|change|try to|search|find|analy[sz]e|i want you|i'?d like you|"
    r"i need you|let'?s)\b",
    re.IGNORECASE)
# A path on disk (a date such as 22/11/2026 is not one)
PATH = re.compile(r"(?<![\w/])(?:\.{1,2}/|~/|/home/|/usr/|/etc/|[a-z]:\\)[\w./\\-]+|\b[\w.-]+/[\w.-]+/[\w./-]+",
                  re.IGNORECASE)


def concrete_code(text: str) -> bool:
    """Something to work on in the message itself: a code block, a traceback, a source file, inline code, a path."""
    return bool("```" in text or TRACEBACK.search(text) or SOURCE_FILE.search(text) or INLINE_CODE.search(text)
                or PATH.search(text))


def is_work_talk(text: str) -> bool:
    """The message tells the speaker's own work and asks nothing of her (see the module docstring)."""
    text = str(text or "")
    if not text.strip() or concrete_code(text) or REQUEST.search(text):
        return False
    return bool(FIRST_PERSON_ACTIVITY.search(text))


def coding_request(text: str, project_open: bool = False, person: bool = False) -> bool:
    """task_detection.is_coding_request, except work talk in a person's chat with no code folder open (a talk)."""
    if person and not project_open and is_work_talk(text):
        return False
    return is_coding_request(text, project_open=project_open)


__all__ = ["FIRST_PERSON_ACTIVITY", "REQUEST", "concrete_code", "is_work_talk", "coding_request"]
