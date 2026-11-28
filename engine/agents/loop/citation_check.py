"""
The citations of an answer that read the web, against the sources they cite (agent.capability_check, like
source_check.py; withdrawn and asked again by final_rewrites.py).

source_check.py asks only whether ANY tool gave a source; the review layer (review/claims.py, evidence_port.py)
judges a coding turn's claims on tests and builds, never a chat answer's sources. Live 2026-11-17 (chat 00000000,
qwen3.5:9b), an answer with web sources [1]-[10] passed both with:

  label      "### 3. **Modelli Ibridi (Samba/Jamba)** [da ricerca precedente]": a citation-looking label that is no
             source of the turn (the earlier delegation's report it means had links: none was cited)
  number     a [n] no tool of the turn numbered
  names      "CauScale ... [3]" then "Complessità lineare (simile a Mamba/RWKV)": [3] (the CauScale abstract) names
             neither Mamba nor RWKV; they came from the earlier research. A name the answer attributes to [n] -- in
             the sentence holding [n], or in the lines under a heading holding it -- that the text of [n] does not hold
             (its search snippet, the page read), when it is a technical name (an acronym, a CamelCase word) or a
             name that another known text holds (another source, an earlier tool result): cross-attribution.
             Names of the person's own messages never count.

What it cannot see: a claim turned around in plain words ("violano la precedente ipotesi" for a source saying the
method adheres to the theory, violating that hypothesis): the words are the source's, their sense needs a reader.

  unsourced  a [n] (or a source label) in a chat that has no numbered source at all (live 2026-11-18: "cosa stavi
             facendo?" got "una canzone di Liesteril: 'L'ombra che danza' [4]", no tool, no source): every marker is
             invented. A bracketed number glued to a word ("x[1]") or inside code is no citation.

ONE note per turn (NOTE) asks to cite only what each source says; the second answer keeps its text and loses the
invented labels and numbers (without_invented).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

RECENT_MESSAGES = 30
MAX_NAMED = 4
CITED = re.compile(r"\[(\d{1,3})\]")
# Multilingual model-output data (Italian, English): a bracketed label standing for a source
LABEL = re.compile(r"\[(?![\d\s,;-]+\])((?:[^\[\]\n]{0,40}?)\b(?:ricerc\w*|font[ei]|stud\w*|precedent\w*|report|"
                   r"rapporto|agente|articol\w*|web|internet|rete|source\w*|research|previous|earlier|paper|ref\w*)"
                   r"\b[^\[\]\n]{0,40})\](?!\()", re.IGNORECASE)
SEARCH_RESULT = re.compile(r"^\[(\d{1,3})\] (.*)\n {3}(\S+)\n {3}(.*)$", re.MULTILINE)
PAGE = re.compile(r"^SOURCE \[(\d{1,3})\]\n(.*?)(?=^SOURCE \[\d{1,3}\]\n|\Z)", re.MULTILINE | re.DOTALL)
HEADING = re.compile(r"^\s*(?:#{1,6}\s|\*\*[^*\n]+\*\*\s*(?:\[\d{1,3}\]\s*)+$)")
RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
TECHNICAL = re.compile(r"(?<![\w-])(?:[A-Z]{2,}[A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)(?![\w-])")
CAPITAL = re.compile(r"(?<=[a-zà-ÿ,] )(?:[A-Z][a-zà-ÿ]{2,})(?![\w-])|(?<=[(/])(?:[A-Z][a-zà-ÿ]{2,})(?![\w-])")
HIDDEN = re.compile(r"\]\([^)]*\)|https?://\S+|`[^`\n]*`")
FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
MARKER = re.compile(r"(?<![\w\[])\[(\d{1,3})\](?!\()")      # a citation marker, never "x[1]" nor a link
GIVEN = re.compile(r"^\[(\d{1,3})\][ \t]", re.MULTILINE)       # a numbered excerpt at a line start
SPACED_MARKER = re.compile(r"[ \t]*" + MARKER.pattern)       # removed with the space before it ("Vedi [5]." -> "Vedi.")
NOTE = ("[System note] Your answer's citations do not match the sources of this turn: {problems}. Cite with [n] only "
        "the numbered sources the tools gave in this turn, and put after [n] only what that source says; what came "
        "from elsewhere (an earlier answer, your own knowledge) is said as such in words, with no [n] and no label "
        "that looks like a source. Write the answer again.")


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))


def source_texts(outputs: list[str]) -> dict[int, str]:
    """The text of each numbered source in the tool outputs: its search title and snippet, the page read."""
    texts: dict[int, str] = {}
    for output in outputs:
        for match in SEARCH_RESULT.finditer(output):
            texts[int(match[1])] = f"{texts.get(int(match[1]), '')} {match[2]} {match[3]} {match[4]}"
        for match in PAGE.finditer(output):
            texts[int(match[1])] = f"{texts.get(int(match[1]), '')} {match[2]}"
    return texts


def _segments(text: str) -> list[tuple[list[int], str]]:
    """(cited numbers, the text attributed to them): the sentence holding [n], or a heading's lines under it."""
    out: list[tuple[list[int], str]] = []
    heading: tuple[list[int], list[str]] | None = None
    for line in HIDDEN.sub(" ", text).splitlines():
        numbers = [int(n) for n in CITED.findall(line)]
        if HEADING.match(line) or RULE.match(line):
            if heading and heading[0]:
                out.append((heading[0], "\n".join(heading[1])))
            heading = (numbers, [line]) if not RULE.match(line) else None
            continue
        if heading is not None and not numbers:          # a line with its own [n] is judged by it
            heading[1].append(line)
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            cited = [int(n) for n in CITED.findall(sentence)]
            if cited:
                out.append((cited, sentence))
    if heading and heading[0]:
        out.append((heading[0], "\n".join(heading[1])))
    return out


