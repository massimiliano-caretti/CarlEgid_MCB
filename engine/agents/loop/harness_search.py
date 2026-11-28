"""
Harness-driven search: CarlEgid runs web_search itself when a personal answer says it searched and no search ran.

Found live (2026-10-24, qwen3.5:4b): asked to look up the meaning of two labels of his, she answered that she had
run the exact search and that the online sources held no definition
with no tool call in the turn; the self-claim check's note ("no search tool ran: call the tool, or do not say you
did") was ignored, and the deterministic strip left the other sentences of the same claim. The turn before, the same
claim passed because a delegation counted as a search although the agent made 0 tool calls (self_claim_review
evidence_of now drops such a delegation).

On the first such claim of a turn (self_claims kind started_action, detail "search"), with web_search offered to the
turn, the answer is withdrawn and the call is scheduled (loop.harness_call, run at the next step through the loop's
normal tool path, like harness_delegation.run_call): the query is the terms the claim names (acronyms, `code` or
**bold** words), else the person's request without its timestamp. One step note asks for the answer from the results.
At most once per turn; without web_search offered the self-claim check's own note / strip applies as before.

The same check runs on the final answer of EVERY loop (final_rewrites.py, delegated agents included; live 2026-10-24
the mlresearch agent ended "I'll use web_search to find relevant sources" with 0 tool calls, and the main answer then
reported searches, sources [1]-[6] and an "End Of Graph" that no tool gave): an answer that says it searched, or
promises a search now (SEARCH_PROMISED), with no search tool that succeeded in the turn (search_tools_ran: a failed
call, or a delegation whose agent made 0 tool calls, is no search) and web_search offered.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from engine.core.i18n import mark

logger = logging.getLogger(__name__)

TOOL = "web_search"
FLAG = "_harness_searched"
MAX_QUERY_CHARS = 120
STATUS = mark("CarlEgid searches the web: {query}")
NOTE = (
    "[System note] Your answer said you searched, but no search had run, so CarlEgid ran {tool} itself (the call "
    "above, query \"{query}\"). Answer the person from these results only: say what they show, and if they do not "
    "answer the question, say plainly that the search found nothing about it. Never say you searched more than this."
)
TERM = re.compile(r"`([^`\n]{2,40})`|\*\*([^*\n]{2,40})\*\*|\b([A-Z][A-Z0-9]{1,9})\b")
STAMP = re.compile(r"^\s*\[[^\]]{0,40}\]\s*")          # "[Fri 24/10/2026 06:22] " of the saved request


def query_of(claim_sentences: list[str], request: str) -> str:
    """The terms the claim says it searched, else the request (module docstring)."""
    terms: list[str] = []
    for sentence in claim_sentences:
        for match in TERM.finditer(sentence or ""):
            term = next(group for group in match.groups() if group).strip()
            if term and term.lower() not in (t.lower() for t in terms):
                terms.append(term)
    text = " ".join(terms) if terms else " ".join(STAMP.sub("", request or "").split())
    return text[:MAX_QUERY_CHARS].strip()


NO_TOOL_CALLS = re.compile(r"\b0 tool calls\b")    # delegation outcome line (engine/agents/delegation/outcome.py)


def search_tools_ran(loop: Any) -> tuple[str, ...]:
    """The calls of this turn that may have searched (a failed search tool tried; a delegation counts only when it
    succeeded and its agent used a tool)."""
    from engine.assistant.language.self_claim_words import SEARCH_TOOL

    log = list(getattr(loop, "tool_log", []) or [])
    outputs = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    outputs += [""] * (len(log) - len(outputs))
    return tuple(str(name) for (name, ok), output in zip(log, outputs) if SEARCH_TOOL.search(str(name))
                 and not (name == "delegate_task" and (not ok or NO_TOOL_CALLS.search(output))))


def claimed(loop: Any, text: str) -> list[str]:
    """The sentences of a final answer that say it searched, or promise a search now, when no search ran."""
    from engine.assistant.language import self_claim_words as words

    if getattr(loop, FLAG, False) or getattr(loop, "harness_call", None) is not None or search_tools_ran(loop):
        return []
    if getattr(getattr(loop, "_config", None), "coding", False):
        return []                                        # "I'll search the code" is not a web search
    if TOOL not in (set(getattr(loop, "_tools", {}) or {}) | set(getattr(loop, "_hidden_tools", {}) or {})):
        return []
    found = []
    normalized = words.normalized(text or "")
    for start, end in words.sentences(normalized):
        sentence = normalized[start:end]
        if any(not words.negated(sentence, m.start()) and not words.followed_by(words.SEARCH_NEXT, sentence, m.end())
               for m in words.find(words.SEARCH_STARTED, sentence)) or words.find(words.SEARCH_PROMISED, sentence):
            found.append((text or "")[start:end])
    return found


def schedule_for(loop: Any, sentences: list[str]) -> str:
    """schedule() for the sentences of claimed() (the final-answer check of every loop, final_rewrites.py)."""
    return schedule(loop, [type("Claim", (), {"sentence": sentence})() for sentence in sentences])


def wanted(loop: Any, claims: list) -> list:
    """The search claims CarlEgid answers with a real search ([] when it does not: done, or no web_search)."""
    if getattr(loop, FLAG, False) or getattr(loop, "harness_call", None) is not None:
        return []
    if TOOL not in (set(getattr(loop, "_tools", {}) or {}) | set(getattr(loop, "_hidden_tools", {}) or {})):
        return []
    return [claim for claim in claims if claim.kind == "started_action" and claim.detail == "search"]


def schedule(loop: Any, claims: list) -> str:
    """Schedules the web_search call for the loop's next step; the query ("" = nothing scheduled)."""
    from engine.core.ids import new_id

    query = query_of([claim.sentence for claim in claims], str(getattr(loop, "_request_text", "") or ""))
    if not query:
        return ""
    setattr(loop, FLAG, True)
    loop.harness_call = {"id": new_id(), "name": TOOL, "arguments": {"query": query}}
    loop.harness_note = NOTE.format(tool=TOOL, query=query.replace('"', "'"))
    logger.info("Harness search: the answer claimed a search that never ran; CarlEgid searches %r", query)
    loop._trace.event("harness_search", f"CarlEgid searches the web: {query}", problem=True)
    return query


__all__ = ["NOTE", "STATUS", "TOOL", "claimed", "query_of", "schedule", "schedule_for", "search_tools_ran", "wanted"]
