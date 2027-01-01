"""
Per-program authorisation of a chat's desktop session (desktop_agent.ask_per_app, DESK chat). Imported with session.py,
on use only, never at start-up.

A chat's desktop session may act in any program (CarlEgid's own windows refused by the gate, the private programs of
privacy.EXCLUDED_APPS refused by chat_desktop.py). With ask_per_app on, the FIRST acting step on a program in the
session shows the owner the trusted card (confirm.py: local owner only, bound to the target, single use, silence
cancels): "allow CarlEgid on <program> for this desktop session?".

  approved     the program is allowed for the rest of the session (its claim released and resumed between turns
               keeps it): no other card for it, the gate's own confirmations still apply
  refused      (or unanswered) the program is refused for the rest of the session without asking again; the step is
               not sent
  merged       a first step the gate confirms anyway (send, delete...) asks ONE card: the step, and the program with it
  not asked    guide and simulation (nothing is sent), launching a program / folder / address (open_*: the program does
               not exist yet; the tool's own permission applies), steps that send nothing
  unidentified a program with no name (the target's app unknown) is asked every time, never remembered: nothing to
               remember it by
A new session (the chip switched off or on, another mode, a stop and the owner's resume, the session's time over)
starts with no program allowed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.core.i18n import mark, msg
from engine.tools.desktop import modes as desktop_modes

LAUNCH_KINDS = frozenset({"open_app", "open_url", "open_folder", "open_file", "mail_draft"})
UNKNOWN = "an unidentified program"
ACTION = "allow CarlEgid on {app} for this desktop session (first step: {step})"
EFFECT = ("CarlEgid may click, type and press keys in {app} until Desktop is turned off, the mode changes or the "
          "session's time is over; risky steps still ask")
MERGED = "the first step in {app}: approving it also allows CarlEgid on {app} for this desktop session"
DENIED = "the owner did not allow CarlEgid on {app} in this desktop session"
FIRST = "the first step of this desktop session in {app}"
TITLE = mark("Allow CarlEgid on {app}?")
WARNING = mark("CarlEgid asks to act in this program for the rest of this desktop session. Allow it only if it is the "
               "program you meant: risky steps will still ask.")


@dataclass
class AppGrants:
    allowed: set[str] = field(default_factory=set)
    denied: set[str] = field(default_factory=set)
    asked: int = 0                                     # cards shown (the measures of docs/DESKTOP_MODE.md)

    def answered(self, program: str, approved: bool, verdict: str) -> None:
        """The owner's answer to a card that asked about this program ("" = unidentified: never remembered). A
        refused merged card (a risky step) refuses the step only, never the program."""
        self.asked += 1
        if not program:
            return
        if approved:
            self.allowed.add(program)
            self.denied.discard(program)
        elif verdict != "confirm":
            self.denied.add(program)


def title(action) -> str:
    """The card's title: the program as its window names it."""
    return msg(TITLE, app=str(getattr(getattr(action, "target", None), "app", "") or "").strip() or UNKNOWN)


def program_of(action) -> str:
    target = getattr(action, "target", None)
    return " ".join(str(getattr(target, "app", "") or "").split()).lower()


def needed(grants: AppGrants | None, action, mode: str) -> str | None:
    """The program this step needs the owner's card for ("" = an unidentified one), or None (no card for it)."""
    if grants is None or not desktop_modes.executes(mode) or not desktop_modes.sends_input(action.kind) \
            or action.kind in LAUNCH_KINDS:
        return None
    program = program_of(action)
    return None if program and program in grants.allowed else program


def card_words(words: dict, program: str | None, verdict: str) -> dict:
    """The card's action / effect / risk / reasons: the gate's own (words), with the program asked about."""
    if program is None:
        return words
    app = program or UNKNOWN
    if verdict == "confirm":
        return {**words, "reasons": (*words["reasons"], MERGED.format(app=app))}
    return {"action": ACTION.format(app=app, step=words["action"]), "effect": EFFECT.format(app=app), "risk": "app",
            "reasons": (FIRST.format(app=app),)}