def _names(segment: str) -> list[str]:
    plain = CITED.sub(" ", segment).replace("*", "")
    return list(dict.fromkeys([*TECHNICAL.findall(plain), *CAPITAL.findall(plain)]))


def problems(text: str, sources: dict[int, str], numbered: set[int], known: str = "", person: str = "") -> list[str]:
    """What the citations of `text` get wrong ([] = nothing): labels, numbers no tool gave, names not in the source."""
    found = [f'"[{label.strip()}]" is no source' for label in dict.fromkeys(LABEL.findall(text or ""))]
    cited = {int(n) for n in CITED.findall(HIDDEN.sub(" ", text or ""))}
    found += [f"[{n}] is no source of this turn" for n in sorted(cited - numbered - set(sources))]
    folded = {n: _fold(body) for n, body in sources.items()}
    others, mine = _fold(f"{known} {' '.join(sources.values())}"), _fold(person)
    missing: dict[str, list[int]] = {}
    for numbers, segment in _segments(text or ""):
        bodies = [folded[n] for n in numbers if n in folded]
        if not bodies:
            continue
        for name in _names(segment):
            low = _fold(name)
            if low in mine or any(low in body for body in bodies):
                continue
            if TECHNICAL.fullmatch(name) or low in others:
                missing.setdefault(name, numbers)
    found += [f"[{']['.join(map(str, numbers))}] does not mention {name}" for name, numbers in missing.items()]
    return found[:MAX_NAMED]


def _context(loop: Any) -> tuple[str, str]:
    """(earlier tool results of the chat, the person's messages and request)."""
    request = getattr(loop, "_last_request", None)
    messages = [m for m in (request[0] if request else [])[-RECENT_MESSAGES:] if isinstance(m, dict)]
    tools = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "tool")
    person = " ".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
    try:                                                 # her own name is never a name of a source
        from engine.core import persons
        person = f"{person} {persons.name(persons.speaker())}"
    except Exception:                                    # noqa: BLE001
        pass
    return tools, f"{person} {getattr(loop, 'echo_request', '') or ''}"


def _turn_sources(loop: Any) -> set[int]:
    try:
        registry = loop._services.sources.for_conversation(loop._ctx.conversation_id)
        return {source.number for source in registry.sources.values()}
    except Exception:                                    # noqa: BLE001 -- no registry (a test, a sub-agent): the outputs
        return set()


def found(loop: Any, text: str) -> list[str]:
    """The citation problems of a final answer of a turn that numbered web sources ([] when none, or off)."""
    from engine.agents.loop.capability_check import enabled

    if not enabled(loop._services.settings) or not (CITED.search(text or "") or LABEL.search(text or "")):
        return []
    sources = source_texts([str(item) for item in getattr(loop, "tool_outputs", []) or []])
    numbered = _turn_sources(loop)
    if not sources and not numbered:
        return unsourced(text, _given_numbers(loop))
    known, person = _context(loop)
    return problems(text, sources, numbered, known, person)


def _prose(text: str) -> str:
    """The answer without its code (fenced blocks, `inline`) and links: where a citation marker can be."""
    return HIDDEN.sub(" ", FENCE.sub(" ", str(text or "")))


def _given_numbers(loop: Any) -> set[int]:
    """The [n] blocks the turn's tools or context did give (document excerpts "[1] lease.txt ..."): real sources."""
    request = getattr(loop, "_last_request", None)
    given = [str(item) for item in getattr(loop, "tool_outputs", []) or []]
    given += [str(m.get("content") or "") for m in (request[0] if request else [])
              if isinstance(m, dict) and m.get("role") != "assistant"]
    return {int(n) for text in given for n in GIVEN.findall(text)}


def unsourced(text: str, given: set[int] | None = None) -> list[str]:
    """The markers and labels of an answer in a chat with no numbered source: invented unless `given` ([] = none)."""
    prose = _prose(text)
    found = [f'"[{label.strip()}]" is no source' for label in dict.fromkeys(LABEL.findall(prose))]
    numbers = sorted({int(n) for n in MARKER.findall(prose)} - set(given or ()))
    found += [f"[{n}] is no source: no tool of this chat gave a numbered source" for n in numbers]
    return found[:MAX_NAMED]


def note(found_problems: list[str]) -> str:
    return NOTE.format(problems="; ".join(item.replace('"', "'") for item in found_problems))


def without_invented(text: str, sources: dict[int, str] | None = None, numbered: set[int] | None = None) -> str:
    """The answer without its invented labels and the numbers no source has (the names stay: a reader's affair)."""
    known = set(sources or {}) | set(numbered or set())
    parts = re.split(r"(```.*?(?:```|\Z))", str(text or ""), flags=re.DOTALL)     # code blocks stay as they are
    for index in range(0, len(parts), 2):
        prose = LABEL.sub("", parts[index])
        prose = SPACED_MARKER.sub(lambda match: match[0] if int(match[1]) in known else "", prose)
        parts[index] = re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", prose))
    return "".join(parts)


def cleaned(loop: Any, text: str) -> str:
    sources = source_texts([str(item) for item in getattr(loop, "tool_outputs", []) or []])
    return without_invented(text, sources, _turn_sources(loop))


__all__ = ["cleaned", "found", "note", "problems", "source_texts", "unsourced", "without_invented"]
