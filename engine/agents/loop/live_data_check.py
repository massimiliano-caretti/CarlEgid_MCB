"""
Current data that no tool gave: the answer says what went wrong instead of inventing (the owner, 2026-10-24).

Found live (chat 00000000, 2026-10-24, qwen3.5:4b): asked today's weather, no tool called, an hourly table came
(11 °C, 5 m/s, "pioggia leggera" ...) and, corrected on the day, a second table with other numbers. The owner: "when
such an incident happens the model must report the error, not invent".

What others do: groundedness checks compare an answer with its sources (Azure AI Content Safety groundedness
detection, NeMo Guardrails' fact-checking rail, RAGAS faithfulness) with a second model call; here the sources are
the turn's own tool results and the claims that matter are measurements, so the check is deterministic and costs a
regular expression over the answer (no model call), like self_numbers.py does for numbers about itself:

  applies   the person's request asks for current data: one of its keyword tools (tool_selector.keyword_tool_names)
            reads the world (weather, hardware_sensors, locate_me, the open-world tools); a conversion or a sum the
            person gives the numbers of never matches
  claim     measurements with a unit in the answer (°C, °F, gradi, km/h, m/s, mph, mm, hPa, %, kWh, a price in
            £ € $); at least MIN_VALUES of them
  known     the numbers of the person's message, the turn note and every tool result of the turn (TOLERANCE 1: a
            reading of 11.4 may be said "11 °C"). A claimed value none of them holds is invented

TIMETABLES (live 2026-10-28, 21:15, lfm2.5:8b, no tool called): asked the trains from Pisa to Bologna, the answer held a
"table" of departures (07:00, 10:30...) of 1-1.5 h "with a change in Florence" (the regional train is direct, about
half an hour), then "the first train after 21:00 is around 22:15". So a request about trains, flights, buses,
departures or timetables (TIMETABLE) also applies, and its times of day and durations are claims too.

NO TOOL RAN (2026-10-31: 3 of the 17 actions claimed in vain of the owner's chat were data with no call): first the
harness asks for the call (demand(), before any other rewrite: final_rewrites.announced_first), one time; weather and
the tools with harness_arguments CarlEgid calls itself (harness_announced.requested). An answer that still invents
is replaced by the error, never asked again.

First time in a turn: the answer is withdrawn and one note asks for the answer again, from the tool results only,
naming what went wrong (the failed calls with their errors, else "no tool gave these data"). Second time: the
answer is REPLACED by a plain message with that reason (fallback()): the person sees the error, never the numbers.
"""

from __future__ import annotations

import re
from typing import Any

from engine.core.i18n import mark, msg

MIN_VALUES = 2
TOLERANCE = 1.0
ERROR_CHARS = 200
# Multilingual model-output data: units of current measurements and prices
MEASURE = re.compile(r"(?<![\w.,])(\d{1,5}(?:[.,]\d+)?)\s*(?:°\s*[CF]?|gradi\b|degrees\b|km/h|m/s|mph\b|mm\b|hpa\b|"
                     r"%|kwh\b)|[£€$]\s?(\d{1,7}(?:[.,]\d+)?)", re.IGNORECASE)
NUMBER = re.compile(r"\d{1,7}(?:[.,]\d+)?")
# The turn note's clock and calendar are no source of a measurement: its date ("2026-10-26", "26 ottobre 2026") and
# time ("11:05") made an invented "10 °C" or "12 °C" look known, depending on the hour (found by a test failing on
# 2026-10-26). Multilingual: the month names of the note's languages; the Calendar line goes whole (its bare days)
CLOCK = re.compile(r"^- Calendar\b.*$|\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?|\b\d{1,2}[:.]\d{2}(?::\d{2})?\b|"
                   r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b(?:19|20)\d{2}\b|"
                   r"\b\d{1,2}\s+(?:gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|"
                   r"novembre|dicembre|january|february|march|april|may|june|july|august|september|october|november|"
                   r"december)\b", re.IGNORECASE | re.MULTILINE)

TIMETABLE = re.compile(r"(?<!\w)(?:orari\w*|tren[oi]|vol[oi]|autobus|bus|pullman|partenz\w*|coincidenz\w*|traghett\w*|"
                       r"timetables?|schedules?|trains?|flights?|departures?|ferr(?:y|ies))(?!\w)", re.IGNORECASE)
