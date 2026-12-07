"""
A source the answer cites that no tool ever gave (agent.capability_check, like loop/acronym_check.py; withdrawn and
asked again by loop/final_rewrites.py).

Found live (chat 00000000, 2026-10-23, qwen3.5:4b): "Ecco un estratto di un articolo recente: *La poesia come
linguaggio per interrogare i modelli linguistici* [1]", then, asked who wrote it and when, "risale al 2024 ... un team
dell'Università di Toronto ... *Metaphor and Meaning in Large Language Models* (o simile)". No tool ran in those
turns and the earlier readings were about Basel only: the article, its title (which changed), year and authors were
invented. Before a final answer closes the turn, this module looks for that deterministically:

  cited       a numbered citation ("[1]") or a written work named as one -- an article, a study, a paper, a survey,
              a book chapter (Italian and English words) -- together with a title in quotes / italics, a year, or "by"
              / "scritto da" an author
  sourced     a tool result of this turn, or one of the chat's recent tool results (a search, a page, a document,
              a recall): what the answer cites may come from there
  hedged      "non ricordo la fonte", "I am not sure of the source"...: the answer already says it has none

ONE note per turn asks to search for it (web_search) or to say plainly that there is no source.
Without such a citation, or with the setting off, nothing changes.
"""

from __future__ import annotations

import re
from typing import Any

SOURCE_TOOLS = ("web_search", "fetch_webpage", "deep_research", "search_documents", "recall_context", "recall",
                "search_conversations", "read_file", "look_at_image_url", "read_feed", "science_db", "academic_search")
RECENT_MESSAGES = 30
# Multilingual model-output data (Italian, English): a written work cited
WORK = re.compile(r"\b(?:articol[oi]|stud(?:io|i)|ricerc[ah]e? pubblicat\w*|paper|preprint|survey|pubblicazion[ei]|"
                  r"rivista|saggio|article|study|studies|research paper|publication|journal)\b", re.IGNORECASE)
TITLE = re.compile(r"[*_\"“«]{1,2}[A-ZÀ-Ý][^*_\"”»\n]{8,120}[*_\"”»]{1,2}")
YEAR = re.compile(r"\b(?:19[5-9]\d|20[0-4]\d)\b")
BY = re.compile(r"\b(?:scritt[oa] da|pubblicat[oa] (?:da|su|nel)|di un team|autori?|written by|published (?:by|in)|"
                r"authored by|a team (?:of|from))\b", re.IGNORECASE)
NUMBERED = re.compile(r"\[\d{1,2}\]")
HEDGE = re.compile(r"\b(?:non ricordo (?:la fonte|chi|l'anno)|non ho (?:la|una) fonte|senza fonte|non sono sicur\w+ "
                   r"(?:della fonte|di chi)|I (?:do not|don't) (?:remember|have) the source|no source)\b", re.IGNORECASE)

# Multilingual model-output data: the answer says it FOUND something (found live 2026-10-23 in a new chat: it offered a
# useful piece of news on a topic he had asked about before -- no tool, no request, nothing found)
FOUND = re.compile(r"\b(?:ho trovato|ho scoperto|mi sono imbattut[oa] in|I (?:have )?found|I came across|I discovered)\s+"
                   r"(?:un[oa']?\s*|qualcosa|alcun[ei]|degli|delle|an?\s|some(?:thing)?)\s*(?:\w+\s+){0,2}?"
                   r"(?:informazion\w*|articol\w*|notizi\w*|stud\w*|ricerc\w*|font\w*|dat[oi]|qualcosa|link|information|"
                   r"article|news|study|paper|source|something)", re.IGNORECASE)
FOUND_NOTE = (
    "[System note] Your answer says you found something (\"{claim}\"), but no tool of this turn or of the recent chat "
    "found it: never say you found information you do not have. {fix} Otherwise answer without that claim.")
NOTE = (
    "[System note] Your answer cites a source (\"{cited}\") that no tool of this turn or of the recent chat gave you: "
    "never invent an article, a study, its title, year or authors. {fix} If you have no source, say so plainly.")
FIX_SEARCH = "Search for it now with {tool} and cite only what you find (with its link)."
FIX_NONE = "You cannot search in this turn."


def cites(text: str) -> str:
    """The cited part of the answer ("" when it cites no written work, or says it has no source)."""
    if not text or HEDGE.search(text):
        return ""
    numbered = NUMBERED.search(text)
    for sentence in re.split(r"(?<=[.!?])\s+|\n", text):
        if WORK.search(sentence) and (TITLE.search(sentence) or YEAR.search(sentence) or BY.search(sentence)
                                      or NUMBERED.search(sentence)):
            return sentence.strip()[:160]
    return numbered.group(0) if numbered and WORK.search(text) else ""


def _sourced(loop: Any) -> bool:
    if any(str(item).strip() for item in getattr(loop, "tool_outputs", []) or []):
        return True
    request = getattr(loop, "_last_request", None)
    messages = (request[0] if request else [])[-RECENT_MESSAGES:]
    return any(isinstance(m, dict) and m.get("role") == "tool" and str(m.get("content") or "").strip()
               for m in messages)


def found_claim(text: str) -> str:
    """The sentence where the answer says it found something ("" when none)."""
    match = FOUND.search(text or "")
    return match.group(0).strip()[:120] if match and not HEDGE.search(text or "") else ""


def note(loop: Any, text: str) -> str:
    """The step note for a cited source no tool gave, or a find no tool made ("" when there is none)."""
    from engine.agents.loop.capability_check import _usable_tools, enabled

    if not enabled(loop._services.settings):
        return ""
    cited, found = cites(text), found_claim(text)
    if not (cited or found) or _sourced(loop):
        return ""
    offered, enableable = _usable_tools(loop, ["web_search"])
    if "web_search" in offered:
        fix = FIX_SEARCH.format(tool="web_search")
    elif "web_search" in enableable:
        fix = FIX_SEARCH.format(tool='web_search (enable it first: find_tools with query "web_search")')
    else:
        fix = FIX_NONE
    if not cited:
        return FOUND_NOTE.format(claim=found.replace('"', "'"), fix=fix.replace("Search for it now", "If it matters, search now"))
    return NOTE.format(cited=cited.replace('"', "'"), fix=fix)


__all__ = ["cites", "found_claim", "note"]
