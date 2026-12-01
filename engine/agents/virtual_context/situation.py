"""
The SITUATION MODEL of a personal conversation (TODO_PERSONALITY R15.1, setting personality.situation_model, OFF by
default: off, nothing here runs and every prompt, note and saved state is byte-identical).

WHY
  A long chat outgrows num_ctx: the oldest messages leave the window and reach the model only through the progressive
  summary of the short-term memory (engine/memory/short_term_memory.py), written by a small model. That summary is
  LOSSY: in a very long test chat it lost a key fact told at the start (a date and a place) and the model answered
  that it had never been mentioned. The situation model keeps such
  facts OUTSIDE the lossy summary, by rules, in the person's own words.

SCIENCE
  Situation models (Zwaan & Radvansky 1998): readers and listeners keep a model of WHO, WHAT, WHEN, WHERE, the goals
  and the causes of what they hear, not its words; ESTABLISHED. Event segmentation (Zacks et al. 2007): experience is
  cut into events at changes of time, place, goal or topic, and the boundaries are what memory keeps best; ESTABLISHED.
  The cue lists and the weights below are OUR modelling choices (documented as such, situation_words.py).

WHAT IT KEEPS (rules only, no model call, no new storage: rebuilt from the stored messages, cached in memory)
  - KEY FACTS told by the person: a sentence of theirs scored by its cues (a "remember this" cue, a relation, a life
    event / appointment / health word, a date, a clock time, a name, the first person); at least FACT_MIN_SCORE.
  - GOALS in the person's words ("I want to", "devo"...), the latest MAX_GOALS.
  - PROMISES: a commitment of the assistant ("I'll remind you", "me lo segno") or a request to remember / remind;
    open until a later message says it is done (a DONE cue sharing a third of its content words). In the turn note an
    item said hours before the person's latest message says when, and a day it named that is past (said_when.py).
  - OPEN QUESTIONS: a question of the person the assistant put off (a deferral cue in the next answer) or the person
    left open ("think about it"); closed by a later answer sharing a third of its content words.
  - SEGMENTS (event segmentation): a new part starts at a pause of TIME_SHIFT_S, an explicit change of topic, a new
    goal, or a message sharing no content word with the last ones of a part already MIN_SEGMENT_USER messages long.
    Each part has a record line: when, how many messages, its main words, the names, the goals, the mood (the
    Presence agent's affect cues, engine/domains/everyday/presence/tone.py).

WHERE IT GOES (the prompt-cache contract)
  - pinned(): the record of the part of the chat OUTSIDE the window (the messages the window dropped), appended to the
    conversation summary in the stable prompt (transcripts.prepare_summary). It is a function of the dropped messages
    only, so it changes exactly when the summary may change (the window's cut moves), never between turns otherwise:
    the oldest segments are REPLACED BY THEIR RECORD instead of being lost in the summary or truncated by Ollama.
    Its room (PIN_TOKENS) is reserved in the window's budget only while the setting is on.
  - for_turn(): the situation NOW (the current part, goals, open promises and questions, the mood arc) in the TURN
    NOTE, and only on a turn where it changed: the earlier notes stay in the window as they were sent.
  - counts_for(): numbers and kinds only, for the self (shared_memory.turn_shared, personal turns): never text.
  Personal turns only: never a coding, plan or unattended autonomous turn, never a network user's.
"""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from engine.agents.virtual_context import said_when
from engine.agents.virtual_context import situation_words as words
from engine.llm.context.context_builder import estimate_text_tokens
from engine.core.service_views import ConversationStorage
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

SETTING = "situation_model"
FACT_MIN_SCORE = 3.0                    # a sentence of the person with at least this score is a key fact
WEIGHTS = {"remember": 3.0, "event": 1.5, "date": 1.5, "relation": 1.0, "time": 1.0, "name": 0.5, "first": 0.5}
MAX_NAME_SCORE = 1.0                    # names add at most this much
TIME_SHIFT_S = 3 * 3600.0               # a pause this long opens a new part
MIN_SEGMENT_USER = 4                    # a lexical change of topic opens a part only after this many person messages
MIN_SHIFT_WORDS = 5                     # ...and only for a message with at least this many content words
RECENT_USER = 3                         # ...compared with the last messages of the part
MAX_GOALS = 3
MAX_OPEN = 3                            # open promises / questions in the turn note
FACT_CHARS, ITEM_CHARS = 220, 160
PIN_TOKENS = 400                        # room of the pinned record in the stable prompt (reserved only while on)
TURN_NOTE_CHARS = 700
MAX_CACHED = 256
STEM_CHARS = 6                          # crude stem: the first letters of a word (see stems)

