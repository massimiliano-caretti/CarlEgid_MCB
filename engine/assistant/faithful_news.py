"""
Faithful news: an AppliCE made from the news says only what the headlines say (the owner, 2026-12-14: asked for
today's news in an AppliCE, the 9B wrote "the government is stuck" for a headline about the opposition and added
details no headline had; "distorcono ed inventano una realtà").

The headlines read in a chat (news_headlines, engine/domains/humanities/society/main_tools.py) are remembered here for
an hour. When an AppliCE is published in a turn about news (factual_requests.about_news), its Markdown is checked line
by line against them (artifact_publish, engine/tools/artifacts/artifact_publish.py):

  - a list item or paragraph that tells a headline with words the headline does not have is replaced by the headline
    itself, written by the code: title, outlet, time, link;
  - a list item or paragraph that matches no headline, yet names people, places or events, is removed: nothing the
    sources did not say stays in the AppliCE;
  - headings, short lines, the sources' list and lines with a headline's link stay as they are.

The tool result names every change, so the model tells the user. Deterministic: no second model pass, no wait.

    remember(conversation_id, headlines)   after news_headlines
    recent(conversation_id)                the headlines of the last hour ([] none)
    faithful(markdown, headlines)          (the checked Markdown, [changes])
    READING_NOTE                           the line news_headlines puts above its list (model-facing)
"""

from __future__ import annotations

import html
import re
import time
import unicodedata
from dataclasses import dataclass

KEEP_S = 3600.0                       # the headlines of the last hour count (a turn on the 9B lasts minutes)
MATCH = 0.5                           # share of a headline's words a line must repeat to be telling it
TOLD = 0.25                           # less, yet naming people or places: it tells that story, distorted
EXTRA_WORDS = 3                       # words of its own beyond the headline: the line embellishes it
MAX_CHATS = 64

READING_NOTE = ("Report these headlines with their own words only: copy each title as written, with its outlet, "
                "time and link; you may group them under topic headings. Never add facts, people, causes, numbers "
                "or details a title does not state, and never say more than the title says.")

# Words that carry no fact (articles, prepositions, connectives) in the interface languages, 4 letters and more
STOP = frozenset("""
della delle dello degli dalla dalle dallo dagli nella nelle nello negli sulla sulle sullo sugli alla alle allo agli
come dopo prima contro sono stato stata stati state essere anche ancora quando dove perché perche questo questa
questi queste quello quella quelli quelle loro tutti tutto tutte oggi ieri domani notizie notizia secondo mentre
verso senza sotto sopra dell nell sull dall all ecco principali tema temi fonte fonti articolo titolo cosa
with from that this these those their there about after before against into over under have been were will
would could should today yesterday news according while what when where which also more than
avec dans pour sont entre après avant selon cette leurs aujourd mais
para sobre entre desde según este esta estos estas pero como hoy
über nach gegen sind wurde werden heute einer eines dieser diese nicht
""".split())

_LINK = re.compile(r"https?://[^\s)\]>]+")
_ITEM = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.*)$")
# A line that lists the sources ("Fonti: ...", "Sources: ...") names outlets, not facts
_SOURCES = re.compile(r"^[*_\s]*(?:fonti|fonte|sources?|quellen?|fuentes?|fontes?|источник\w*|来源|出典)\b", re.IGNORECASE)
_NAME = re.compile(r"(?<![.!?:]\s)(?<!^)\b[A-ZÀ-ÖØ-Þ][\w'’-]{2,}")


@dataclass(frozen=True)
class Headline:
    title: str
    source: str = ""
    when: str = ""
    link: str = ""

    def line(self) -> str:
        """The headline as the code writes it: title, outlet, time, link."""
        where = ", ".join(part for part in (self.source, self.when) if part)
        return f"**{html.unescape(self.title)}**" + (f" — {where}" if where else "") + (f" ([link]({self.link}))" if self.link else "")


_seen: dict[str, tuple[float, list[Headline]]] = {}


