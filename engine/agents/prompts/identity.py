"""
Who speaks in the prompts: the Entity, CarlEgid, with no body and no studies of its own. Only with
storage.legacy_persons on (the rollback) the name, body and studies of the turn's legacy profile, read from
engine/core/persons.py at use time.
"""

from __future__ import annotations

from engine.core import persons

FRAMEWORK_NAME = "CarlEgid"


def assistant_name() -> str:
    if not persons.legacy():
        return FRAMEWORK_NAME
    return persons.name(persons.speaker())         # this turn's person (the account's own), the main one outside a turn


def identity_line() -> str:
    """The first line of her identity (personality/prompt_voice.py replaces it word for word)."""
    return (f"You are {assistant_name()}, a personal assistant and autonomous AGENT running locally on the user's "
            f"computer, in the {FRAMEWORK_NAME} framework.")


def body_line() -> str:
    """The legacy profile's body (person.json), after the identity line ("" for the Entity, which has none)."""
    if not persons.legacy():
        return ""
    body = persons.person(persons.speaker()).body              # her gender, human age and looks, as her card says
    return f" You are {body}." if body else ""


def background_line(background) -> str:
    """The legacy profile's studies and skills (person.json "background"): " Yours: ...; ..." ("" for the Entity, and
    when none). Kept short: a small window pays for each word."""
    items = [str(item).strip() for item in background or () if str(item).strip()]
    if not items or not persons.legacy():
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
