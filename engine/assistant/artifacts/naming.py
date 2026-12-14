"""
The name the user sees for an artifact (the owner, 2026-12-14; the interface's interface/js/components/artifact_noun.js).

A page, a React app, a dashboard, a deck, a quiz, an infographic, a sheet, a whiteboard, a list, a voice or a design is
an "AppliCE" ("Applicazione di CarlEgid"): a proper name written always and only "AppliCE", the same in the singular and
the plural and in every language, never adapted or inflected (Italian: un'AppliCE, l'AppliCE, le AppliCE; English: an
AppliCE, two AppliCE). The static kinds keep their own name: document, mermaid (diagram), code, svg (SVG image). The
place that lists them all is the "Showcase" ("Vetrina"). Code names, routes, settings and the database keep the word
"artifact": only the words shown to the user (and the ones the model is asked to use with the user) change.

    noun_group(kind)          "applice" | "document" | "diagram" | "code" | "svg"
    made_line(kind, title)    'I made the AppliCE "…".' / 'I made the document "…".' ... (msg(), translated when shown)
    updated_line(kind, title) the same for a new version
    reply_wording(kind)       the model-facing line on how to name it to the user (artifact_publish's result)
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import Localizable, msg

STATIC = {"document": "document", "mermaid": "diagram", "code": "code", "svg": "svg"}
GROUPS = ("applice", "document", "diagram", "code", "svg")

# What the model is told to call it when it speaks to the user (model-facing, plain English, never translated):
# after a publish (artifact_publish's result), per group
REPLY_WORDING = {
    "applice": ("To the user it is an \"AppliCE\" (short for \"Applicazione di CarlEgid\"; a proper name written exactly "
                "\"AppliCE\", with capital A, C and E, the same in the singular and the plural and in every language: "
                "Italian \"un'AppliCE\", \"l'AppliCE\", plural \"le AppliCE\"; English \"an AppliCE\", plural "
                "\"two AppliCE\"; never adapted, inflected or written another way), never an \"artifact\"."),
    "document": "To the user it is a document (in their language), never an \"artifact\" or an \"AppliCE\".",
    "diagram": "To the user it is a diagram (in their language), never an \"artifact\" or an \"AppliCE\".",
    "code": "To the user it is code (in their language), never an \"artifact\" or an \"AppliCE\".",
    "svg": "To the user it is an SVG image (in their language), never an \"artifact\" or an \"AppliCE\".",
}
SHOWCASE = "the Showcase (Italian \"Vetrina\")"


def noun_group(kind: Any) -> str:
    """The group of a kind name (or a record with "kind"): every kind not static is an AppliCE."""
    name = kind.get("kind") if isinstance(kind, dict) else kind
    return STATIC.get(str(name or ""), "applice")


def reply_wording(kind: Any) -> str:
    """The model-facing line on how to name this object to the user."""
    return REPLY_WORDING[noun_group(kind)]


def made_line(kind: Any, title: str) -> Localizable:
    """The line added under an answer when CarlEgid made the object itself (answer_fallback.py)."""
    group = noun_group(kind)
    if group == "document":
        return msg("I made the document \"{title}\".", title=title)
    if group == "diagram":
        return msg("I made the diagram \"{title}\".", title=title)
    if group == "code":
        return msg("I wrote the code \"{title}\".", title=title)
    if group == "svg":
        return msg("I made the SVG image \"{title}\".", title=title)
    return msg("I made the AppliCE \"{title}\".", title=title)


def updated_line(kind: Any, title: str) -> Localizable:
    """The line added under an answer when CarlEgid published the change itself (edit_fallback.py)."""
    group = noun_group(kind)
    if group == "document":
        return msg("I updated the document \"{title}\".", title=title)
    if group == "diagram":
        return msg("I updated the diagram \"{title}\".", title=title)
    if group == "code":
        return msg("I updated the code \"{title}\".", title=title)
    if group == "svg":
        return msg("I updated the SVG image \"{title}\".", title=title)
    return msg("I updated the AppliCE \"{title}\".", title=title)