def remember(conversation_id: str, headlines: list[Headline]) -> None:
    """Keeps the headlines just read in this chat (added to those of the last hour)."""
    if not conversation_id or not headlines:
        return
    known = recent(conversation_id)
    links = {item.link for item in headlines}
    _seen[conversation_id] = (time.monotonic(), [*headlines, *(item for item in known if item.link not in links)])
    while len(_seen) > MAX_CHATS:
        _seen.pop(min(_seen, key=lambda key: _seen[key][0]))


def recent(conversation_id: str) -> list[Headline]:
    found = _seen.get(conversation_id or "")
    if not found or time.monotonic() - found[0] > KEEP_S:
        return []
    return list(found[1])


def _plain(text: str) -> str:
    text = _LINK.sub(" ", html.unescape(text))
    text = re.sub(r"\[(\d+)\]", " ", text)                        # citation numbers
    text = re.sub(r"[*_`#>]|\[|\]|\(|\)", " ", text)
    return unicodedata.normalize("NFC", text)


def words(text: str) -> set[str]:
    """The words that carry facts: 4 letters and more (numbers of any length), stop words out, lower case."""
    found = re.findall(r"[^\W_]+", _plain(text).lower())
    return {word for word in found if (len(word) >= 4 or word.isdigit()) and word not in STOP}


def _best(text: str, headlines: list[Headline]) -> tuple[Headline | None, float]:
    own = words(text)
    best, share = None, 0.0
    for item in headlines:
        title = words(item.title)
        if title:
            found = len(own & title) / len(title)
            if found > share:
                best, share = item, found
    return best, share


def _names(text: str, outlets: set[str] = frozenset()) -> int:
    """How many capitalised words stand inside the sentence (people, places, teams), not at its start; the outlets'
    own names (a line listing the sources) do not count."""
    return sum(1 for name in _NAME.findall(_plain(text).strip()) if name.lower() not in outlets)


def faithful(markdown: str, headlines: list[Headline]) -> tuple[str, list[str]]:
    """The Markdown with every line about the news told with the headline's own words (see the module docstring),
    and the changes made, one short line each."""
    if not headlines or not markdown:
        return markdown, []
    links = {item.link for item in headlines if item.link}
    outlets = {word.lower() for item in headlines for word in re.findall(r"[^\W_]+", item.source)}
    out: list[str] = []
    changes: list[str] = []
    for line in markdown.split("\n"):
        stripped = line.strip()
        item = _ITEM.match(line)
        body = item.group(2) if item else stripped
        if (not stripped or stripped.startswith(("#", "|", "!", "<", "```", ">")) or len(body.split()) < 6
                or any(link in line for link in links) or _SOURCES.match(body)):
            out.append(line)
            continue
        found, share = _best(body, headlines)
        prefix = f"{item.group(1)}- " if item else ""
        if found is not None and share >= MATCH:
            extra = words(body) - words(found.title) - words(found.source)
            if len(extra) >= EXTRA_WORDS:
                out.append(prefix + found.line())
                changes.append(f"replaced by its headline (it added: {', '.join(sorted(extra)[:6])}): {html.unescape(found.title)}")
            else:
                out.append(line)
            continue
        if not _names(body, outlets):              # no people, places or events named (or only the outlets)
            out.append(line)
        elif found is not None and share >= TOLD:  # it tells that story with facts of its own: the headline instead
            out.append(prefix + found.line())
            changes.append(f"replaced by its headline (it said: {' '.join(body.split())[:100]}): {html.unescape(found.title)}")
        else:
            changes.append(f"removed, no headline says it: {' '.join(body.split())[:120]}")
    return "\n".join(out), changes


def result_note(changes: list[str]) -> str:
    """The lines added to artifact_publish's result (model-facing) when lines were changed."""
    if not changes:
        return ""
    return ("\nFaithful news: lines that went beyond the headlines were changed (the AppliCE says only what the "
            "sources say):\n" + "\n".join(f"- {change}" for change in changes[:12]) +
            "\nTell the user in one sentence that some lines were set back to the sources' own headlines.")


__all__ = ["Headline", "READING_NOTE", "faithful", "recent", "remember", "result_note", "words"]
