"""
The echo guard: a final answer that copies the previous answer of the chat is withdrawn and written again.

Found live: a small model (qwen3.5:4b) answered a new, different message with its previous answer word for word,
in three seconds (a cached prefix and a near-identical context make small models copy their last turn). The guard:

  - at the first check of a turn it reads the chat's last VISIBLE assistant answer (before this turn);
  - a final answer (no tool calls) of at least ECHO_MIN_CHARS whose similarity to it is ECHO_SIMILARITY or more
    is an echo, unless the person asked for a repetition ("ripeti", "di nuovo", "repeat", "again"...);
  - the echo is withdrawn from the interface and never saved; one step note asks for an answer to the NEW message;
    at most once per turn (a second echo is kept: never a loop);
  - a program request's answer is spared (spared(), agent.program_request_free_content): a corrected script is close
    to the first one by nature.
The note is appended after the last message (add_note), so every request stays a prefix-extension of the previous
one (the prompt-cache contract). Rules only, no model call.
Speed (I217 M1): difflib's ratio is quadratic-ish on near-identical long texts (~0.4 s at 6000 chars, measured), so
check() runs it in a worker thread above OFFLOAD_CHARS — the same verdict, the event loop (streaming) never blocks;
identical texts are 1.0 at once (difflib's own value for them). I218 P1-3: two DIFFERENT long answers in the same
language pass quick_ratio and cost difflib up to seconds: the exact upper bound 2 * LCS / (|a| + |b|) (bit-parallel,
milliseconds) decides them first; verdicts are unchanged, below the threshold the value may be that bound.
PERF-9 (2026-12-21): the comparisons and the exact matcher are counted and timed (phases echo_guard.compare and
echo_guard.exact, GET /api/system/performance); the exact count is the matched_chars port, so a built carlegid_native
(docs/NATIVE.md) gives difflib's ratio about 30x faster, the same float.
Live 2026-10-24 (seq 9936-9940, the same line three times): the answer still held its "<think>" block, 1 700 characters
of reasoning next to a line of 80, so the copy never reached the threshold. think_tags now moves the block on Ollama;
normalised() drops one here too, for any backend. Over the 200 answers since 10-17 no copy passes the threshold after
that fix, also against the last five answers: the guard stays on the last one (plain_talk's pairs stay a log).
Live 2026-12-17 (qwen3.5:4b, the first message of a new chat, `carlegid ask`): the whole answer was the person's own
message as the prompt shows it, "User: [Thu 17/12/2026 10:57] creami un animazione 3d...", and it was saved as the
answer. parrots_request(): an answer that opens with a speaker label or the prompt's time stamp and then repeats the
person's message is withdrawn the same way (PARROT_NOTE), once per turn with the echo above. Without the label or the
stamp the rule never fires: a corrected or reformatted copy of the person's text can be the right answer.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
import time

from engine.core.perf import PHASES
from engine.core.ports import resolve
from engine.core.service_views import ConversationStorage
from engine.storage.conversation_store.turn_snapshot import chat_messages

logger = logging.getLogger(__name__)

ECHO_MIN_CHARS = 40                     # short answers ("Ok.", "Fatto!") may rightly be the same
ECHO_SIMILARITY = 0.9                   # difflib ratio of the normalised texts
OFFLOAD_CHARS = 2000                    # both texts together above this: the ratio runs in a worker thread
# PERF-9: how often a comparison needs the exact matcher (difflib's ratio or its native port), counted and timed in
# the phase statistics (GET /api/system/performance): measuring only, the verdicts are the same
COMPARE_PHASE, EXACT_PHASE = "echo_guard.compare", "echo_guard.exact"
ECHO_NOTE = ("[System note] Your answer repeated your previous answer almost word for word, so it was not shown. "
             "Read the person's NEW message and answer that, in new words.")
PARROT_NOTE = ("[System note] Your answer only repeated the person's message, so it was not shown. Do not copy it: "
               "answer it, or do what it asks.")
OPENING_THOUGHT = re.compile(r"^\s*<think>.*?</think>", re.DOTALL)
# A transcript's speaker label ("User:", "**Utente:**") or the time stamp the prompt puts before a message
# ("[Thu 17/12/2026 10:57]", engine/core/awareness/time_awareness.py) at the start of an answer
SPEAKER_OR_STAMP = re.compile(r"^\s*(?:\*\*)?(?:user|utente|human)(?:\*\*)?\s*:\s*(?:\*\*)?|"
                              r"^\s*\[[^\]\n]{0,24}\d{1,2}[/:.-]\d{1,2}[^\]\n]{0,24}\]", re.IGNORECASE)
REPEAT_REQUEST = re.compile(
    r"\b(ripet\w*|ridimmi|ridillo|di nuovo|ancora una volta|un'altra volta|repeat\w*|again|say (it|that) again|"
    r"once more|wiederhol\w*|noch ?mal|r[ée]p[éè]t\w*|de nouveau|repit\w*|otra vez|repet\w*|de novo)\b",
    re.IGNORECASE)
# The previous answer asked again in another language or form (live 2026-11-04 00:18: "in italiano per favore" after an
# English weather table: the Italian table was withdrawn as a repetition twice and an unrelated answer followed). The
# same content IS the answer: the language check still asks for the language when it is wrong
REDO_REQUEST = re.compile(
    r"\b(?:tradu\w*|translat\w*|übersetz\w*|tradui\w*|riscriv\w*|rewrite|rephrase|riformul\w*|"
    r"(?:in|come|as)\s+(?:una\s+|a\s+)?(?:tabella|table|elenco|lista|list|punti|bullet\w*)|"
    r"più\s+(?:breve|corto|semplice|chiaro)|shorter|simpler)\b",
    re.IGNORECASE)
# "in italiano" asks the previous answer again only when it was in another language ("parlami solo in italiano" after
# an Italian answer, live 2026-10-24, is no reason to give the same line again)
IN_LANGUAGE = re.compile(r"\bin\s+(italiano|italian|inglese|english|francese|french|tedesco|german|spagnolo|spanish|"
                         r"portoghese|portuguese)\b", re.IGNORECASE)
LANGUAGE_CODES = {"italiano": "it", "italian": "it", "inglese": "en", "english": "en", "francese": "fr", "french": "fr",
                  "tedesco": "de", "german": "de", "spagnolo": "es", "spanish": "es", "portoghese": "pt",
                  "portuguese": "pt"}


def asks_again(request_text: str, previous: str = "") -> bool:
    """The person asks for the previous answer again: as it is, in another form, or in a language it was not in."""
    request = request_text or ""
    if REPEAT_REQUEST.search(request) or REDO_REQUEST.search(request):
        return True
    wanted = IN_LANGUAGE.search(request)
    if not wanted or not previous:
        return False
    from engine.agents.loop.language_check import CLEAR, _scores

    return _scores(previous).get(LANGUAGE_CODES[wanted.group(1).lower()], 0) < CLEAR


def spared(loop) -> bool:
    """A program request's answer is never withdrawn as an echo: a corrected script IS close to the first one
    (agent.program_request_free_content, engine/assistant/style/program_content.py)."""
    from engine.assistant.style.program_content import frees_loop
    return frees_loop(loop)


def normalised(text: str) -> str:
    return re.sub(r"\s+", " ", OPENING_THOUGHT.sub("", str(text or ""))).strip().lower()


def similarity(first: str, second: str) -> float:
    a, b = normalised(first), normalised(second)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0                              # what SequenceMatcher.ratio() returns for identical texts
    started = time.perf_counter()
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if matcher.real_quick_ratio() < ECHO_SIMILARITY or matcher.quick_ratio() < ECHO_SIMILARITY:
        PHASES.add(COMPARE_PHASE, time.perf_counter() - started)
        return matcher.quick_ratio()
    bound = 2.0 * resolve("lcs_length")(a, b) / (len(a) + len(b))     # a port (engine/core/ports.py)
    if bound < ECHO_SIMILARITY:
        PHASES.add(COMPARE_PHASE, time.perf_counter() - started)
        return bound                            # an upper bound of the ratio, already below the threshold
    exact, count = time.perf_counter(), resolve("matched_chars")           # a port (engine/core/ports.py)
    ratio = matcher.ratio() if count is matched_chars_reference else 2.0 * count(a, b) / (len(a) + len(b))
    ended = time.perf_counter()
    PHASES.add(EXACT_PHASE, ended - exact)
    PHASES.add(COMPARE_PHASE, ended - started)
    return ratio


def matched_chars_reference(a: str, b: str) -> int:
    """The characters of difflib's matching blocks: ratio() is 2.0 * this / (|a| + |b|) exactly, the same expression
    (the reference of the matched_chars port; similarity() asks its own matcher's ratio() while this one is in use)."""
    return sum(block.size for block in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())


def lcs_length(a: str, b: str) -> int:
    """
    Length of the longest common subsequence, bit-parallel (Allison-Dix / Hyyro: one big-integer step per character
    of the shorter text). difflib's matching blocks are a common subsequence, so ratio() <= 2 * LCS / (|a| + |b|)
    exactly: below the threshold the verdict is known without difflib (I218 P1-3: two different answers in the same
    language pass quick_ratio and cost difflib seconds; this bound costs milliseconds).
    """
    if len(a) < len(b):
        a, b = b, a                             # the bits run over the longer text, the loop over the shorter
    positions: dict[str, list[int]] = {}
    for index, char in enumerate(a):
        positions.setdefault(char, []).append(index)
    masks = {char: sum(1 << i for i in found) for char, found in positions.items()}
    full = (1 << len(a)) - 1
    row = full
    for char in b:
        mask = masks.get(char)
        if mask is None:
            continue
        matched = row & mask
        row = ((row + matched) | (row - matched)) & full
    return len(a) - row.bit_count()


def last_visible_answer(services: ConversationStorage, conversation_id: str | None) -> str:
    """The chat's last visible assistant answer with text ("" when none or unreadable)."""
    conversations = getattr(services, "conversations", None)
    if conversations is None or not conversation_id:
        return ""
    try:
        messages = chat_messages(conversations, conversation_id)
    except Exception as exc:                    # the guard is a help: never a reason to fail the turn
        logger.debug("Echo guard: the chat could not be read: %s", exc)
        return ""
    for message in reversed(messages):
        if message.get("role") == "assistant" and not message.get("hidden") and str(message.get("content") or "").strip():
            return str(message["content"])
    return ""


def is_echo(answer: str, previous: str, request_text: str = "") -> bool:
    """A long enough answer nearly identical to the previous one, when the person did not ask for a repetition."""
    if len(normalised(answer)) < ECHO_MIN_CHARS or not previous or asks_again(request_text, previous):
        return False
    return similarity(answer, previous) >= ECHO_SIMILARITY


def parrots_request(answer: str, request_text: str) -> bool:
    """The answer is the person's own message under a speaker label or the prompt's time stamp (module docstring)."""
    text, labelled = OPENING_THOUGHT.sub("", str(answer or "")), False
    for _ in range(2):                                  # "User: [Thu 17/12/2026 10:57] ..." carries both
        found = SPEAKER_OR_STAMP.match(text)
        if found is None:
            break
        text, labelled = text[found.end():], True
    request = normalised(request_text)
    if not labelled or not request or REPEAT_REQUEST.search(request_text or ""):
        return False
    return similarity(text, request) >= ECHO_SIMILARITY


async def echo_note(answer: str, previous: str, request_text: str = "") -> str:
    """The note that asks the answer again: it copied the person's message (PARROT_NOTE) or the previous answer
    (ECHO_NOTE); "" when it is no copy."""
    if parrots_request(answer, request_text):
        return PARROT_NOTE
    return ECHO_NOTE if previous and await check(answer, previous, request_text) else ""


async def check(answer: str, previous: str, request_text: str = "") -> bool:
    """is_echo, off the event loop when the texts are long (the same verdict; streaming never waits for difflib)."""
    if len(answer or "") + len(previous or "") <= OFFLOAD_CHARS:
        return is_echo(answer, previous, request_text)
    return await asyncio.to_thread(is_echo, answer, previous, request_text)
