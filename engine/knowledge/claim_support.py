"""
Per-claim support of a document answer (Q16-RAG-a): the checks of engine/knowledge/grounding.py that ask whether an
excerpt SAYS what the sentence says, not only whether it uses the same words. Model-free, CPU only, a few ms per answer.

  - number locality: every number of the sentence must sit in an excerpt next to what the sentence ties it to: one of
    the sentence's other numbers or codes near it when there are any, else one of its content words near it (a
    window of WINDOW tokens), and with the same unit (950 euros is not 950 dollars; 2025 is a year, not an amount);
  - dates: a date of the sentence (day and month, the year when both give one) must be a date of the excerpts;
  - names: a capitalised name of the sentence must sit, somewhere in the excerpts, next to what the sentence ties it
    to (same rule as the numbers);
  - negation polarity: a sentence that negates what its closest excerpt sentence affirms, or the other way round.

Content words are only used when the sentence shares the excerpts' wording (lexically covered): an answer in another
language than its documents is checked on numbers, codes and dates only. Each check returns a reason or None.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field

from engine.knowledge.retrieval import STOPWORDS

WINDOW = 8                 # excerpt tokens on each side of a number or a name
CONTEXT = 5                # sentence words, numbers or codes on each side that say what a number or a name is about
PREFIX = 5
MIN_NEGATION_MATCH = 0.34  # the closest excerpt sentence must share at least this share of the content words

RAW = re.compile(r"[€$£%]|[^\W_]+(?:[-.,'’@/][^\W_]+)*")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
WRITTEN_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?")
NUMBER_UNIT = re.compile(r"(\d+)-([^\W\d_]+)")
NUMBER_WORDS = {w: str(i) for i, words in enumerate((
    (), ("one", "uno", "una"), ("two", "due"), ("three", "tre"), ("four", "quattro"), ("five", "cinque"),
    ("six", "sei"), ("seven", "sette"), ("eight", "otto"), ("nine", "nove"), ("ten", "dieci"), ("eleven", "undici"),
    ("twelve", "dodici"))) for w in words}
UNITS = {canonical: names for canonical, names in (
    ("eur", ("€", "eur", "euro", "euros")), ("usd", ("$", "usd", "dollar", "dollars", "dollari", "dollaro")),
    ("gbp", ("£", "gbp", "pound", "pounds", "sterline", "sterlina")),
    ("minute", ("minute", "minutes", "minuti", "minuto", "min")), ("hour", ("hour", "hours", "ore", "ora")),
    ("day", ("day", "days", "giorni", "giorno", "gg")), ("week", ("week", "weeks", "settimana", "settimane")),
    ("month", ("month", "months", "mese", "mesi")), ("year", ("year", "years", "anno", "anni")),
    ("km", ("km", "kilometre", "kilometres", "kilometer", "kilometers", "chilometri", "chilometro")),
    ("mile", ("mile", "miles", "miglia", "miglio")), ("percent", ("%", "percent", "cento")), ("permille", ("mille",)),
    ("thousand", ("thousand", "mila", "k")), ("million", ("million", "millions", "milioni", "mln")))}
UNIT_OF = {name: canonical for canonical, names in UNITS.items() for name in names}
RANGE_WORDS = {"to", "and", "or", "from", "between", "a", "e", "o", "da", "tra", "fra"}
CURRENCY_BEFORE = {"€", "$", "£", "eur", "usd", "gbp"}
MONTHS = {name: number for number, names in enumerate((
    (), ("january", "gennaio"), ("february", "febbraio"), ("march", "marzo"), ("april", "aprile"), ("may", "maggio"),
    ("june", "giugno"), ("july", "luglio"), ("august", "agosto"), ("september", "settembre"), ("october", "ottobre"),
    ("november", "novembre"), ("december", "dicembre"))) for name in names}
MONTH_NAMES = "|".join(sorted(MONTHS, key=len, reverse=True))
DAY_MONTH = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th|°)?\s+({MONTH_NAMES})\b(?:,?\s+(\d{{4}})\b)?")
MONTH_DAY = re.compile(rf"\b({MONTH_NAMES})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}})\b)?")
MONTH_YEAR = re.compile(rf"\b({MONTH_NAMES})\s+(\d{{4}})\b")
BARE_MONTH = re.compile(rf"\b({MONTH_NAMES})\b")
ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
EU_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
# "333 555 0192", "02 9988 7766": a number written in groups, whose groups must keep their order
DIGIT_GROUPS = re.compile(r"(?<![\w.,])\d{2,4}(?: \d{2,4}){1,4}(?!\w|[.,]\d)")
# a paragraph, a table row, a list item or a heading, a sentence: hard-wrapped prose stays one sentence
SENTENCE_BREAK = re.compile(r"\n\s*\n|\n(?=\s*[|*#>-])|(?<=\|)\n|[.!?;](?=\s)")
NEGATION = {"not", "no", "never", "cannot", "neither", "nor", "none", "nothing", "non", "mai", "nessun", "nessuno",
            "nessuna", "niente", "né"}
NEGATION_SCOPE = 4         # a negation covers the next few words ("needs no score calibration" negates no "constant")


@dataclass
class Token:
    text: str              # lowercased
    kind: str              # "number", "code", "word", "symbol"
    value: str = ""        # numbers: the comparable value ("2,760" and "2.760" -> "2760", "4.20" -> "4.2")
    capital: bool = False  # a word written with a capital initial
    digits: int = 0        # numbers: how many digits (a single digit is no anchor)
    start: int = 0         # offset in the text


def number_value(text: str) -> str:
    """The comparable value of a written number: thousands separators dropped, decimals without trailing zeros."""
    groups = re.split(r"[.,]", text)
    if len(groups) == 1:
        return groups[0].lstrip("0") or "0"
    separators = re.findall(r"[.,]", text)
    if len(set(separators)) == 1 and all(len(g) == 3 for g in groups[1:]) and groups[0] != "0":
        whole, decimals = "".join(groups), ""
    else:
        whole, decimals = "".join(groups[:-1]), groups[-1]
    whole, decimals = whole.lstrip("0") or "0", decimals.rstrip("0")
    return f"{whole}.{decimals}" if decimals else whole


def tokens_of(text: str) -> list[Token]:
    result: list[Token] = []
    for match in RAW.finditer(text or ""):
        raw = match.group(0)
        if raw.isalpha():                                                        # most tokens: one plain word
            result.append(Token(raw.lower(), "word", capital=raw[0].isupper(), start=match.start()))
            continue
        lower = raw.lower()
        first = len(result)
        if NUMBER.fullmatch(raw) and not WRITTEN_NUMBER.fullmatch(raw):          # a CSV row: 2024,184.30
            result += [Token(p, "number", number_value(p), digits=sum(c.isdigit() for c in p)) for p in raw.split(",")
                       if p]
        elif NUMBER.fullmatch(raw):
            result.append(Token(lower, "number", number_value(raw), digits=sum(c.isdigit() for c in raw)))
        elif re.fullmatch(r"[\d\-/.,]+", raw):                          # 2025-10-14, 14/10/2025
            result += [Token(p, "number", number_value(p), digits=len(re.sub(r"\D", "", p)))
                       for p in re.findall(r"\d+(?:[.,]\d+)*", raw)]
        elif (pair := NUMBER_UNIT.fullmatch(raw)) and pair.group(2).lower() in UNIT_OF:    # 24-month
            result += [Token(pair.group(1), "number", number_value(pair.group(1)), digits=len(pair.group(1))),
                       Token(pair.group(2).lower(), "word")]
        elif any(c.isdigit() for c in raw):
            result.append(Token(lower, "code"))
        elif raw in "€$£%":
            result.append(Token(raw, "symbol"))
        else:
            for part in re.split(r"[-.,'’@/]", raw):
                if part:
                    result.append(Token(part.lower(), "word", capital=part[0].isupper()))
        for token in result[first:]:
            token.start = match.start()
    for token in result:                                    # "three months": a number for the unit check only
        if token.kind == "word" and token.text in NUMBER_WORDS:
            token.kind, token.value, token.digits = "number", NUMBER_WORDS[token.text], 1
    return result


def _content(token: Token) -> bool:
    return token.text in UNIT_OF or (token.kind == "word" and len(token.text) >= 3 and token.text not in STOPWORDS)


def _key(token: Token) -> str:
    """A content word as compared: a unit by its meaning ("EUR" is "euros"), a word by its first letters."""
    return "unit:" + UNIT_OF[token.text] if token.text in UNIT_OF else token.text[:PREFIX]


def _anchor(token: Token) -> str | None:
    """Numbers (two digits or more) and codes: what ties a number or a name to a fact, in any language."""
    if token.kind == "number" and token.digits >= 2 and not _year_like(token):      # a year ties nothing: everywhere
        return "#" + token.value
    if token.kind == "code":
        return token.text
    return None


def unit_at(tokens: list[Token], index: int) -> str | None:
    """
    The unit written next to the number at index: in the two tokens after it ("7 working days"), after the end of a
    range ("from 920 to 950 euros"), or a currency just before it.
    """
    after = tokens[index + 1:index + 5]
    if len(after) >= 2 and after[0].text in RANGE_WORDS and after[1].kind == "number":
        after = after[2:]                                   # the end of the range carries the unit
    for token in after[:3]:
        if token.text in UNIT_OF:
            return UNIT_OF[token.text]
        if token.kind != "word":
            break
    if index and tokens[index - 1].text in CURRENCY_BEFORE and not _year_like(tokens[index]):     # "EUR 1,200", "€ 90"
        return UNIT_OF[tokens[index - 1].text]
    return None


def _dated(tokens: list[Token], index: int) -> bool:
    """A day or a year written next to a month name ("14 October 2025")."""
    token = tokens[index]
    if not (token.text.isdigit() and (1 <= int(token.text) <= 31 or _year_like(token))):
        return False
    return any(t.text in MONTHS for t in tokens[max(0, index - 1):index + 2])


def _year_like(token: Token) -> bool:
    return token.kind == "number" and len(token.text) == 4 and token.text.isdigit() and 1900 <= int(token.text) <= 2100


def dates_of(text: str, bare_months: bool = False) -> set[tuple[int | None, int, int | None]]:
    """(year or None, month, day or None) of every date written in a text."""
    found: set[tuple[int | None, int, int | None]] = set()
    text = text.lower()                                     # the month patterns are lowercase: faster than IGNORECASE
    for year, month, day in ISO_DATE.findall(text):
        found.add((int(year), int(month), int(day)))
    for day, month, year in EU_DATE.findall(text):
        found.add((int(year), int(month), int(day)))
    if not BARE_MONTH.search(text):
        return {(y, m, d) for y, m, d in found if 1 <= m <= 12 and 1 <= d <= 31}
    for day, month, year in DAY_MONTH.findall(text):
        found.add((int(year) if year else None, MONTHS[month.lower()], int(day)))
    for month, day, year in MONTH_DAY.findall(text):
        found.add((int(year) if year else None, MONTHS[month.lower()], int(day)))
    for month, year in MONTH_YEAR.findall(text):
        found.add((int(year), MONTHS[month.lower()], None))
    if bare_months:                     # an excerpt's "August" (a table row) supports a sentence's "August 2025"
        found |= {(None, MONTHS[m.lower()], None) for m in BARE_MONTH.findall(text)}
    return {(y, m, d) for y, m, d in found if 1 <= m <= 12 and (d is None or 1 <= d <= 31)}


def _same_date(claim: tuple, known: tuple) -> bool:
    (cy, cm, cd), (ky, km, kd) = claim, known
    if cm != km or (cy and ky and cy != ky):
        return False
    if cd is None:                      # "October 2025": that month is written (in that year when a year is given)
        return True
    return kd == cd


@dataclass
class ExcerptView:
    """One excerpt, tokenised once per answer."""
    tokens: list[Token]
    positions: dict[str, list[int]] = field(default_factory=dict)
    anchors: set[str] = field(default_factory=set)
    inline_units: set[str] = field(default_factory=set)    # the units this excerpt writes next to its numbers
    sentences: list[tuple[set[str], int, int]] = field(default_factory=list)     # (content words, first, end token)
    sentence_of: list[int] = field(default_factory=list)             # per token: the index of its sentence
    sentence_anchors: list[set[str]] = field(default_factory=list)
    text: str = ""

    @classmethod
    def of(cls, text: str) -> ExcerptView:
        tokens = tokens_of(text)
        view = cls(tokens, text=text or "")
        for index, token in enumerate(tokens):
            key = "#" + token.value if token.kind == "number" else token.text
            view.positions.setdefault(key, []).append(index)
            if anchor := _anchor(token):
                view.anchors.add(anchor)
            if token.kind == "number" and (unit := unit_at(tokens, index)):
                view.inline_units.add(unit)
        ends = [m.start() for m in SENTENCE_BREAK.finditer(text or "")] + [len(text or "")]
        words: list[set[str]] = [set() for _ in ends]
        view.sentence_anchors = [set() for _ in ends]
        for token in tokens:
            sentence = bisect.bisect_left(ends, token.start)
            view.sentence_of.append(sentence)
            if _content(token):
                words[sentence].add(_key(token))
            elif anchor := _anchor(token):
                view.sentence_anchors[sentence].add(anchor)
        first = {}
        for index, sentence in enumerate(view.sentence_of):
            first.setdefault(sentence, index)
        bounds = sorted(first.items())
        view.sentences = [(words[sentence], begin, bounds[k + 1][1] if k + 1 < len(bounds) else len(tokens))
                          for k, (sentence, begin) in enumerate(bounds) if words[sentence]]
        return view

    def window(self, start: int, length: int = 1) -> list[Token]:
        return self.tokens[max(0, start - WINDOW):start + length + WINDOW]

    def span(self, begin: int, end: int) -> str:
        """The text of the tokens begin..end (end excluded), as the excerpt writes it."""
        stop = self.tokens[end].start if end < len(self.tokens) else len(self.text)
        return self.text[self.tokens[begin].start:stop].strip()


def _context(tokens: list[Token], start: int, length: int = 1, adjacent: bool = False) -> tuple[set[str], set[str]]:
    """
    What the sentence ties the item at start to: its anchors and content words around it (CONTEXT meaningful tokens
    on each side; adjacent: CONTEXT tokens of any kind, what a name is checked against).
    """
    def meaningful(side: list[Token]) -> list[Token]:
        return side[:CONTEXT] if adjacent else [t for t in side if _content(t) or t.kind in ("number", "code")][:CONTEXT]

    around = meaningful(tokens[:start][::-1]) + meaningful(tokens[start + length:])
    anchors = {a for t in around if (a := _anchor(t))}
    words = {_key(t) for t in around if _content(t)}
    return anchors, words


def _located(view: ExcerptView, at: int, length: int, anchors: set[str], words: set[str], use_words: bool) -> bool:
    """
    The occurrence at `at` sits next to what the sentence ties it to: one of its numbers or codes that this excerpt has
    (a comparison across documents ties to numbers of another excerpt), else one of its content words.
    """
    window = view.window(at, length)
    anchors = anchors & view.anchors
    if anchors:                         # near it, or in the same sentence of the excerpt
        return bool(anchors & view.sentence_anchors[view.sentence_of[at]]) or any(_anchor(t) in anchors for t in window)
    if not use_words or not words:
        return True
    return any(_content(t) and _key(t) in words for t in window)


def _number_reason(tokens: list[Token], index: int, views: list[ExcerptView], use_words: bool) -> str | None:
    token = tokens[index]
    unit = unit_at(tokens, index)
    if (token.digits < 2 or _year_like(token) or _dated(tokens, index)) and unit is None:
        return None                     # a lone digit, a year or a day of a date (the dates check covers those)
    anchors, words = _context(tokens, index)
    occurrences = [(view, at) for view in views for at in view.positions.get("#" + token.value, [])]
    if not occurrences:
        # a single digit or a number written in words may be written otherwise in the excerpts: not a finding
        return None if token.digits < 2 else f"{token.text} is in no excerpt"
    located = [(view, at) for view, at in occurrences if _located(view, at, 1, anchors, words, use_words)]
    if not located:
        return f"{token.text} is not next to what the sentence ties it to"
    if unit is None:
        return None
    for view, at in located:
        if _dated(view.tokens, at):                     # the 2 of "2 December" is not "two days"
            continue
        other = unit_at(view.tokens, at)
        # a number written without a unit supports one with a unit unless the excerpt writes that unit next to its
        # numbers elsewhere (a table gives its units in a header; "14" in "Via Garibaldi 14" is not "14 euro")
        if other == unit or (other is None and unit not in view.inline_units and not _year_like(view.tokens[at])):
            return None
    return f"{token.text} {unit}: the excerpts give it another unit"


def _names(tokens: list[Token]) -> list[tuple[int, int]]:
    """(start, length) of the capitalised names of a sentence (a single capitalised first word is no name)."""
    def capital(token: Token) -> bool:                      # a month is a date, not a name
        return token.kind == "word" and token.capital and token.text not in MONTHS

    found, index = [], 0
    while index < len(tokens):
        if capital(tokens[index]):
            end = index
            while end + 1 < len(tokens) and capital(tokens[end + 1]):
                end += 1
            length = end - index + 1
            if (index > 0 or length > 1) and (length > 1 or len(tokens[index].text) > 3):
                found.append((index, length))
            index = end + 1
        else:
            index += 1
    return found


def _name_occurrences(view: ExcerptView, words: list[str]) -> list[int]:
    return [at for at in view.positions.get(words[0], [])
            if [t.text for t in view.tokens[at:at + len(words)]] == words]


def _name_reason(tokens: list[Token], start: int, length: int, views: list[ExcerptView], use_words: bool) -> str | None:
    words = [t.text for t in tokens[start:start + length]]
    occurrences = [(view, at) for view in views for at in _name_occurrences(view, words)]
    if not occurrences:
        if length > 1:                                       # "Reading-German": each word on its own
            for offset in range(length):
                if reason := _name_reason(tokens, start + offset, 1, views, use_words):
                    return reason
        return None                                          # a name the excerpts do not have: the lexical test's job
    anchors, _ = _context(tokens, start, length, adjacent=True)
    if not anchors:                     # a name is checked against the numbers and codes the sentence ties it to
        return None
    if any(_located(view, at, length, anchors, set(), False) for view, at in occurrences):
        return None
    return f"{' '.join(words)} is not next to what the sentence ties it to"


def _negates(tokens: list[Token], words: set[str]) -> bool:
    """A negation whose scope (the next NEGATION_SCOPE tokens) holds one of these content words."""
    for index, token in enumerate(tokens):
        marker = token.text in NEGATION or (token.text == "t" and index and tokens[index - 1].text.endswith("n"))
        if marker and any(_content(t) and _key(t) in words for t in tokens[index + 1:index + 1 + NEGATION_SCOPE]):
            return True
    return False


def _negation_reason(tokens: list[Token], views: list[ExcerptView]) -> str | None:
    words = {_key(t) for t in tokens if _content(t)}
    if not words:
        return None
    scored = [(len(words & excerpt_words) / len(words), view, begin, end) for view in views
              for excerpt_words, begin, end in view.sentences]
    if not scored:
        return None
    best = max(score for score, *_ in scored)
    if best < MIN_NEGATION_MATCH:
        return None
    negated = _negates(tokens, words)
    if any(_negates(view.tokens[begin:end], words) == negated for score, view, begin, end in scored if score >= best - 0.1):
        return None
    return "the closest excerpt says the opposite" if negated else "the closest excerpt negates it"


def closest_sentences(sentence: str, views: list[ExcerptView], count: int, context: int = 0,
                      ties_only: bool = False) -> list[str]:
    """
    The excerpt sentences closest to a sentence (the premises of the NLI stage, engine/knowledge/claim_nli.py): ranked
    by the share of its content words they hold plus the share of its numbers and codes; at most count, best first.
    context: each one with that many sentences of its excerpt before and after it. ties_only: only the sentences tied
    with the best score (equally close: which one comes first is only the excerpts' order).
    """
    tokens = tokens_of(sentence)
    words = {_key(t) for t in tokens if _content(t)}
    anchors = {a for t in tokens if (a := _anchor(t))}
    if not words and not anchors:
        return []
    scored = []
    for view in views:
        for position, (excerpt_words, begin, _) in enumerate(view.sentences):
            shared = len(words & excerpt_words) / len(words) if words else 0.0
            tied = len(anchors & view.sentence_anchors[view.sentence_of[begin]]) / len(anchors) if anchors else 0.0
            if shared or tied:
                scored.append((shared + tied, view, position))
    scored.sort(key=lambda item: -item[0])                       # stable: equal scores keep the excerpts' order
    if ties_only and scored:
        scored = [item for item in scored if item[0] >= scored[0][0] - 1e-9]
    found = []
    for _, view, position in scored[:max(0, count)]:
        first, last = max(0, position - context), min(len(view.sentences) - 1, position + context)
        found.append(view.span(view.sentences[first][1], view.sentences[last][2]))
    return found


def unsupported_reason(sentence: str, views: list[ExcerptView], known: tuple[set, set], lexically_covered: bool) -> str | None:
    """
    Why the excerpts do not support this sentence, or None. known: (dates, digit groups) of the excerpts, from views_of;
    lexically_covered: the sentence shares the excerpts' wording.
    """
    known_dates, known_groups = known
    tokens = tokens_of(sentence)
    for group in DIGIT_GROUPS.findall(sentence):
        if re.sub(r"\D", "", group) not in known_groups:
            return f"{group}: the excerpts write no such number"
    for date in dates_of(sentence):
        if not any(_same_date(date, known) for known in known_dates):
            return "a date the excerpts do not give"
    for index, token in enumerate(tokens):
        if token.kind == "number" and (reason := _number_reason(tokens, index, views, lexically_covered)):
            return reason
    for start, length in _names(tokens):
        if reason := _name_reason(tokens, start, length, views, lexically_covered):
            return reason
    if lexically_covered:
        return _negation_reason(tokens, views)
    return None


def views_of(texts: list[str]) -> tuple[list[ExcerptView], tuple[set, set]]:
    """The excerpts tokenised once, and what they give whole: (their dates, their digit groups such as phone numbers)."""
    views = [ExcerptView.of(text) for text in texts]
    dates: set = set()
    groups: set = set()
    for text in texts:
        dates |= dates_of(text, bare_months=True)
        groups |= {re.sub(r"\D", "", group) for group in DIGIT_GROUPS.findall(text)}
    return views, (dates, groups)
