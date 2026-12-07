"""
A named method, model or paper presented as real with nothing behind it, and a research question answered without a
search (agent.named_method_check, on since G:001.0391; withdrawn and asked again by final_rewrites.py, at most NOTES
times a turn).

Live 2026-11-18 (a research chat, qwen3.5:9b): asked for "a new GNN architecture that solves the problem every GNN
model has", the answer asked the question back, then offered 'un nuovo approccio chiamato "Equitable GNN"'; asked
if it had searched, it searched "GNN", found nothing about it, and recommended **Equitable GNN** again. The problems
every GNN has are well known (over-smoothing, over-squashing, the 1-WL limit of message passing): a search for the
field's known limitations brings them, a guess does not. The rules (named_methods.py holds the pure part):

  unbacked   a technical name the answer presents as real that no source of the chat, no word of the person and
             (when configured) no page of the offline Wikipedia holds; also a name of its earlier answers that the
             person now asks about ("equitable? non la conoscevo")
  search     with a search tool usable and no search for it yet: search each name EXACTLY as written, then cite what
             was found or say it could not be confirmed
  unverified a search ran (this turn, or earlier in the chat for that name) and still nothing holds the name, and the
             answer does not say so: a search that finds nothing calls for uncertainty, it does not prove the name
             does not exist. Say plainly it could not be verified (it may exist under another name, or be too recent
             or too little known for the sources), present what is said of it as unverified, point to the
             established, confirmed alternatives, and never say it does not exist unless a source says so
  research   the person asks about the known problems / limits / state of the art of a technical field, or for a new
             method of it, and no search ran in the turn: search first, give the established problems and methods
             the sources name, then any idea of its own as such

Without a hit, or with the setting off, nothing changes: the prompts are byte-identical.
"""

from __future__ import annotations

import re
from typing import Any

from engine.agents.loop import named_methods

NOTES = 2                                                 # a search, then the name said unverified
RECENT_MESSAGES = 30
SEARCH_TOOLS = ("web_search", "academic_search", "deep_research", "fetch_webpage", "look_up")
# Multilingual user-input data: a question about the state of research of a field
RESEARCH = re.compile(
    r"\b(?:problem[ai] (?:che affligg\w*|comun[ei]|not[oi]|principal[ei]|apert[oi]|tipic[oi])|"
    r"limit[ei] (?:not[ei] |principal[ei] )?(?:de[il]|d[ei]gli|delle|dei|di)|stato dell'arte|"
    r"nuov[ao] architettur\w*|"
    r"known (?:problems?|limitations?|issues|weaknesses)|open problems?|state of the art|limitations of|"
    r"new architectures?|problems? (?:that )?(?:affects?|all|every|common)\b)",
    re.IGNORECASE)
ENGINE_NOTE = re.compile(r"\s*\[(?:System note|Context provided by the system)")   # the engine's notes: no source
TERM = re.compile(r"(?<![\w-])(?:[A-Z]{2,}[A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)(?![\w-])")

SEARCH_NOTE = (
    "[System note] Your answer presents {names} as existing methods, models or papers, but no source of this chat, "
    "no word of the person and no page of your library names {them}: you may have made {them} up, and the person "
    "relies on this for their research. {fix} Then cite only what the sources hold, or say plainly that you could "
    "not verify it (which is not proof that it does not exist). A name of your own invention is said to be your idea, never presented as an existing "
    "method.")
UNVERIFIED_NOTE = (
    "[System note] No source confirms {names}: the search found nothing about {them}. That leaves {them} unverified; "
    "it does not prove that {names} do{es} not exist. Say plainly that you could not verify {names}: a name may exist "
    "under another wording, or be too recent or too little known for the sources. Present anything you said of {them} "
    "as unverified, never as established fact, and never say that {names} do{es} not exist unless a source says so. "
    "Then point to the established, confirmed alternatives the sources hold (or the well-known methods, named as "
    "such).")
RESEARCH_NOTE = (
    "[System note] The person asks about the state of research on {term}. {fix} Name first the established problems "
    "and methods that the sources give, with their usual names (the ones surveys and textbooks use), then any idea of "
    "your own, said as yours; never present a method you cannot source as an existing one.")
FIX_SEARCH = "Search each one now with {tool}, EXACTLY as written (e.g. \"{example}\"), never a broader query."
FIX_RESEARCH = "Before answering, search it with {tool} (e.g. \"{example}\")."
FIX_NONE = "You cannot search in this turn: say plainly that you are not sure they exist."


def enabled(loop: Any) -> bool:
    """agent.named_method_check on, in a conversation turn at the window (never coding, plan or delegated turns)."""
    from engine.agents.loop.delivery_check import applies

    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "named_method_check", False)) and applies(loop)


def _request(loop: Any) -> str:
    from engine.agents.loop.harness_announced import request_of

    return request_of(loop)


