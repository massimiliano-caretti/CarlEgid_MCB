"""
Football and Totocalcio results are read, never told from nothing (agent.answer_results_check).

Live 2026-11-17 17:38-17:39 (CarlEgid, qwen3.5:9b, the owner's chat): an answer said the results "dovrebbero uscire
presto lunedì" on a Tuesday; he answered "sono usciti ieri" and the next answer was "gli risultati del Totocalcio sono
usciti ieri [16 novembre] ... ora li puoi consultare subito" and spoke of "la schedina <its name> del 13 novembre",
with no tool called:
the football agent reads every played contest from the Totocalcio site (football_pools with `results`), and the turn
never used it.

THE RULE (rules only): the person's message asks about RESULTS ("risultati", "sono usciti", "com'è andata la
schedina", "chi ha vinto", "results", "did we win"...) of football or the Totocalcio, named in it or, for a short
follow-up like "sono usciti ieri", in the answer before it; and no tool that reads them ran in the turn (a
delegation, a football tool, a web search or a page). Then, before the answer is shown, CarlEgid starts the football
agent itself (harness_delegation.schedule, once per turn, only where delegation is allowed and the agent may run) with
a task that asks for the results, and the answer is written from what it returns. Without the setting, or when the
agent cannot run, nothing changes.
"""

from __future__ import annotations

import re
from typing import Any

AGENT = "football"
TOPIC = re.compile(r"(?<!\w)(?:totocalcio|schedin\w*|il\s+13|tredici|partit[ae]|serie\s+[ab]|campionato|calcio|gol|"
                   r"football|soccer|pools|match(?:es)?)(?!\w)", re.IGNORECASE)
RESULTS = re.compile(r"(?<!\w)(?:risultat\w*|(?:sono|è|e')\s+(?:uscit[oiae]|usciti)|uscit[oiae]\s+(?:i|il|ieri|oggi)|"
                     r"com'?\s*(?:è|e')\s+andat[ao]|chi\s+ha\s+vinto|abbiamo\s+vinto|ho\s+vinto|hai\s+vinto|"
                     r"(?:quanti|che)\s+punti|colonna\s+vincente|esit[oi]|results?|scores?|who\s+won|did\s+(?:we|i|you)"
                     r"\s+win)(?!\w)", re.IGNORECASE)
READING_TOOLS = re.compile(r"delegate|football|web_search|fetch|brows|news|search")
SHORT_WORDS = 12                 # a follow-up this short takes its topic from the answer before it
TASK = ("Read the RESULTS of the latest played Totocalcio contest with football_pools (results: true), and of the "
        "football matches the person asks about, and report them exactly as read, with the contest's number and "
        "days. The person's message: {request}")
NOTE = ("[System note] The person asked about results, and no tool of this turn read them, so CarlEgid started the "
        "football agent itself (the delegate_task call above). Answer only from its result: the contest, its days "
        "and the results it read; if it failed, say so plainly. Never give a result, a date or a winner it does not "
        "show.")


def enabled(loop: Any) -> bool:
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return bool(getattr(agent, "answer_results_check", False))


def asked(request: str, previous: str = "") -> bool:
    """The message asks about football or Totocalcio results (the topic named in it, or in the answer before it
    when the message is a short follow-up)."""
    text = str(request or "").strip()
    if text.startswith("[") or not RESULTS.search(text):     # "[Background agent finished] ...": an engine notice
        return False
    return bool(TOPIC.search(text)) or (len(text.split()) <= SHORT_WORDS and bool(TOPIC.search(str(previous or ""))))


def read_already(loop: Any) -> bool:
    """A tool that reads results ran in the turn (or CarlEgid scheduled one)."""
    return getattr(loop, "harness_call", None) is not None or any(
        READING_TOOLS.search(str(entry[0])) for entry in getattr(loop, "tool_log", []) or [] if entry)


def schedule(loop: Any) -> bool:
    """Starts the football agent when the person asked about results that no tool read (True = scheduled)."""
    from engine.agents.loop import harness_delegation as harness
    from engine.agents.loop.harness_announced import request_of

    if not enabled(loop) or getattr(getattr(loop, "_config", None), "coding", False) or read_already(loop):
        return False
    request = request_of(loop)
    if not asked(request, str(getattr(loop, "_previous_answer", "") or "")) or not harness.allowed(loop):
        return False
    if not harness._usable(loop, AGENT, harness._offers(loop)):
        return False
    harness.schedule(loop, AGENT, "the person asked about results and no tool read them",
                     task=TASK.format(request=request), note=NOTE)
    return True


__all__ = ["AGENT", "NOTE", "TASK", "asked", "enabled", "read_already", "schedule"]
