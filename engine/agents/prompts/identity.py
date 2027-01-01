"""
Who speaks in the prompts: the Entity, CarlEgid, with no body and no studies of its own (engine/core/persons.py).
"""

from __future__ import annotations

FRAMEWORK_NAME = "CarlEgid"


def assistant_name() -> str:
    return FRAMEWORK_NAME


def identity_line() -> str:
    """The first line of the identity."""
    return (f"You are {assistant_name()}, a personal assistant and autonomous AGENT running locally on the user's "
            f"computer, in the {FRAMEWORK_NAME} framework.")


def orchestrator_identity() -> str:
    return identity_line() + """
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