def _messages(loop: Any) -> list[dict]:
    request = getattr(loop, "_last_request", None)
    return [m for m in (request[0] if request else [])[-RECENT_MESSAGES:] if isinstance(m, dict)]


def _known(loop: Any, messages: list[dict]) -> str:
    """Folded: the turn's tool results, the chat's recent tool results, the person's messages and request."""
    parts = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    parts += [str(m.get("content") or "") for m in messages if m.get("role") == "tool"
              or (m.get("role") == "user" and not ENGINE_NOTE.match(str(m.get("content") or "")))]
    parts.append(_request(loop))
    return named_methods.fold("\n".join(parts))


def _library(loop: Any) -> str:
    history = getattr(getattr(getattr(loop, "_services", None), "settings", None), "history", None)
    return str(getattr(history, "zim_path", "") or "").strip()


def _searched_now(loop: Any) -> bool:
    return any(name in SEARCH_TOOLS for name, *_ in getattr(loop, "tool_log", []) or [])


def _searched_before(messages: list[dict], name: str) -> bool:
    """An earlier call of the chat searched for the name (its arguments hold it)."""
    key = named_methods.fold(name)
    return any(key in named_methods.fold(str(m.get("tool_calls") or "")) for m in messages
               if m.get("role") == "assistant" and m.get("tool_calls"))


def unbacked(loop: Any, text: str) -> list[str]:
    """The names this answer, or an earlier answer the person asks about, presents as real with nothing behind them."""
    messages = _messages(loop)
    known, library = _known(loop, messages), _library(loop)
    request = _request(loop)
    names = named_methods.named(text)
    earlier = [name for m in messages if m.get("role") == "assistant"
               for name in named_methods.named(str(m.get("content") or ""))]
    names += [name for name in earlier if named_methods.mentioned(request, name)]
    out: list[str] = []
    for name in names:
        if named_methods.fold(name) in {named_methods.fold(item) for item in out}:
            continue
        if not named_methods.backed(name, _known_without(known, request, name), library):
            out.append(name)
    return out[:named_methods.MAX_NAMES]


def _known_without(known: str, request: str, name: str) -> str:
    """The person's QUESTION about the name ("equitable? non la conoscevo") is no source of it; a statement ("uso
    Equitable GNN da mesi") is."""
    asked = named_methods.fold(request)
    if asked and "?" in request and named_methods.mentioned(request, name):
        return known.replace(asked, " ")
    return known


def _search_tool(loop: Any) -> str:
    """The usable search tool ("" = none): offered now, else one find_tools can enable."""
    from engine.agents.loop.capability_check import _usable_tools

    offered, enableable = _usable_tools(loop, list(SEARCH_TOOLS[:2]))
    for tool in SEARCH_TOOLS[:2]:
        if tool in offered:
            return tool
    for tool in SEARCH_TOOLS[:2]:
        if tool in enableable:
            return f'{tool} (enable it first: find_tools with query "{tool}")'
    return ""


def _listed(names: list[str]) -> tuple[str, str, str]:
    listed = ", ".join(f'"{name}"' for name in names)
    return listed, ("them" if len(names) > 1 else "it"), ("" if len(names) > 1 else "es")


def research_term(loop: Any) -> str:
    """The technical field of a research question of the person ("" = none, or a search already ran)."""
    request = _request(loop)
    if not RESEARCH.search(request) or _searched_now(loop):
        return ""
    return next(iter(TERM.findall(request)), "")


def note(loop: Any, text: str) -> str:
    """The step note for this answer ("" when nothing is wrong, the setting is off, or the notes are spent)."""
    if not enabled(loop) or int(getattr(loop, "_named_notes", 0) or 0) >= NOTES:
        return ""
    messages = _messages(loop)
    pending = [name for name in unbacked(loop, text) if not named_methods.retracted(text, name)]
    tool = _search_tool(loop)
    if pending:
        listed, them, s = _listed(pending)
        looked = _searched_now(loop) or all(_searched_before(messages, name) for name in pending)
        if looked or not tool:
            found = UNVERIFIED_NOTE.format(names=listed, them=them, es=s) if looked else \
                SEARCH_NOTE.format(names=listed, them=them, fix=FIX_NONE)
        else:
            found = SEARCH_NOTE.format(names=listed, them=them,
                                       fix=FIX_SEARCH.format(tool=tool, example=pending[0].replace('"', "'")))
    else:
        term = research_term(loop) if tool else ""
        if not term:
            return ""
        found = RESEARCH_NOTE.format(term=term, fix=FIX_RESEARCH.format(
            tool=tool, example=f"{term} known limitations survey"))
    loop._named_notes = int(getattr(loop, "_named_notes", 0) or 0) + 1
    return found


__all__ = ["NOTES", "enabled", "note", "research_term", "unbacked"]
