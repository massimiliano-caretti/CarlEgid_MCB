"""
A final answer that says a program is not installed, or a tool is not available, is checked against this computer and
CarlEgid's own tools before the turn closes (the owner, 2026-12-19).

Found live: after its retry on qwen3.5:4b, a turn ended with "Blender non installato" and "run_shell non accessibile",
neither checked: Blender is installed (program_paths.which finds it) and run_shell was only not loaded in the turn
(find_tools enables it). The quality reviewer then repeated the first claim as a problem to fix.

  claims(text)        the names an answer says are missing (Italian or English): "<name> non (è) installato",
                      "<name> is not installed", "no <name> installation found" (a program); "<name> non (è)
                      disponibile / accessibile / attivo", "<name> is not available / unavailable" (a program or a
                      tool). The name may be in bold, in backticks or in quotes. A conditional ("se Blender non è
                      installato", "if X is not installed") is not a claim
  facts(loop, text)   of those claims, the false ones with the truth: a tool the turn can call or enable with find_tools
                      (capability_check._usable_tools: the registry, the computer access, plan mode, the project's
                      toolbox), never one whose call the person denied; a program this computer has (program_paths.which
                      of the name, lowercase), only for the install words
  note(loop, text)    the step note that withdraws the answer once and asks for a correct one (final_rewrites.review)
The result check (engine/agents/specialists/result_verifier.py) takes the same facts as objective problems, and drops a
reviewer's problem that repeats a false one.
Cheap: one regular expression over the answer, and nothing else when it finds no claim (no model call). Off with
agent.capability_check (the same family: a capability denied although it is there).
"""

from __future__ import annotations

import re
from typing import Any

# Multilingual model-output data: a name, then the words that say it is missing (Italian and English).
_NAME = r"(?<![\w*`'\"])[*`'\"_]{0,2}(?P<name>[A-Za-z][\w.+-]{1,40}?)[*`'\"_]{0,2}"
_INSTALL = (r"non\s+(?:(?:è|e'|e|risulta|sembra|sono|risultano)\s+)?(?:(?:stat[oaie]|ancora)\s+)?(?:installat[oaie]"
            r"|present[ei])|(?:is|are|was|were)(?:\s+not|n't)\s+(?:yet\s+)?(?:installed|present)|not\s+installed")
_AVAILABLE = (r"non\s+(?:(?:è|e'|e|risulta|sembra|sono|risultano)\s+)?(?:più\s+)?(?:disponibil[ei]|accessibil[ei]"
              r"|attiv[oaie]|caricat[oaie]|abilitat[oaie])|(?:is|are|was|were)(?:\s+not|n't)\s+(?:available|accessible"
              r"|enabled|loaded)|not\s+(?:available|accessible)|(?:is|are)\s+(?:unavailable|missing)")
CLAIM = re.compile(rf"{_NAME}\s*[:\-–—]?\s*(?:(?P<install>{_INSTALL})|(?P<available>{_AVAILABLE}))"
                   rf"|\bno\s+{_NAME.replace('name', 'program')}\s+install(?:ation)?\s+(?:was\s+)?found", re.IGNORECASE)
# The words without which there is no claim: most answers stop at this search (no claim, nothing else run)
HINT = re.compile(r"install|disponibil|accessibil|availab|attiv|caricat|abilitat|enabled|loaded|missing|present",
                  re.IGNORECASE)
CONDITIONAL = re.compile(r"\b(?:se|qualora|nel caso (?:in )?cui|if|in case|whether|unless)\s+(?:\S+\s+){0,3}$",
                         re.IGNORECASE)
NOTE = ("[System note] Your answer says something false about this computer, checked now: {facts}. Write the final "
        "answer again: say what is really there and, if the task still needs it, use it (a tool not loaded in this "
        "turn is enabled with find_tools).")
DENIED = re.compile(r"DENIED|denied by the user|negat[oa] dall'utente", re.IGNORECASE)
GENERIC = frozenset({"it", "this", "that", "which", "what", "there", "here", "esso", "questo", "quello", "che", "non",
                     "file", "tool", "program", "programma", "strumento", "comando", "command", "servizio", "service"})


# --------------------------------------------------------------------------- #
# The claims and the facts
# --------------------------------------------------------------------------- #

def claims(text: str) -> list[tuple[str, bool]]:
    """(name, install word) of each absence the answer states, in order, each name once."""
    found: dict[str, bool] = {}
    clean = (text or "").replace("’", "'")
    if not HINT.search(clean):
        return []
    for match in CLAIM.finditer(clean):
        name = match.group("name") or match.group("program") or ""
        if not name or name.lower() in GENERIC or CONDITIONAL.search(clean[max(0, match.start() - 40):match.start()]):
            continue
        install = bool(match.group("program") or match.group("install"))
        found[name] = found.get(name, False) or install
    return list(found.items())


def _tool_fact(loop: Any, name: str) -> str:
    """The truth about a tool said to be unavailable ("" when the claim may be right or it is no tool)."""
    from engine.agents.loop.capability_check import _usable_tools
    from engine.agents.loop.live_data_check import failures

    if any(tool == name and DENIED.search(error) for tool, error in failures(loop)):
        return ""                                     # the person denied it: "not accessible" is the truth
    offered, enableable = _usable_tools(loop, [name])
    if name in offered:
        return f"{name} is a tool of this turn: call it"
    if name in enableable:
        return f'{name} is a CarlEgid tool this turn can use: enable it first with find_tools (query "{name}")'
    return ""


def _program_fact(name: str) -> str:
    """The truth about a program said to be missing ("" when it really is not found)."""
    from engine.core.platform.program_paths import which

    found = which(name) or which(name.lower())
    return f"{name} is installed on this computer ({found})" if found else ""


def facts(loop: Any, text: str) -> list[str]:
    """The false absences of the answer, each with what is true ([] when none, or the check is off)."""
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    if not getattr(agent, "capability_check", True):
        return []
    found = claims(text)
    if not found:
        return []
    truths = []
    for name, install in found:
        truth = _tool_fact(loop, name) or (_program_fact(name) if install else "")
        if truth:
            truths.append(truth)
    return truths


def note(loop: Any, text: str) -> str:
    """The rewrite note of an answer that states a false absence ("" when there is none)."""
    truths = facts(loop, text)
    return NOTE.format(facts="; ".join(truths)) if truths else ""


__all__ = ["CLAIM", "claims", "facts", "note"]