# A live fact is read on a page, not guessed from a list of titles (live_pages.py): timetables, fares, prices, opening
# hours (the weather has its own tool). Wider than TIMETABLE, whose times and durations are checked claims
LIVE_FACT = re.compile(TIMETABLE.pattern[:-len(r")(?!\w)")] + r"|far(?:e|es)|tariff\w*|prezz\w*|prices?|cost[oai]|costs?|"
                       r"bigliett\w*|tickets?|opening\s+(?:hours|times)|closing\s+time|apertur\w*|apert[oai]|chius[oai]|"
                       r"open\s+(?:today|now|until|on))(?!\w)", re.IGNORECASE)
# a ride with its time in one sentence of the ANSWER: the follow-up message names no train (21:15: "ma io arrivo alle 21
# scusa" -> "il primo treno ... 22:15"); measured on every chat (that one hit; TIMETABLE alone gave 4 false)
RIDE = re.compile(r"(?<!\w)(?:tren[oi]|vol[oi]|autobus|pullman|traghett\w*|trains?|flights?|ferr(?:y|ies))(?!\w)",
                  re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?\n])\s+")
TIME_OF_DAY = re.compile(r"(?<![\d:.])(?:[01]?\d|2[0-3])[:.][0-5]\d(?![\d:])")
DURATION = re.compile(r"(?<![\w.])\d{1,2}\s*h\s*\d{1,2}(?:\s*min)?\b|(?<![\w.])\d{1,2}\s*(?:ore|ora|hours?)\s+e\s+\d{1,2}\s*"
                      r"(?:minuti|min)\b", re.IGNORECASE)
NOTE = (
    "[System note] Your answer gives {values}, but no tool result of this turn contains them: they are invented. "
    "Write the answer again from the tool results only. {reason} Tell the person plainly what went wrong instead of "
    "giving values."
)
REASON_FAILED = "These calls failed: {failures}."
REASON_NONE = ("No tool gave these data in this turn: look them up first with a tool (web_search, then "
               "fetch_webpage on the best source) and answer from what it returns.")
CALL_NOTE = ("[System note] Your answer gives {values}, and no tool ran in this turn: they are invented. Call {tool} "
             "now, before writing anything else, and answer the person only from what it returns.")
FALLBACK = mark("I could not get the data you asked for: {reason}. I prefer to tell you than to give values I did "
                "not get. Ask me again and I will try once more.")
FALLBACK_FAILED = mark("{tool} failed ({error})")
FALLBACK_NONE = mark("no tool was called to read them")


def _value(text: str) -> float:
    return round(float(text.replace(",", ".")), 2)


def claimed(text: str) -> list[str]:
    """The measurements with a unit the answer states (as written, each once)."""
    found: list[str] = []
    for match in MEASURE.finditer(text or ""):
        written = match.group(0).strip()
        if written not in found:
            found.append(written)
    return found


def unsupported(text: str, known_texts: list[str]) -> list[str]:
    known = [_value(number) for item in known_texts for number in NUMBER.findall(item or "")]
    out = []
    for written in claimed(text):
        number = NUMBER.search(written)
        if number and all(abs(_value(number.group(0)) - seen) > TOLERANCE for seen in known):
            out.append(written)
    return out


def applies(loop: Any) -> bool:
    """The request asks for current data a tool reads (module docstring)."""
    from engine.agents.loop.harness_announced import request_of
    from engine.agents.tool_choice.tool_selector import keyword_tool_names

    if getattr(getattr(loop, "_config", None), "coding", False):
        return False
    registry = getattr(getattr(loop, "_services", None), "tools", None)
    request = request_of(loop).lower()
    for name in keyword_tool_names(request):
        tool = registry.get(name) if registry is not None else None
        hints = getattr(tool, "annotations", None)
        if tool is not None and (getattr(tool, "harness_arguments", None) is not None
                                 or getattr(hints, "open_world_hint", False)):
            return True
    return False


def _known(loop: Any) -> list[str]:
    note = CLOCK.sub(" ", str(getattr(loop, "_turn_note", "") or ""))      # its date and time are not measurements
    return [str(getattr(loop, "echo_request", "") or ""), str(getattr(loop, "_request_text", "") or ""), note,
            str(getattr(loop, "_previous_answer", "") or ""),   # what was already told holds what a tool read then
            *[str(item) for item in getattr(loop, "tool_outputs", []) or []]]


