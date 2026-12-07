"""
A sub-agent run that finished without doing the work (live 2026-10-23/24: 5 of 9 "COMPLETE" runs had no tool call).

The report said "I cannot answer", asked the main agent for the files, or promised a search that never ran, and the
header still said COMPLETE: the main model then told the user that the agents had confirmed. Two deterministic signs,
checked after the status (a real question to the user, ask_user, is status WAITING and never comes here):

  - the report itself is not a result: it refuses, it asks back for what it needs, it only promises. With tools used
    this is judged only where it decides the report (its opening, or a short report): a long report may well say
    "I could not reach this one page";
  - no tool call on a task that cannot be done without one: it asks to search, to fetch, to read a named file or the
    attached pictures. Reasoning needs no tool: "explain", "compare", "what do you think" with an answer passes;
  - on such a task, EVERY tool call was a read of a source that failed (Q8, 2026-12-01: a denied read of a missing
    file, then "the file could not be read" or a made-up summary was accepted as COMPLETE: neither words matched, and
    one call was made). Nothing was read, searched or confirmed, whatever the report says. Only reads count
    (outcome.SOURCE_TOOLS): a failed run_tests or run_shell is a result in itself ("these 2 tests fail").
"""

from __future__ import annotations

import re
from typing import Any, Iterable

SHORT_REPORT_WORDS = 200               # with tools used, below this the whole report is judged
SHORT_NO_TOOLS_WORDS = 300             # with no tool, the same
BARE_REPORT_WORDS = 60
OPENING_CHARS = 120
QUOTED_CHARS = 90

# It says it cannot do it
REFUSAL = re.compile(
    r"\b(?:i\s+(?:cannot|can't|can\s*not|am\s+(?:not\s+able|unable)|do\s+not\s+have\s+access|don't\s+have\s+access)\b"
    r"(?:\s+to)?(?:\s+(?:answer|help|complete|proceed|access|analy[sz]e|read|open|see|view|find|perform|do\s+this|"
    r"interpret|process))?"
    r"|(?:are|is)\s+not\s+(?:accessible|available\s+(?:to\s+me|in\s+my))"
    r"|no\s+image\s+analysis\s+capabilit"
    r"|(?:non\s+(?:posso|riesco\s+a|sono\s+in\s+grado\s+di|ho\s+accesso))\b"
    r"|non\s+(?:sono|è)\s+accessibil"
    r"|devo\s+chiedere\s+chiarimenti)", re.IGNORECASE)
# It asks back for what the task should have given it
ASKS_BACK = re.compile(
    r"\b(?:could|can|would)\s+you\s+(?:please\s+)?"
    r"(?:clarify|provide|tell\s+me|confirm|share|upload|specify|give\s+me)\b"
    r"|\bplease\s+(?:provide|upload|share|clarify|confirm|specify)\b"
    r"|\bwhich\s+(?:task|agent)\s+should\b"
    r"|\b(?:potresti|puoi|può)\s+(?:per\s+favore\s+)?(?:chiarire|fornir\w*|dirmi|indicarmi|specificare|caricare|"
    r"condividere|confermare)\b"
    r"|\bho\s+bisogno\s+che\s+tu\b", re.IGNORECASE)
# It says it will do what it was asked to have done
PROMISE = re.compile(r"\bi\s+(?:will|'ll|’ll)\s+(?:now\s+)?(?:search|look|use|check|read|analy[sz]e|find|fetch)\b"
                     r"|\b(?:cercherò(?!\s+di)|analizzerò|procederò)\b", re.IGNORECASE)
# An offer and nothing else, from a report that is short anyway
BARE_OFFER = re.compile(r"\bvuoi\s+che\s+ti\s+aiuti\b|\bhow\s+can\s+i\s+help\b", re.IGNORECASE)
_NOT = r"(?<!\bnon\s)(?<!\bnot\s)(?<!\bn't\s)(?<!\bsenza\s)(?<!\bwithout\s)"
NEEDS_TOOL = re.compile(
    rf"\b{_NOT}(?:cerca|cerchi|ricerca\s+(?:su|in)|scarica|search|look\s+up|download|fetch)\b"
    rf"|\b{_NOT}(?:leggi|apri|esegui|lancia|read|open|run|execute)\s+(?:il|la|lo|i|le|gli|the|this|that|these)?\s*"
    r"(?:file|immagin\w+|foto|allegat\w+|documento|documenti|script|test|image|images|picture|pictures|photo|photos|"
    r"attachment|attachments|document|documents)\b"
    r"|\b(?:sul\s+web|in\s+rete|online|on\s+the\s+web|web_search)\b", re.IGNORECASE)
ABOUT_ATTACHMENT = re.compile(r"\b(?:immagin\w+|foto|allegat\w+|file|schema|diagramma|image|images|picture|pictures|"
                              r"photo|photos|attachment|attachments|diagram)\b", re.IGNORECASE)


def _quote(report: str, match: re.Match) -> str:
    start = max(0, match.start() - 10)
    return " ".join(report[start:start + QUOTED_CHARS].split())


def _not_a_result(report: str, used_tools: bool) -> str:
    """The words that show the report is not a result ("" = none)."""
    words = len(report.split())
    short = words <= (SHORT_REPORT_WORDS if used_tools else SHORT_NO_TOOLS_WORDS)
    scope = report if short else report[:OPENING_CHARS]
    # With tools used a closing question is often a good report's next step: only a refusal counts past the opening
    searches = [(REFUSAL, scope), (ASKS_BACK, report[:OPENING_CHARS] if used_tools else scope)]
    if not used_tools:
        searches.append((PROMISE, scope))
    if words <= BARE_REPORT_WORDS:
        searches.append((BARE_OFFER, report))
    for pattern, text in searches:
        match = pattern.search(text)
        if match:
            return _quote(report, match)
    return ""


def needs_tools(task: str, attachments: Iterable[Any] = (), read: bool = False) -> bool:
    """The task cannot be done from reasoning alone. read: the attached pictures were already read, in the brief."""
    if NEEDS_TOOL.search(task or ""):
        return True
    names = [str(getattr(ref, "name", "") or "") for ref in attachments]
    if not names or read:
        return False
    return bool(ABOUT_ATTACHMENT.search(task or "")) or any(name and name in (task or "") for name in names)


def no_work_problems(report: str, tool_calls: int, task: str = "", attachments: Iterable[Any] = (),
                     read: bool = False, failed_reads: int = 0) -> list[str]:
    """
    Why a finished run is not a result ([] = nothing against it). failed_reads: how many of the tool calls were reads
    of a source that failed (outcome.failed_reads).
    """
    text = (report or "").strip()
    if not text:
        return []                                # "the report is empty" says it already
    quoted = _not_a_result(text, tool_calls > 0)
    if quoted:
        done = "it made no tool call" if not tool_calls else "it did not complete the task"
        return [f'{done} and its report is not a result ("{quoted}"): nothing here was found or confirmed']
    if not tool_calls and needs_tools(task, attachments, read):
        return ["it made no tool call on a task that needs its tools: nothing here was searched, read or confirmed"]
    if tool_calls and failed_reads >= tool_calls and needs_tools(task, attachments, read):
        return [f"all its {tool_calls} tool call(s) failed on a task that needs its tools: nothing here was searched, "
                "read or confirmed"]
    return []