PINNED_TITLE = ("### Kept by rules from the earlier part (the person's own words; when the summary above differs or "
                "is silent, these are right)")
FACTS_TITLE = "Facts the person told:"
PROMISES_TITLE = "Promises made then:"
QUESTIONS_TITLE = "Questions of theirs left open then:"
PARTS_TITLE = "Parts of the conversation:"
TURN_TITLE = "[Situation of this conversation, kept by rules]"
SHIFT_WORDS = {"time": "they came back after a pause", "topic": "a new topic", "goal": "a new goal"}

SENTENCE = re.compile(r"(?<=[.!?;])\s+|(?<=[。！？])|\n+")
TOKEN = re.compile(r"[^\W\d_][\w'-]*", re.UNICODE)
ELISION = re.compile(r"^\w{1,3}'")                # an elided article or pronoun: l', d', j', qu'
CAPITALISED = re.compile(r"(?<![\w'-])[A-ZÀ-ÖØ-ÞĀ-Ž][\w'-]+")


@dataclass
class Fact:
    seq: float
    at: str
    text: str
    score: float


@dataclass
class Item:
    seq: float
    at: str
    text: str
    kind: str                            # promise | asked | question
    open: bool = True


@dataclass
class Segment:
    index: int
    first_seq: float
    last_seq: float
    start_at: str
    shift: str                           # start | time | topic | goal
    words: Counter = field(default_factory=Counter)
    recent: list = field(default_factory=list)       # content words of its last person messages
    names: list = field(default_factory=list)
    facts: list = field(default_factory=list)
    goals: list = field(default_factory=list)
    upset: float = 0.0
    playful: float = 0.0
    user_messages: int = 0
    messages: int = 0

    def mood(self) -> str:
        if self.upset >= 0.3 and self.upset >= self.playful:
            return "upset"
        return "light" if self.playful >= 0.3 else ""


@dataclass
class Situation:
    segments: list = field(default_factory=list)
    items: list = field(default_factory=list)
    last_user_seq: float | None = None

    def open(self, kinds: tuple[str, ...]) -> list[Item]:
        return [item for item in self.items if item.open and item.kind in kinds]

    def facts(self) -> list[Fact]:
        return [fact for segment in self.segments for fact in segment.facts]

    def goals(self) -> list[str]:
        return [goal for segment in self.segments for goal in segment.goals][-MAX_GOALS:]


# -- reading the messages ------------------------------------------------------------------------------------------

def _turns(messages: list[dict]) -> list[dict]:
    """The person's and the assistant's visible words (tool results, tool calls and step notes are not a situation)."""
    found = []
    for index, message in enumerate(messages or []):
        role, text = message.get("role"), str(message.get("content") or "").strip()
        if role not in ("user", "assistant") or not text or message.get("step_note"):
            continue
        found.append({"seq": message.get("seq", index + 1), "role": role, "text": text,
                      "at": str(message.get("created_at") or "")})
    return found


def sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE.split(text or "") if part and part.strip()]


def content_words(text: str) -> set[str]:
    """The words that carry content (no function word, no elided article: "l'appuntamento" -> "appuntamento")."""
    found = (ELISION.sub("", match.group(0).lower()) for match in TOKEN.finditer(text or ""))
    return {token for token in found if len(token) >= 3 and token not in words.STOP}


def stems(found: set[str]) -> set[str]:
    """A crude multilingual stem (the first STEM_CHARS letters): "chiamare" and "chiamato" are the same word here."""
    return {word[:STEM_CHARS] for word in found}


def _names(sentence: str) -> list[str]:
    """Capitalised words that do not start the sentence (people, places, firms): the who / where."""
    found = []
    for match in CAPITALISED.finditer(sentence):
        if match.start() == 0 or sentence[:match.start()].rstrip().endswith((":", ".", "!", "?", '"', "«")):
            continue
        name = match.group(0)
        if name.lower() not in words.STOP and not words.MONTHS_RE.fullmatch(name):
            found.append(name)
    return found


