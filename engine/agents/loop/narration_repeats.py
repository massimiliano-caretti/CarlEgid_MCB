"""
Repetition guard across the steps of one turn (agent.repetition_guard).

A small model that has lost the thread writes the same narration at every step ("I apologise deeply, I hallucinated...
now I must read the tests") and re-reads the same file, while the turn goes on until the step limit. The per-step
progress check (loop/progress.py) only sees the tool calls, and only in coding mode; the degenerate-loop detector
(engine/coding/assist/repetition_guard.py) only sees one streamed answer. This module watches the narration BETWEEN
steps, deterministically (no model call):

  narration repeat  the text the model wrote next to its tool calls is near-identical to the text of an earlier step
                    of the turn: normalised (heading lines dropped, lower case, words only: emoji and punctuation do
                    not count) similarity >= TEXT_SIMILARITY, or a long sentence (at least SHARED_SENTENCE_CHARS
                    normalised characters) written again near-identical; two texts that both announce the end of the
                    work (loop/finish_rules.py completion markers: "## Summary", "## Final Summary", "## Refactoring
                    Complete", "all requirements met") are a repeat already at COMPLETION_SIMILARITY
  call repeat       a read-type call with the same arguments as an earlier one gives the same result, and nothing that
                    changes files or runs commands happened in between ("nothing new")
  thought repeat    a think(thought) call (agent.think_tool, loop/turn_tools.py) near-identical to an earlier thought
                    of the turn, by the same rule as the narration (thoughts are compared with thoughts only: the prose
                    of a step may legitimately say what its thought says)

The first repetition adds one short step note (REPETITION_NOTE, appended after the last message like every step note:
the cached prefix is untouched); when the step already got REPEATED_CALL_NOTE for the same consecutive call, that note
counts as the warning. The next repetition ends the turn with a clear message and the most complete narration of the
turn. In a coding turn a step that moved the work (a new file change, tests run after one: progress.py calls observe_work)
is never a repetition and takes the warning back: edit, "now let me run the tests again", edit is how a fix goes on
(trial 2026-12-28: 5 of 5 stops hit turns that were progressing, 2 of them with red tests and half their time left),
and once files changed the note asks for a different step, not for the answer. Without a repetition nothing is added: the prompts are byte-identical to a loop without the guard.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache

from engine.agents.loop.finish_rules import has_completion_markers
from engine.core.i18n import msg
from engine.core.ports import resolve

TEXT_SIMILARITY = 0.85                 # SequenceMatcher ratio of two normalised narrations
COMPLETION_SIMILARITY = 0.6            # ... when both narrations announce the end of the work (reworded summaries)
SHARED_SENTENCE_CHARS = 50             # a sentence this long (normalised) written again (near-identical) is a repeat
MIN_TEXT_CHARS = 20                    # shorter narrations ("Ok.", "Now the tests:") never count
COMPARE_CHARS = 600                    # characters of each narration compared
OFFLOAD_CHARS = 20000                  # the turn's narrations above this: compared in a worker thread (review 2026-10-29)
# Markdown heading lines ("## Final Summary", "**Refactoring Complete**"): the title changes, the body repeats
HEADING_LINE = re.compile(r"^[ \t]*(?:#{1,6}[ \t][^\n]*|\*\*[^\n*]{1,80}\*\*[ \t]*:?)[ \t]*$", re.MULTILINE)

REPETITION_NOTE = (
    "[You are repeating yourself: the same words or the same actions as in an earlier step, with nothing new. "
    "Answer the user now with what you already have, or ask ONE question if something essential is missing.]"
)

CODING_NOTE = (
    "[You are repeating yourself: the same words or the same actions as in an earlier step, with nothing changed or "
    "tested in between. Take a different step now; if the work is done and its tests pass, write the final report.]"
)

NOTE, STOP = "note", "stop"


def enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "repetition_guard", True))


def normalise(text: str) -> str:
    return " ".join(re.findall(r"\w+", (text or "").lower()))


@lru_cache(maxsize=256)
def body(text: str) -> str:
    """The narration without its heading lines, normalised: "## Summary" and "## Final Summary" compare by their body."""
    return normalise(HEADING_LINE.sub(" ", text or ""))


@lru_cache(maxsize=256)
def _sentences(text: str) -> frozenset[str]:
    # cached: every new narration is compared with every earlier one, whose parts were already split (review 2026-10-29)
    parts = (normalise(part) for part in re.split(r"[.!?:\n]+", text or ""))
    return frozenset(part[:COMPARE_CHARS] for part in parts if len(part) >= SHARED_SENTENCE_CHARS)


def _ratio(a: str, b: str, floor: float) -> float:
    """
    The ratio of the two texts, or an exact upper bound of it when that bound is already below floor (length, multiset,
    LCS: the echo guard's I218 gates): every verdict against floor or above is the same, but most pairs never reach the
    quadratic ratio (review 2026-10-29: a long turn of many-sentence narrations cost seconds per step).
    """
    a, b = a[:COMPARE_CHARS], b[:COMPARE_CHARS]
    if a == b:
        return 1.0                                   # what SequenceMatcher.ratio() returns for identical texts
    total = len(a) + len(b)
    bound = 2.0 * min(len(a), len(b)) / total if total else 1.0     # difflib's real_quick_ratio
    if bound < floor:
        return bound
    bound = 2.0 * sum((_counts(a) & _counts(b)).values()) / total   # its quick_ratio, from cached letter counts
    if bound < floor:
        return bound
    bound = 2.0 * resolve("lcs_length")(a, b) / total
    return bound if bound < floor else SequenceMatcher(None, a, b, autojunk=False).ratio()


@lru_cache(maxsize=4096)
def _counts(text: str) -> Counter:
    return Counter(text)


def similar(a: str, b: str) -> bool:
    """
    Two narrations say the same thing: near-identical bodies (headings, emoji and punctuation aside), one long sentence
    in common, or two announcements of the end of the work whose bodies mostly match (a reworded "## Summary").
    """
    left, right = body(a), body(b)
    if len(left) < MIN_TEXT_CHARS or len(right) < MIN_TEXT_CHARS:
        return False
    ratio = _ratio(left, right, COMPLETION_SIMILARITY)
    if ratio >= TEXT_SIMILARITY:
        return True
    if ratio >= COMPLETION_SIMILARITY and has_completion_markers(a) and has_completion_markers(b):
        return True
    mine, theirs = _sentences(a), _sentences(b)
    if mine & theirs:
        return True                                  # the same sentence: ratio 1.0
    return any(_ratio(x, y, TEXT_SIMILARITY) >= TEXT_SIMILARITY for x in mine for y in theirs)


class NarrationRepeats:
    """State of one turn: earlier narrations, results of the read-type calls, the warning already given."""

    def __init__(self):
        self.narrations: list[str] = []
        self.thoughts: list[str] = []         # think(thought) calls of the turn
        self._results: dict[str, str] = {}    # call signature -> hash of its result (since the last state change)
        self._step_events: list[str] = []
        self._call_noted = False              # REPEATED_CALL_NOTE added in this step (it is the warning)
        self._moved = False                   # the step changed a file or tested a change (coding turns)
        self._untested_change = False         # a file changed since the last test run
        self.warned = False
        self.events: list[str] = []           # every repetition seen in the turn (trace)

    def observe_text(self, content: str) -> None:
        """The narration of a step with tool calls."""
        text = (content or "").strip()
        if not text:
            return
        if any(similar(text, earlier) for earlier in self.narrations):
            self._step_events.append("narration")
        self.narrations.append(text)

    async def observe(self, content: str) -> None:
        """observe_text, in a worker thread when the turn's narrations are long (the same verdict, the event loop free)."""
        if len(content or "") + sum(map(len, self.narrations)) <= OFFLOAD_CHARS:
            self.observe_text(content)
        else:                                         # many long narrations: comparisons of the order of 0.1 s
            await asyncio.to_thread(self.observe_text, content)

    def observe_thought(self, thought: str) -> None:
        """A think(thought) call: a thought near-identical to an earlier one of the turn is a repetition."""
        text = (thought or "").strip()
        if not text:
            return
        if any(similar(text, earlier) for earlier in self.thoughts):
            self._step_events.append("thought")
        self.thoughts.append(text)

    def observe_call(self, signature: str, output: str, ok: bool, changes_state: bool, noted: bool) -> None:
        """
        A tool call of the step. changes_state: an edit / command (it makes every earlier result stale); noted: the
        loop just added REPEATED_CALL_NOTE for it.
        """
        if changes_state:
            self._results.clear()
            return
        digest = hashlib.sha1(f"{ok}:{output or ''}".encode("utf-8", "replace")).hexdigest()
        if self._results.get(signature) == digest:
            self._step_events.append("call")
            self._call_noted = self._call_noted or noted
        self._results[signature] = digest

    def observe_work(self, changed: bool, tested: bool) -> None:
        """A coding call that made a new file change, or ran the tests: the step moved the work on when it changed a
        file or tested a change, whatever its words say (tests run again with nothing changed move nothing)."""
        if changed:
            self._untested_change = self._moved = True
        elif tested:
            self._moved = self._moved or self._untested_change
            self._untested_change = False

    def after_step(self) -> str | None:
        """NOTE (first repetition), STOP (a repetition after the warning) or None, at the end of a step."""
        events, call_noted, moved = self._step_events, self._call_noted, self._moved
        self._step_events, self._call_noted, self._moved = [], False, False
        if moved:
            self.warned = False
            return None
        if not events:
            return None
        self.events.extend(events)
        if self.warned:
            return STOP
        self.warned = True
        return None if call_noted else NOTE      # REPEATED_CALL_NOTE already warned the model in this step

    def best_answer(self) -> str:
        """The most complete narration of the turn (the longest one)."""
        return max(self.narrations, key=lambda text: len(normalise(text)), default="")

    def stop_text(self) -> str:
        stopped = msg("I stopped because I was repeating myself without getting anywhere.")
        best = self.best_answer()
        if not best:
            return f"{stopped}\n\n{msg('Tell me how you would like to proceed, or give me one more hint.')}"
        return f"{stopped}\n\n{msg('The most complete answer I had so far:')}\n\n{best}"
