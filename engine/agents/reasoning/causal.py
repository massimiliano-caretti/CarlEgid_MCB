"""
Causal hypotheses and the most informative question (RSN-6, switch reasoning.causal_hypotheses, OFF).

In an investigation notebook (engine/agents/modes/investigation.py) a hypothesis is free text with a prediction. With
the switch on, a hypothesis written as a cause and an effect ("X causes Y via Z", "Y because of X", "X -> Y", and the
Italian forms) is split into cause / effect / mechanism and kept in its entry; nothing is asked of the model and the
tool's schema is unchanged (the same text field).

The open hypotheses are treated as alternatives (one of them holds). Each one predicts some statements: its
prediction (an observation), its cause being present, its mechanism at work. A yes/no question about a statement
removes, on "yes", every hypothesis that does not predict it and, on "no", every one that does. The single question
chosen is the one whose WORSE answer still removes the most hypotheses (then the larger product of the two removals,
then an observation before a cause before a mechanism, then the notebook's order); a question that one answer leaves
without effect is never chosen. The observation that tells a hypothesis apart is the first of its statements no other
open hypothesis predicts. Deterministic, no model call, no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

SAME_STATEMENT = 0.5                    # word overlap (Jaccard) for two statements to be the same observation
KINDS = ("prediction", "cause", "mechanism")
_END = r"(?:\s*[.;]\s*)?$"
_MECHANISM = r"(?:\s*,?\s+(?:because|via|through|by way of|since|perché|tramite|attraverso|mediante)\s+(?P<mechanism>.+?))?"
_FORWARD = re.compile(r"^(?P<cause>.+?)\s+(?:causes|leads to|results in|triggers|produces|breaks|makes|causa|provoca|"
                      r"porta a|fa sì che|rompe|produce)\s+(?P<effect>.+?)" + _MECHANISM + _END, re.I)
_BACKWARD = re.compile(r"^(?P<effect>.+?)\s+(?:because of|because|due to|is caused by|are caused by|a causa di|"
                       r"perché|è causat[oa] da|sono causat[ie] da|dipende da)\s+(?P<cause>.+?)"
                       r"(?:\s*,?\s+(?:via|through|by way of|tramite|attraverso|mediante)\s+(?P<mechanism>.+?))?" + _END,
                       re.I)
_ARROW = re.compile(r"^(?P<cause>.+?)\s*(?:->|→|=>)\s*(?P<effect>.+?)"
                    r"(?:\s*\((?:via|through|tramite|attraverso)\s+(?P<mechanism>[^)]+)\))?" + _END, re.I)


@dataclass(frozen=True)
class Question:
    statement: str
    kind: str                           # prediction | cause | mechanism
    keeps_on_yes: tuple[str, ...]       # the hypotheses that predict it
    keeps_on_no: tuple[str, ...]

    def removed(self) -> tuple[int, int]:
        return len(self.keeps_on_no), len(self.keeps_on_yes)      # (removed by yes, removed by no)

    def text(self) -> str:
        yes, no = self.removed()
        return (f"Does this hold: {self.statement}? A yes leaves {', '.join(self.keeps_on_yes)} (removes {yes}); "
                f"a no leaves {', '.join(self.keeps_on_no)} (removes {no}).")


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "reasoning", None), "causal_hypotheses", False) is True


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split()).strip(" .;")


def parse(text: str) -> dict[str, str] | None:
    """cause / effect / mechanism ("" when not given) of a hypothesis written as one, else None."""
    text = _clean(text)
    for pattern in (_ARROW, _BACKWARD, _FORWARD):
        found = pattern.match(text)
        if found and _clean(found.group("cause")) and _clean(found.group("effect")):
            return {"cause": _clean(found.group("cause")), "effect": _clean(found.group("effect")),
                    "mechanism": _clean(found.group("mechanism"))}
    return None


def annotate(entry: dict) -> dict:
    """The entry with its causal fields when its text has a causal form (in place; returned)."""
    found = parse(entry.get("text", ""))
    if found:
        entry.update(found)
    return entry


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w{3,}", text.lower()))


def _same(first: str, second: str) -> bool:
    one, two = _words(first), _words(second)
    return bool(one and two) and len(one & two) / len(one | two) >= SAME_STATEMENT


def statements(entry: dict) -> list[tuple[str, str]]:
    """(kind, statement) a hypothesis predicts: its observation, its cause present, its mechanism at work."""
    found = [("prediction", _clean(entry.get("prediction")))]
    if entry.get("cause"):
        found.append(("cause", f"{_clean(entry['cause'])} is present"))
    if entry.get("mechanism"):
        found.append(("mechanism", _clean(entry["mechanism"])))
    return [(kind, text) for kind, text in found if text]


def _predicts(entry: dict, statement: str) -> bool:
    return any(_same(text, statement) for _kind, text in statements(entry))


def best_question(hypotheses: list[dict]) -> Question | None:
    """The one question over the open hypotheses (module docstring); None with fewer than two or none useful."""
    open_ = [entry for entry in hypotheses if entry.get("status", "open") == "open"]
    if len(open_) < 2:
        return None
    seen: set[tuple[str, ...]] = set()
    ranked: list[tuple[tuple, Question]] = []
    for order, (entry, (kind, statement)) in enumerate((entry, item) for entry in open_ for item in statements(entry)):
        yes = tuple(item["id"] for item in open_ if _predicts(item, statement))
        no = tuple(item["id"] for item in open_ if item["id"] not in yes)
        if not yes or not no or yes in seen:
            continue
        seen.add(yes)
        question = Question(statement, kind, yes, no)
        removed = question.removed()
        ranked.append(((-min(removed), -removed[0] * removed[1], KINDS.index(kind), order), question))
    return min(ranked, key=lambda pair: pair[0])[1] if ranked else None


def tells_apart(hypotheses: list[dict]) -> dict[str, str]:
    """For each open hypothesis, the first statement of its own that no other open one predicts."""
    open_ = [entry for entry in hypotheses if entry.get("status", "open") == "open"]
    found: dict[str, str] = {}
    for entry in open_:
        others = [item for item in open_ if item is not entry]
        own = next((text for _kind, text in statements(entry) if not any(_predicts(item, text) for item in others)),
                   "")
        if own:
            found[entry["id"]] = own
    return found


def line(entry: dict, apart: dict[str, str]) -> str:
    """The open hypothesis' line of the notebook's summary, with its causal parts and the observation."""
    head = f"Open {entry['id']}: {entry['text']} -> predicts {entry['prediction']}"
    if entry.get("cause"):
        head += (f" [cause: {entry['cause']}; effect: {entry['effect']}"
                 + (f"; mechanism: {entry['mechanism']}" if entry.get("mechanism") else "") + "]")
    if entry["id"] in apart:
        head += f" [tells it apart: {apart[entry['id']]}]"
    return head


def next_step(hypotheses: list[dict]) -> tuple[str, str] | None:
    """The notebook's next step when one question separates the open hypotheses (None: the usual order)."""
    question = best_question(hypotheses)
    if question is None:
        return None
    return (f"ask:{'+'.join(question.keeps_on_yes)}",
            "Before testing the open hypotheses one by one, settle the one question that removes the most: "
            f"{question.text()} Observe it yourself if you can (a log, a read-only command); otherwise ask the owner "
            "exactly this one question (ask_user). Then resolve the hypotheses it rules out.")
