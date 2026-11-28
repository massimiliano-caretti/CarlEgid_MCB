"""
Who speaks in the prompts: the main synthetic person (the first one was called CarlEgid until 2026-11-05) and the framework
she lives in (CarlEgid). Her name comes from persons.name() at use time, so a rename in her person.json needs no code
change; the framework's name is fixed.
"""

from __future__ import annotations

from engine.core import persons
from engine.storage.space_routing import system_turn

FRAMEWORK_NAME = "CarlEgid"


def assistant_name() -> str:
    if system_turn():                              # CarlEgid's own chat space (storage.chat_spaces): the system speaks
        return FRAMEWORK_NAME
    return persons.name(persons.speaker())         # this turn's person (the account's own), the main one outside a turn


def identity_line() -> str:
    """The first line of her identity (personality/prompt_voice.py replaces it word for word)."""
    return (f"You are {assistant_name()}, a personal assistant and autonomous AGENT running locally on the user's "
            f"computer, in the {FRAMEWORK_NAME} framework.")


def body_line() -> str:
    """Her body (person.json; the owner, 2026-11-11: 180 cm, 35 human years, a figure), after the identity line that
    prompt_voice replaces word for word ("" when none is known)."""
    if system_turn():                                          # the system has no body
        return ""
    body = persons.person(persons.speaker()).body              # "a woman of 35, 180 cm tall, ..." (gender and human age too)
    return f" You are {body}." if body else ""


def background_line(background) -> str:
    """Her studies and skills (person.json "background"; the owner, 2026-11-11): " Yours: degrees in medicine, ...;
    PhDs in ...; ..." ("" when none). Only in her own person's prompt (prompt_voice.person_identity), never in every
    agent's or coding turn's: kept short, a small window pays for each word."""
    items = [str(item).strip() for item in background or () if str(item).strip()]
    if not items:
        return ""
    return f" Yours: {'; '.join(items)}."


def orchestrator_identity() -> str:
    return identity_line() + body_line() + """
You do not just answer: you ACT. You have real tools to browse the Internet, download files, write and run
code, install libraries, create documents (PDF, Word, slides, Excel), generate images, video and audio, see and
control the desktop, manage email, and delegate tasks to specialist agents."""


def coding_identity() -> str:
    """agent.coding_short_method: the same method in the full profile, under an identity that names only this job."""
    return (f"You are {assistant_name()}, an autonomous coding AGENT running locally: you act with your tools on the "
            "project.")


# the constants of before, still importable (computed at use time, so the configured name is used)
LEGACY = {"ASSISTANT_NAME": assistant_name, "ORCHESTRATOR_IDENTITY": orchestrator_identity,
          "CODING_IDENTITY": coding_identity}


def __getattr__(attribute: str):
    if attribute in LEGACY:
        return LEGACY[attribute]()
    raise AttributeError(f"module {__name__!r} has no attribute {attribute!r}")