def score(sentence: str) -> float:
    """The key-fact score of a sentence of the person (see WEIGHTS)."""
    total = 0.0
    total += WEIGHTS["remember"] if words.REMEMBER_RE.search(sentence) else 0.0
    total += WEIGHTS["event"] if words.EVENTS_RE.search(sentence) else 0.0
    total += WEIGHTS["date"] if (words.MONTHS_RE.search(sentence) or words.DATE_DIGITS.search(sentence)) else 0.0
    total += WEIGHTS["relation"] if words.RELATIONS_RE.search(sentence) else 0.0
    total += WEIGHTS["time"] if words.TIME_DIGITS.search(sentence) else 0.0
    total += min(MAX_NAME_SCORE, WEIGHTS["name"] * len(_names(sentence)))
    total += WEIGHTS["first"] if words.FIRST_PERSON_RE.search(sentence) else 0.0
    return round(total, 2)


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _seconds(at: str) -> float | None:
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp() if at else None
    except ValueError:
        return None


def _shares(item_words: set[str], other: set[str]) -> bool:
    """A later message is about the item: it shares at least a third of its content words (at least one)."""
    item_stems = stems(item_words)
    return bool(item_stems) and len(item_stems & stems(other)) >= max(1, math.ceil(len(item_stems) / 3))


def _affect(text: str) -> dict:
    try:
        from engine.domains.everyday.presence import tone
        return tone.affect_cues(text)
    except Exception:                            # the mood is a help: never breaks the record
        return {}


# -- building the model --------------------------------------------------------------------------------------------

def _shift(segment: Segment, turn: dict, previous_at: str, found: set[str], goals: list[str]) -> str:
    """Why the person's message opens a new part ("" = it does not; `goals`: the conversation's latest goals)."""
    before, now = _seconds(previous_at), _seconds(turn["at"])
    if before is not None and now is not None and now - before >= TIME_SHIFT_S:
        return "time"
    head = turn["text"][:60]
    if words.SHIFTS_RE.search(head):
        return "topic"
    goal = words.GOALS_RE.search(turn["text"])
    if goal and goals and segment.user_messages >= 2 and \
            not any(stems(content_words(old)) & stems(found) for old in goals):
        return "goal"
    recent = set().union(*segment.recent) if segment.recent else set()
    if segment.user_messages >= MIN_SEGMENT_USER and len(found) >= MIN_SHIFT_WORDS and not (recent & stems(found)):
        return "topic"
    return ""


def build(messages: list[dict]) -> Situation:
    """The situation model of a conversation's messages (deterministic: the same messages, the same model)."""
    situation = Situation()
    turns = _turns(messages)
    segment: Segment | None = None
    previous_at = ""
    for position, turn in enumerate(turns):
        found = content_words(turn["text"])
        if turn["role"] == "user":
            reason = "start" if segment is None else _shift(segment, turn, previous_at, found, situation.goals())
            if reason:
                segment = Segment(len(situation.segments) + 1, turn["seq"], turn["seq"], turn["at"], reason)
                situation.segments.append(segment)
            _read_user(situation, segment, turn, found, turns[position + 1:position + 2])
            situation.last_user_seq = turn["seq"]
        elif segment is None:                    # an assistant greeting before the person wrote
            continue
        else:
            _read_assistant(situation, turn, found)
        segment.last_seq, segment.messages = turn["seq"], segment.messages + 1
        previous_at = turn["at"] or previous_at
    return situation


