"""
Numbers about itself that the turn never read (agent.capability_check, like loop/capability_check.py).

Found live: a small model wrote "la mia CPU è a 98°C", then 99 °C, and "il mio contesto è pieno al 90-95%", in turns
where no tool read a sensor and the note of the turn gave no such number: it copied and escalated the numbers of its
earlier answers. Before a final answer closes the turn, this module looks for it deterministically (no model call):

  claim     a sentence about its own body or context -- "la mia CPU", "my GPU", "sto scaldando", "la mia
            temperatura", "il mio contesto", "context window", "la mia memoria" -- that holds a number with a unit:
            a temperature ("98°C", "98 gradi", "98 degrees") or a percentage ("90%", "90-95%"). A sample heated to
            80 °C or "in questo contesto il 70%" is not about itself
  known     a number of the turn: in the person's message, the turn note (the self's note; not its clock and date), or a tool
            result of this turn. A claimed number that is not among them is not a reading

The loop then adds ONE step note per turn: read it now with hardware_sensors (when the turn can) or answer without
that number; the answer is withdrawn first, so the new one replaces it (loop/final_rewrites.py). A second claim in the
turn is not asked again: its sentences are removed (without_unread). Found live 2026-10-23: the second answer said
"Ora sono fresca e stabile: la CPU è a 62°C, il volume ... al 45%" (no possessive): a sentence in the first person
("sono", "ho", "sto", "I") about the computer's parts counts as about itself too. Appended after the last message like every step note: the cached prefix is untouched. Without a claim,
or with the setting off, nothing is added: the prompts are byte-identical.
"""

from __future__ import annotations

import re
from typing import Any
from engine.assistant.style.abbreviations import safe

SENSOR_TOOL = "hardware_sensors"
TOLERANCE = 1.0                    # a reading of 79.6 may be said "80 °C"
SENTENCE = safe(re.compile(r"[^.!?\n]+[.!?]?"))  # Multilingual model-output data (Italian and English): its own body or context, said in the first person.
FIRST_PERSON = re.compile(r"\b(?:mia|mio|miei|mie|my|i'm|i am|sono|sto|ho|mi|io)\b", re.IGNORECASE)
PRONOUN_I = re.compile(r"\bI(?:'ve|'m)?\b")                       # case-sensitive: never the Italian article "i"
BODY = re.compile(r"\b(?:cpu|gpu|processor[ei]?|processors?|scheda video|chip|disco(?: rigido)?|disk|ram|"
                  r"ventol[ae]|fans?)\b", re.IGNORECASE)
ITSELF = re.compile(
    r"\b(?:mi sto (?:sur)?riscaldando|sto (?:sur)?scaldando|(?:la )?mia temperatura|my temperature|"
    r"i'm (?:over)?heating|i am (?:over)?heating|(?:il )?mio contesto|my context|context window|"
    r"finestra di contesto|contesto (?:libero|pieno|operativo|disponibile|residuo)|(?:la )?mia memoria|my memory)\b",
    re.IGNORECASE)
MEASURE = re.compile(r"(\d{1,3}(?:[.,]\d+)?)(?:\s*[-–]\s*(\d{1,3}(?:[.,]\d+)?))?\s*(°\s*C?|gradi\b|degrees\b|%)",
                     re.IGNORECASE)
NUMBER = re.compile(r"\d{1,3}(?:[.,]\d+)?")

NOTE = (
    "[System note] Your answer states {numbers} about yourself, but nothing in this turn gives that number (not the "
    "note of the turn, not a tool result): it comes from earlier answers and is not a current reading. {fix}"
)
FIX_READ = "Read it now with {tool} and use that value, or answer without the number."
FIX_DROP = "Answer without that number."


def _value(text: str) -> float:
    return round(float(text.replace(",", ".")), 1)


def _about_itself(sentence: str) -> bool:
    return bool(ITSELF.search(sentence) or ((FIRST_PERSON.search(sentence) or PRONOUN_I.search(sentence))
                                            and BODY.search(sentence)))


def claimed(text: str) -> list[str]:
    """The numbers with units the answer states about itself (as written, each once)."""
    found: list[str] = []
    for sentence in SENTENCE.findall((text or "").replace("’", "'")):
        if not _about_itself(sentence):
            continue
        for match in MEASURE.finditer(sentence):
            written = match.group(0).strip()
            if written not in found:
                found.append(written)
    return found


def unread(text: str, known_texts: list[str]) -> list[str]:
    """The claimed numbers none of the turn's texts contains."""
    known = {_value(number) for item in known_texts for number in NUMBER.findall(item or "")}
    out = []
    for written in claimed(text):
        values = [_value(number) for number in NUMBER.findall(written)]
        if any(all(abs(value - seen) > TOLERANCE for seen in known) for value in values):
            out.append(written)
    return out


def _known(loop: Any) -> list[str]:
    from engine.agents.loop.live_data_check import CLOCK

    # the note's clock and date are no reading: at 14:35 an invented "35 °C" looked known (review 2026-10-29)
    note = CLOCK.sub(" ", str(getattr(loop, "_turn_note", "") or ""))
    return [str(getattr(loop, "echo_request", "") or ""), note,
            *[str(item) for item in getattr(loop, "tool_outputs", []) or []]]


def without_unread(loop: Any, text: str) -> str:
    """The answer without the sentences that state an unread number about itself (the rest unchanged)."""
    numbers = set(unread(text, _known(loop)))
    kept = [sentence for sentence in SENTENCE.findall(text or "")
            if not (_about_itself(sentence.replace("’", "'")) and numbers & set(claimed(sentence)))]
    return "".join(kept).strip()


def note(loop: Any, text: str) -> str:
    """The step note for numbers about itself the turn never read ("" when there is none)."""
    from engine.agents.loop.capability_check import _usable_tools, enabled

    if not enabled(loop._services.settings):
        return ""
    numbers = unread(text, _known(loop))
    if not numbers:
        return ""
    offered, enableable = _usable_tools(loop, [SENSOR_TOOL])
    called = {name for name, _ in getattr(loop, "tool_log", []) or []}
    if SENSOR_TOOL in offered and SENSOR_TOOL not in called:
        fix = FIX_READ.format(tool=SENSOR_TOOL)
    elif SENSOR_TOOL in enableable:
        fix = FIX_READ.format(tool=f'{SENSOR_TOOL} (enable it first: find_tools with query "{SENSOR_TOOL}")')
    else:
        fix = FIX_DROP
    return NOTE.format(numbers=", ".join(f'"{number}"' for number in numbers), fix=fix)