def failures(loop: Any) -> list[tuple[str, str]]:
    """(tool, error) of the calls of this turn that failed."""
    log = list(getattr(loop, "tool_log", []) or [])
    outputs = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    outputs += [""] * (len(log) - len(outputs))
    return [(str(name), " ".join(output.split())[:ERROR_CHARS]) for (name, ok), output in zip(log, outputs) if not ok]


def timetable(loop: Any) -> bool:
    """The request asks for trains, flights, buses, departures or a timetable (module docstring)."""
    from engine.agents.loop.harness_announced import request_of

    return not getattr(getattr(loop, "_config", None), "coding", False) and bool(TIMETABLE.search(request_of(loop)))


def live_fact(loop: Any) -> bool:
    """The request asks for a fact that changes and is read on a page (LIVE_FACT)."""
    from engine.agents.loop.harness_announced import request_of

    return not getattr(getattr(loop, "_config", None), "coding", False) and bool(LIVE_FACT.search(request_of(loop)))


def _rides(loop: Any, text: str) -> bool:
    """The answer itself gives a ride with its time (never in a coding turn)."""
    return not getattr(getattr(loop, "_config", None), "coding", False) and any(
        RIDE.search(part) and TIME_OF_DAY.search(part) for part in SENTENCE_END.split(text or ""))


def times_unsupported(text: str, known_texts: list[str]) -> list[str]:
    """The times of day and durations the answer states that no known text holds (as written, each once)."""
    def key(written: str) -> str:
        return re.sub(r"\D", "", written).lstrip("0")

    known = {key(match.group(0)) for item in known_texts for match in TIME_OF_DAY.finditer(item or "")}
    known |= {key(match.group(0)) for item in known_texts for match in DURATION.finditer(item or "")}
    out: list[str] = []
    for match in [*TIME_OF_DAY.finditer(text or ""), *DURATION.finditer(text or "")]:
        written = match.group(0).strip()
        if key(written) not in known and written not in out:
            out.append(written)
    return out


def invented(loop: Any, text: str) -> list[str]:
    """The invented values of the answer ([] when the check does not apply or they are too few)."""
    known = _known(loop)
    values = unsupported(text, known) if applies(loop) else []
    if timetable(loop) or _rides(loop, text):          # times and durations of a timetable are claims too
        values += [value for value in times_unsupported(text, known) if value not in values]
    return values if len(values) >= MIN_VALUES else []


def demand(loop: Any, text: str) -> str:
    """The note that asks for the call ("" when no call can be asked: one was made, failed or asked already, or none
    is offered)."""
    from engine.agents.loop import harness_search
    from engine.agents.loop.harness_announced import _offered, request_of
    from engine.agents.tool_choice.tool_selector import keyword_tool_names

    if getattr(loop, "_live_noted", False) or getattr(loop, "tool_log", None) or harness_search.search_tools_ran(loop):
        return ""
    values = invented(loop, text)
    offered = _offered(loop)
    tool = next((name for name in (*keyword_tool_names(request_of(loop).lower()), harness_search.TOOL)
                 if name in offered), "")
    if not (values and tool):
        return ""
    return CALL_NOTE.format(values=", ".join(f'"{value}"' for value in values[:6]), tool=tool)


def note(loop: Any, values: list[str]) -> str:
    failed = failures(loop)
    reason = REASON_FAILED.format(failures="; ".join(f"{name}: {error}" for name, error in failed)) if failed \
        else REASON_NONE
    return NOTE.format(values=", ".join(f'"{value}"' for value in values[:6]), reason=reason)


def fallback(loop: Any) -> str:
    """The plain message that replaces an answer inventing data a second time (in the person's language)."""
    failed = failures(loop)
    reason = (msg(FALLBACK_FAILED, tool=failed[-1][0], error=failed[-1][1]) if failed else msg(FALLBACK_NONE))
    return msg(FALLBACK, reason=reason)


__all__ = ["CALL_NOTE", "MIN_VALUES", "applies", "claimed", "demand", "fallback", "failures", "invented",
           "live_fact", "note", "timetable",
           "times_unsupported", "unsupported"]