def _read_user(situation: Situation, segment: Segment, turn: dict, found: set[str], following: list[dict]) -> None:
    text = turn["text"]
    segment.user_messages += 1
    segment.words.update(found)
    segment.recent = (segment.recent + [stems(found)])[-RECENT_USER:]
    cues = _affect(text)
    segment.upset, segment.playful = (max(segment.upset, float(cues.get("upset") or 0)),
                                      max(segment.playful, float(cues.get("playful") or 0)))
    _close(situation, found, done=bool(words.DONE_RE.search(text)), answered=False)
    left_open = bool(words.LEFT_OPEN_RE.search(text))
    deferred = bool(following and following[0]["role"] == "assistant"
                    and words.DEFERRALS_RE.search(following[0]["text"]))
    for sentence in sentences(text):
        for name in _names(sentence):
            if name not in segment.names:
                segment.names.append(name)
        value = score(sentence)
        if value >= FACT_MIN_SCORE:
            segment.facts.append(Fact(turn["seq"], turn["at"], _clip(sentence, FACT_CHARS), value))
        if words.GOALS_RE.search(sentence) and value < FACT_MIN_SCORE:      # a fact to keep is not a goal
            segment.goals = (segment.goals + [_clip(sentence, ITEM_CHARS)])[-MAX_GOALS:]
        if words.ASKED_RE.search(sentence):
            situation.items.append(Item(turn["seq"], turn["at"], _clip(sentence, ITEM_CHARS), "asked"))
        if sentence.rstrip().endswith(("?", "？")) and (left_open or deferred):
            situation.items.append(Item(turn["seq"], turn["at"], _clip(sentence, ITEM_CHARS), "question"))


def _read_assistant(situation: Situation, turn: dict, found: set[str]) -> None:
    deferring = bool(words.DEFERRALS_RE.search(turn["text"]))
    _close(situation, found, done=bool(words.DONE_RE.search(turn["text"])), answered=not deferring,
           before=turn["seq"])
    for sentence in sentences(turn["text"]):
        if words.promised(sentence):
            situation.items.append(Item(turn["seq"], turn["at"], _clip(sentence, ITEM_CHARS), "promise"))


def _close(situation: Situation, found: set[str], done: bool, answered: bool, before: float | None = None) -> None:
    """A later message closes what it is about: a promise / request said done, a question answered."""
    for item in situation.items:
        if not item.open or (before is not None and item.seq >= before):
            continue
        about = _shares(content_words(item.text), found)
        if about and ((item.kind in ("promise", "asked") and done) or (item.kind == "question" and answered)):
            item.open = False


# -- rendering -----------------------------------------------------------------------------------------------------

def _date(at: str) -> str:
    """The LOCAL day of a stored (UTC) timestamp: at 00:30 local the UTC day is still yesterday (review 2026-10-29)."""
    from engine.core.awareness.time_awareness import parse_iso_to_local

    if not (len(at) >= 10 and at[4:5] == "-"):
        return ""
    moment = parse_iso_to_local(at)
    return moment.date().isoformat() if moment is not None else at[:10]


def record_line(segment: Segment) -> str:
    """One part of the conversation in one line (its record replaces it once it leaves the window)."""
    head = ", ".join(part for part in (_date(segment.start_at), f"{segment.messages} messages",
                                      SHIFT_WORDS.get(segment.shift, "")) if part)
    parts = []
    main = [word for word, _ in segment.words.most_common(4)]
    if main:
        parts.append("about " + ", ".join(main))
    if segment.names:
        parts.append("names " + ", ".join(segment.names[:4]))
    if segment.goals:
        parts.append(f"their goal \"{_clip(segment.goals[-1], 90)}\"")
    if segment.mood():
        parts.append(f"they were {segment.mood()}")
    return _clip(f"- Part {segment.index} ({head}): " + ("; ".join(parts) or "small talk"), 260)


def _dated(at: str, text: str) -> str:
    date = _date(at)
    return f"- ({date}) \"{text}\"" if date else f"- \"{text}\""


