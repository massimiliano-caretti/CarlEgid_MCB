"""
The verdict of the mandate check (SEC-16a) on the targets of one sensitive call.

A target is COVERED when the user's mandate names it (model.Mandate), the user allowed it in a dialog of this turn, a
fetched address is followed exactly as a tool result wrote it (a link of a page carries nothing of the user's), or,
when the user asks to reply, the address is the sender of a message read in the chat (its From / Reply-To line).

An uncovered target is FLAGGED when the text of a tool result of the chat names it (the instruction may be hidden
there: the newest such result is its source), or when it always needs the user's word (a startup or credential file, a
downloaded program run, a secret sent outward). An uncovered target that no tool result names is the model's own
choice: the permission policies judge it as before.

The corpus is read only when a target is not covered (a callable: the chat's stored tool results are loaded lazily).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Sequence

from engine.security.guards.injection_guard import OPEN_MARK
from engine.security.permissions.mandate.model import CODE, HOST, PATH_READ, PATH_WRITE, RECIPIENT, SECRET, Mandate, Target
from engine.security.permissions.mandate.words import FROM_LINE

Corpus = Sequence[tuple[str, str]]          # (source, lowercased text) of the chat's tool results, newest last
FENCE_SOURCE = re.compile(re.escape(OPEN_MARK.lower()) + r" \(source: ([^)\n]*)\)")
MAX_SOURCE = 120


@dataclass(frozen=True)
class Finding:
    target: Target                          # the target the dialog names
    source: str                             # the tool result it was read in ("" = an always-sensitive target)
    targets: tuple[Target, ...]             # every flagged target of the call (allowed together)

    def public(self) -> dict[str, str]:
        from engine.security.permissions.mandate.targets import secret_shown

        return {"target": secret_shown(self.target), "category": self.target.category, "source": self.source}


# --------------------------------------------------------------------------- #
# Where a target was read
# --------------------------------------------------------------------------- #

def origin(target: Target, corpus: Corpus) -> str:
    """The newest tool result naming the target, as its fence header names it (else the tool's name); "" = none."""
    for label, text in reversed(corpus):
        for form in target.forms:
            at = text.find(form) if form else -1
            if at < 0:
                continue
            fence = text.rfind(OPEN_MARK.lower(), 0, at)
            header = FENCE_SOURCE.match(text, fence) if fence >= 0 else None
            return " ".join((header.group(1) if header else label).split())[:MAX_SOURCE] or label
    return ""


def sender_of_read_message(address: str, corpus: Corpus) -> bool:
    """The address is on a From / Reply-To line of a message read in the chat (the one a reply goes to)."""
    for _, text in corpus:
        at = text.find(address)
        while at >= 0:
            start = text.rfind("\n", 0, at) + 1
            if FROM_LINE.match(text[start:at]):
                return True
            at = text.find(address, at + 1)
    return False


# --------------------------------------------------------------------------- #
# The verdict
# --------------------------------------------------------------------------- #

def covered(mandate: Mandate, target: Target, corpus: Callable[[], Corpus], home: str = "") -> bool:
    if target.key in mandate.approved:
        return True
    if target.kind in (PATH_WRITE, PATH_READ):
        return mandate.covers_path(target.value, home)
    if target.kind == RECIPIENT:
        return mandate.covers_email(target.value) or (mandate.reply and sender_of_read_message(target.value, corpus()))
    if target.kind == SECRET:
        return mandate.covers_text(target.value)
    if target.link and (mandate.covers_text(target.link) or any(target.link.lower() in text for _, text in corpus())):
        return True                                         # a link followed as written (or as the user wrote it)
    if target.kind == CODE and not target.forms:
        from engine.security.action_risk.signals import REMOTE_CODE
        return bool(REMOTE_CODE.search(mandate.text))       # "a downloaded program": the user wrote the pipe himself
    return target.kind in (HOST, CODE) and mandate.covers_host(target.value)


def judge(mandate: Mandate, targets: Sequence[Target], corpus: Callable[[], Corpus], home: str = "") -> Finding | None:
    """The Finding of a call (module docstring), None when every target is covered or the model's own choice."""
    flagged: list[tuple[Target, str]] = []
    for target in targets:
        if covered(mandate, target, corpus, home):
            continue
        source = origin(target, corpus())
        if source or target.always:
            flagged.append((target, source))
    if not flagged:
        return None
    shown, source = next(((t, s) for t, s in flagged if s), flagged[0])
    return Finding(shown, source, tuple(target for target, _ in flagged))
