"""A tool that takes a job displaces the tools that would do the same job another way (a small local model given
both often picks the wrong one: 2026-12-17, a rendered 3D video went to generate_video and ran out of GPU memory
while create_3d_scene, Blender, was offered too). The rule is general; its entries are data in the words modules
(request_words, scene3d_words, game_engine_words: DISPLACES), each a dict of:

  intent   the request's words for the job (a pattern, matched on the lower-cased request)
  rivals   {tool: the words that keep it}: the tools that step aside, each kept when the request asks for its own way
           in so many words ("" = nothing keeps it)
  takers   the tools that do the job: the rule applies only while one of them is offered in the turn (a setting that
           did not register it leaves the rivals as they were); () = always
  coding   True: the rule applies to coding turns too (default: chat turns only)
  note     one line for the turn note while the rule applies ("" = none): no tool's schema grows

Applied by the selector to its final list (selector.py), the note added by the turn's context phase.
"""

from __future__ import annotations

from typing import Iterable, NamedTuple

from engine.agents.tool_choice.tool_selector import game_engine_words, request_words, scene3d_words
from engine.agents.tool_choice.tool_selector.keywords import compiled


class Displacement(NamedTuple):
    intent: str
    rivals: dict[str, str]
    takers: tuple[str, ...] = ()
    coding: bool = False
    note: str = ""


DISPLACEMENTS: list[Displacement] = [Displacement(**words.DISPLACES)
                                     for words in (request_words, scene3d_words, game_engine_words)]


def _applies(rule: Displacement, lowered: str, offered: set[str], coding: bool) -> bool:
    return ((rule.coding or not coding) and (not rule.takers or any(name in offered for name in rule.takers))
            and compiled(rule.intent).search(lowered) is not None)


def _rules(lowered: str, offered: Iterable[str], coding: bool) -> list[Displacement]:
    names = set(offered)
    return [rule for rule in DISPLACEMENTS if _applies(rule, lowered, names, coding)]


def displaced(lowered: str, offered: Iterable[str], coding: bool = False) -> set[str]:
    """The tools of the offered list that step aside for this request (lowered: the request, lower-cased)."""
    names: set[str] = set()
    for rule in _rules(lowered, offered, coding):
        names |= {name for name, keep in rule.rivals.items() if not (keep and compiled(keep).search(lowered))}
    return names


def without_displaced(tools: list, lowered: str, coding: bool = False) -> list:
    """tools (objects with a .name) without the ones displaced for this request; the same list when none is."""
    out = displaced(lowered, [tool.name for tool in tools], coding)
    return [tool for tool in tools if tool.name not in out] if out else tools


def note(request_text: str, offered: Iterable[str], coding: bool = False) -> str:
    """The notes of the rules that apply to this request and these offered tools, one per line ("" when none)."""
    lowered = (request_text or "").lower()
    offered = list(offered)
    out = displaced(lowered, offered, coding)
    return "\n".join(dict.fromkeys(rule.note for rule in _rules(lowered, offered, coding)
                                   if rule.note and set(rule.rivals) & out))