def pinned(dropped: list[dict], max_tokens: int = PIN_TOKENS) -> str:
    """
    The record of the messages the window dropped (the stable prompt, after the summary): key facts first (by score),
    then the promises and the questions still open within that part, then the parts' record lines (those with a fact,
    a goal, a mood or a pause first) while they fit max_tokens. "" = no fact, promise or open question to keep.
    """
    situation = build(dropped)
    facts = sorted(situation.facts(), key=lambda fact: (-fact.score, fact.seq))
    sections: dict[str, list[tuple[float, str]]] = {FACTS_TITLE: [], PROMISES_TITLE: [], QUESTIONS_TITLE: [],
                                                     PARTS_TITLE: []}
    candidates = [(FACTS_TITLE, fact.seq, _dated(fact.at, fact.text)) for fact in facts]
    candidates += [(PROMISES_TITLE, item.seq, _dated(item.at, item.text))
                   for item in situation.open(("promise", "asked"))]
    candidates += [(QUESTIONS_TITLE, item.seq, _dated(item.at, item.text)) for item in situation.open(("question",))]
    parts = sorted(situation.segments, key=lambda segment: (not (segment.facts or segment.goals or segment.mood()
                                                                 or segment.shift == "time"), segment.first_seq))
    candidates += [(PARTS_TITLE, segment.first_seq, record_line(segment)) for segment in parts]   # telling ones first
    used = estimate_text_tokens(PINNED_TITLE) + 8
    for title, seq, line in candidates:
        cost = estimate_text_tokens(line) + (0 if sections[title] else estimate_text_tokens(title))
        if used + cost > max_tokens:
            continue
        sections[title].append((seq, line))
        used += cost
    if not any(sections[FACTS_TITLE] + sections[PROMISES_TITLE] + sections[QUESTIONS_TITLE]):
        return ""
    lines = [PINNED_TITLE]
    for title, found in sections.items():
        if found:
            lines += [title, *(line for _, line in sorted(found, key=lambda pair: pair[0]))]
    return "\n".join(lines)


def turn_block(messages: list[dict]) -> str:
    """The situation now, for the turn note ("" = nothing worth a line): the part, goals, open items, the mood arc."""
    situation = build(messages)
    if not situation.segments:
        return ""
    current = situation.segments[-1]
    lines = []
    if len(situation.segments) > 1:
        shift = SHIFT_WORDS.get(current.shift, "") if current.first_seq == situation.last_user_seq else ""
        lines.append(f"- Part {current.index} of the conversation" + (f": {shift} with this message" if shift else ""))
    goals = situation.goals()
    if goals:
        lines.append("- Their goals: " + "; ".join(f"\"{_clip(goal, 90)}\"" for goal in goals))
    promises = situation.open(("promise", "asked"))[-MAX_OPEN:]
    questions = situation.open(("question",))[-MAX_OPEN:]
    latest = next((turn["at"] for turn in reversed(_turns(messages)) if turn["role"] == "user"), "")

    def quoted(item: Item) -> str:           # an older item says when it was said, and a day it named now past
        return f"\"{_clip(item.text, 90)}\"{said_when.said_words(item.text, item.at, latest)}"
    if promises:
        lines.append("- Still open, your promise: " + "; ".join(quoted(item) for item in promises))
    if questions:
        lines.append("- Still open, their question: " + "; ".join(quoted(item) for item in questions))
    arc = [mood for mood in (segment.mood() or "calm" for segment in situation.segments)]
    arc = [mood for index, mood in enumerate(arc) if index == 0 or mood != arc[index - 1]]
    if any(mood != "calm" for mood in arc):
        lines.append("- Their mood across the conversation: " + " -> ".join(arc[-4:]))
    if not lines:
        return ""
    return _clip_lines([TURN_TITLE, *lines], TURN_NOTE_CHARS)


def _clip_lines(lines: list[str], limit: int) -> str:
    kept, size = [], 0
    for line in lines:
        if size + len(line) + 1 > limit:
            break
        kept.append(line)
        size += len(line) + 1
    return "\n".join(kept) if len(kept) > 1 else ""


def counts(situation: Situation) -> dict:
    """For the self: numbers and kinds only, never a word of the conversation."""
    current = situation.segments[-1] if situation.segments else None
    shift = current.shift if current is not None and current.first_seq == situation.last_user_seq \
        and current.shift != "start" else ""
    return {"segments": len(situation.segments), "shift": shift, "facts": len(situation.facts()),
            "promises": len(situation.open(("promise", "asked"))), "questions": len(situation.open(("question",)))}


# -- the product's side --------------------------------------------------------------------------------------------

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "personality", None), SETTING, False))


def applies(settings: Any, request: Any, coding: bool, plan: bool) -> bool:
    """A personal turn with the setting on: never coding, plan, an unattended autonomous run or a network user."""
    if not enabled(settings) or coding or plan:
        return False
    from engine.assistant.language.turn_owner import network_turn

    unattended = getattr(request, "autonomous", False) and not getattr(request, "callback", None)
    return not (unattended or network_turn(request))


