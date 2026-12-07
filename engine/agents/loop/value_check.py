"""
Every value of an answer that read the web comes from something read (agent.verified_results; live_data_check.py holds
the wider, older check: measurements with a tolerance, in requests that ask for current data).

Found live 2026-10-23 (chat 00000000, #9564): a web_search of titles with no forecast in them, and the answer gave
"pioggia ... al 60-70%", "verso le 20:30-21:30", "(75%)". live_data_check let "70%" pass: any number within 1 of it in
any text counts, and its applies() looks at the request. Here the turn decides (a web tool ran) and a value is matched
by kind:

  percent    against the numbers written with a percent sign in the known texts (never a bare 70)
  price      against every number of the known texts (a table has the currency in its header)
  time       hours:minutes, or "alle 10.30"; "9:50 PM" reads 21:50, and 12 hours apart is the same (an answer's "9:50")
  duration   minutes, "1 h 20", "1 ora e 20": as minutes, so "80 min" holds them. Hours alone ("24 ore") are no claim

A whole number may round a decimal source ("€3" for 3.40); a value introduced as an example ("es. > 5%") or a total
("TOTALE ~£28.620") is not looked at (NOT_READ: one false hit each in the real answers). Known texts: the request, the turn note (memory included),
the tool results of the turn, the answers before it and the last HISTORY messages of the chat, read only when the rest
leaves a value unsupported. Any other sum the answer computed is unsupported too: it gets the rewrite, then the mark.

One rewrite (NOTE). A second answer with such values keeps its text and each value is marked "not verified" (mark): the
answer may hold what was read around them, so it is not replaced as live_data_check.fallback does.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from engine.core.i18n import localized, mark, msg

WEB_TOOLS = ("web_search", "fetch_webpage", "view_webpage", "browser_task")
HISTORY = 12
ROUNDING = 0.5
MAX_NAMED = 8
_N = r"\d{1,7}(?:[.,]\d+)?"
_RANGE = r"\s*[-–]\s*"
PERCENT = re.compile(rf"(?<![\w.,])(?:(\d{{1,3}}(?:[.,]\d+)?){_RANGE})?(\d{{1,3}}(?:[.,]\d+)?)\s*(?:%|per\s?cento\b|"
                     r"percent\b)", re.IGNORECASE)
PRICE = re.compile(rf"(?:US\$|[£€$])\s?({_N})(?:{_RANGE}({_N}))?|(?<![\w.,])({_N})\s?(?:€|£|euro\b|eur\b|sterline\b|"
                   r"pounds?\b|gbp\b|dollari\b|dollars?\b|usd\b)", re.IGNORECASE)
NUMBER = re.compile(r"(?<![\d.,])\d{1,7}(?:[.,]\d+)?")
CLOCK = re.compile(r"(?<![\d:.])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])(?:\s*([ap])\.?m\b)?|"
                   r"(?<=\b(?:lle|ore|dle| at) )([01]?\d|2[0-3])\.([0-5]\d)(?![\d.])|"
                   r"(?<![\d:.])(\d{1,2})\s*([ap])\.?m\b", re.IGNORECASE)
SPAN = re.compile(r"(?<![\w.,])(\d{1,2})\s*(?:h|ore|ora|hours?)\s*(?:e\s+|and\s+)?(\d{1,2})\s*(?:m|min|mins|minuti|minutes)?\b|"
                  r"(?<![\w.,])(\d{1,4})\s*(?:minuti|minutes?|mins?|min)\b", re.IGNORECASE)
NO_CLAIM = re.compile(r"```.*?```|`[^`\n]*`|\]\([^)]*\)|https?://\S+", re.DOTALL)
THOUSANDS = re.compile(r"\d{1,3}[.,]\d{3}")               # "£9.960" is 9960, as an Italian answer writes it
# Multilingual model-output data: a value given as an example, or a total the answer added up, is no reading
NOT_READ = re.compile(r"\b(?:es\.|ad esempio|per esempio|e\.g\.|for example|for instance|totale?|in tutto|somma|sum)"
                      r"(?!\w)[^\n]{0,40}$", re.IGNORECASE)
NOTE = ("[System note] Your answer gives {values}, and nothing read in this turn, in the memory given or in this chat "
        "holds them. Write the answer again: keep only the values the sources show, and for each of these leave it out "
        "or say that you could not verify it.")
UNVERIFIED = mark("not verified")


def _value(text: str) -> float:
    return float(text.replace(",", "").replace(".", "")) if THOUSANDS.fullmatch(text) else float(text.replace(",", "."))


def _minutes_of_day(match: re.Match) -> int | None:
    hour, minute, half = match[1] or match[4], match[2] or match[5] or "0", match[3] or ""
    if not hour:
        hour, half = match[6], match[7]
    hours = int(hour) % 12 + (12 if half.lower() == "p" else 0) if half else int(hour)
    return hours * 60 + int(minute) if hours < 24 else None


def _span_minutes(match: re.Match) -> int:
    return int(match[3]) if match[3] else int(match[1]) * 60 + int(match[2])


@dataclass
class Known:
    percents: set[float] = field(default_factory=set)
    numbers: set[float] = field(default_factory=set)
    times: set[int] = field(default_factory=set)
    spans: set[int] = field(default_factory=set)

    def add(self, text: str) -> None:
        self.percents.update(_value(n) for match in PERCENT.finditer(text) for n in match.groups() if n)
        self.numbers.update(_value(n) for n in NUMBER.findall(text))
        self.times.update(t for match in CLOCK.finditer(text) if (t := _minutes_of_day(match)) is not None)
        self.spans.update(_span_minutes(match) for match in SPAN.finditer(text))


def _holds(value: float, seen: set[float]) -> bool:
    if value in seen:
        return True
    return float(value).is_integer() and any(abs(value - other) <= ROUNDING for other in seen)


def _claims(text: str) -> list[tuple[str, str, list[float]]]:
    """(kind, as written, values) of the answer, in order, without code, links and addresses."""
    plain = NO_CLAIM.sub(" ", text or "")

    def read(pattern: re.Pattern) -> list[re.Match]:
        return [match for match in pattern.finditer(plain) if not NOT_READ.search(plain[:match.start()])]

    claims = [("percent", m[0].strip(), [_value(n) for n in m.groups() if n]) for m in read(PERCENT)]
    claims += [("price", m[0].strip(), [_value(n) for n in m.groups() if n]) for m in read(PRICE)]
    prices = {written for kind, written, _ in claims if kind == "price"}
    for match in read(CLOCK):
        moment = _minutes_of_day(match)
        if moment is not None and not any(match[0].strip() in written for written in prices):
            claims.append(("time", match[0].strip(), [float(moment)]))
    claims += [("span", m[0].strip(), [float(_span_minutes(m))]) for m in read(SPAN)]
    return claims


def _supported(kind: str, values: list[float], known: Known) -> bool:
    if kind == "percent":
        return all(_holds(value, known.percents) for value in values)
    if kind == "price":
        return all(_holds(value, known.numbers) for value in values)
    if kind == "span":
        return values[0] in known.spans
    return any(moment in known.times or (moment + 720) % 1440 in known.times for moment in map(int, values))


def unsupported(text: str, known: Known) -> list[str]:
    """The values of the answer no known text holds (as written, each once)."""
    out: list[str] = []
    for kind, written, values in _claims(text):
        if not _supported(kind, values, known) and written not in out:
            out.append(written)
    return out


def known_from(texts: list[str]) -> Known:
    known = Known()
    for text in texts:
        known.add(str(text or ""))
    return known


def applies(loop: Any) -> bool:
    """A chat turn shown to the person, in which a web tool ran."""
    config = getattr(loop, "_config", None)
    agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
    return (getattr(agent, "verified_results", True) is True and not getattr(config, "coding", False)
            and bool(getattr(config, "stream_to_user", False))
            and any(name in WEB_TOOLS for name, _ in getattr(loop, "tool_log", None) or []))


def _history(loop: Any) -> list[str]:
    conversations = getattr(getattr(loop, "_services", None), "conversations", None)
    listing = getattr(conversations, "list_messages", None)
    if listing is None:
        return []
    try:
        rows = listing(loop._ctx.conversation_id)[-HISTORY:]
    except Exception:                                    # no history to read: the rest decides
        return []
    return [str(row.get("content") or "") for row in rows if isinstance(row, dict)]


def values(loop: Any, text: str) -> list[str]:
    """The unsupported values of this final answer ([] when the check does not apply)."""
    if not applies(loop):
        return []
    outputs = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    known = known_from([str(getattr(loop, "echo_request", "") or ""), str(getattr(loop, "_request_text", "") or ""),
                        str(getattr(loop, "_turn_note", "") or ""), str(getattr(loop, "_previous_answer", "") or ""),
                        *outputs])
    found = unsupported(text, known)
    if found:
        for item in _history(loop):
            known.add(item)
        found = unsupported(text, known)
    return found


def note(found: list[str]) -> str:
    return NOTE.format(values=", ".join(f'"{value}"' for value in found[:MAX_NAMED]))


def marked(loop: Any, text: str, found: list[str]) -> str:
    """The answer with every unsupported value marked, in the person's language."""
    label = localized(msg(UNVERIFIED), getattr(getattr(loop, "_ctx", None), "language", "") or "")
    for value in found:
        text = re.sub(rf"(?<![\w.,]){re.escape(value)}(?![\w])", lambda m: f"{m[0]} ({label})", text)
    return text


__all__ = ["HISTORY", "Known", "UNVERIFIED", "WEB_TOOLS", "applies", "known_from", "marked", "note", "unsupported",
           "values"]