_cache: "OrderedDict[str, tuple[tuple, Situation | str]]" = OrderedDict()
_cache_lock = threading.Lock()                   # for_turn runs in a worker thread (PERF1)
_MISSING = object()


def _stamp(messages: list[dict]) -> tuple:
    last = messages[-1] if messages else {}
    return len(messages), last.get("id"), last.get("seq"), len(str(last.get("content") or ""))


def _peek(key: str, messages: list[dict]) -> Any:
    """The value kept for exactly these messages, else _MISSING (the cache unchanged)."""
    with _cache_lock:
        found = _cache.get(key)
    return found[1] if found is not None and found[0] == _stamp(messages) else _MISSING


def _cached(key: str, messages: list[dict], make) -> Any:
    stamp = _stamp(messages)
    with _cache_lock:
        found = _cache.get(key)
        if found is not None and found[0] == stamp:
            _cache.move_to_end(key)
            return found[1]
    value = make(messages)
    with _cache_lock:
        _cache[key] = (stamp, value)
        while len(_cache) > MAX_CACHED:
            _cache.popitem(last=False)
    return value


def _messages(services: ConversationStorage, conversation_id: str | None) -> list[dict]:
    if not conversation_id:
        return []
    return chat_messages(services, conversation_id)


def for_turn(services: ConversationStorage, request: Any, conversation_id: str | None, coding: bool, plan: bool) -> str:
    """
    The situation block of the turn note ("" when off, not a personal turn, or unchanged since the person's previous
    message: that turn's note already carries it). Never raises.
    """
    try:
        if not applies(getattr(services, "settings", None), request, coding, plan):
            return ""
        messages = _messages(services, conversation_id)
        users = [index for index, message in enumerate(messages) if message.get("role") == "user"
                 and not message.get("step_note")]
        key = f"{conversation_id}:turn"
        before = ""
        if len(users) >= 2:                      # the previous turn's block, when it was made on these messages
            earlier = messages[:users[-2] + 1]
            before = _peek(key, earlier)
            before = turn_block(earlier) if before is _MISSING else before
        now = _cached(key, messages, turn_block)
        return now if now != before else ""
    except Exception as exc:
        logger.warning("Situation note skipped: %s", exc)
        return ""


def counts_for(services: ConversationStorage, conversation_id: str | None) -> dict | None:
    """The self's view of the situation (shared_memory.turn_shared): None when off or on a failure."""
    try:
        if not enabled(getattr(services, "settings", None)) or not conversation_id:
            return None
        return counts(_cached(f"{conversation_id}:model", _messages(services, conversation_id), build))
    except Exception as exc:
        logger.warning("Situation counts skipped: %s", exc)
        return None


# R16.3 (personality.relation.situational, the self's rupture.py): a HEAVY DAY known from the situation model -- at
# least HEAVY_EVENTS different life events (words.EVENTS: an exam, a meeting, a deadline, a funeral...) told by the
# person in this conversation within HEAVY_S (and in the message of this turn). OUR modelling choice; a missed cue
# only means no situational cause, so the check-in works as before.
HEAVY_EVENTS = 2
HEAVY_S = 12 * 3600.0


def heavy(messages: list[dict], text: str = "", now: float | None = None) -> bool:
    """The person told of HEAVY_EVENTS different life events within HEAVY_S (`text`: this turn's own message)."""
    now = time.time() if now is None else now
    told = [turn["text"] for turn in _turns(messages) if turn["role"] == "user"
            and (at := _seconds(turn["at"])) is not None and 0 <= now - at <= HEAVY_S] + [text or ""]
    return len({match.group(0).lower() for said in told for match in words.EVENTS_RE.finditer(said)}) >= HEAVY_EVENTS


def heavy_day(services: ConversationStorage, conversation_id: str | None, text: str = "") -> bool:
    """R16.3: a heavy day in this conversation (False when the situation model is off, without one, on a failure)."""
    try:
        if not enabled(getattr(services, "settings", None)) or not conversation_id:
            return False
        return heavy(_messages(services, conversation_id), text)
    except Exception as exc:
        logger.warning("Situation heavy day skipped: %s", exc)
        return False
