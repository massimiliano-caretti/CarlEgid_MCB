"""
Tail recap: goal and constraints near the END of a long prompt (item 12: effective use of long context).

Models, small ones above all, attend best to the start and the end of the prompt ("lost in the middle"). In a long
coding turn the request sits at the start of the turn and slides towards the middle as tool results pile up: the
model forgets a constraint ("do not change the public API") or the real goal. The prompt-cache contract forbids
moving the request, so a short recap is APPENDED as a step note from time to time:

    [Recap — keep in mind] Goal: make parse_date accept ISO week dates.
    Constraints: 2. Do not change the signature of parse_date; 3. Keep Python 3.8 support.
    Done so far: edited dates.py, tests/test_dates.py.
    Still failing: test_week_53.
    To do: update the docstring.

RecapPolicy.due() decides when: the context grew by a share of num_ctx since the last recap (bounded in tokens,
so a tiny window does not recap every step and a 128k window does not wait 45k tokens) and enough steps passed.
RecapTracker keeps the per-turn state. build_recap() is pure and fits a character budget, the goal and what is
still failing first. Never raises.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

TITLE = "[Recap — keep in mind]"
CODE_FENCE = re.compile(r"```.*?(?:```|$)", re.DOTALL)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
CONSTRAINT_WORDS = re.compile(
    r"\b(must|never|always|only|don'?t|do not|does not|should not|shouldn'?t|without|keep|preserve|avoid|"
    r"no longer|unchanged|compatib\w*|backward\w*|signature|public api|same|exactly|at most|at least)\b",
    re.IGNORECASE)
NUMBERED = re.compile(r"^\s*(\d+)[.)]\s+(.*\S)\s*$")
GOAL_CHARS = 220
ITEM_CHARS = 110
MIN_SECTION_CHARS = 40
MAX_FILES = 6
MAX_FAILING = 4
MAX_TODO = 3


@dataclass
class RecapPolicy:
    growth_ratio: float = 0.35                # context growth since the last recap, as a share of num_ctx
    min_tokens: int = 1500                    # ... but never less than this (small windows)
    max_tokens: int = 24000                   # ... and never more than this (huge windows)
    min_steps: int = 4                        # steps since the last recap

    def threshold(self, num_ctx: int) -> int:
        return int(min(max(self.growth_ratio * max(0, num_ctx), self.min_tokens), self.max_tokens))

    def due(self, tokens_since_last_recap: int, num_ctx: int, steps_since: int) -> bool:
        if num_ctx <= 0 or steps_since < self.min_steps:
            return False
        return tokens_since_last_recap >= self.threshold(num_ctx)


@dataclass
class RecapTracker:
    """Per-turn state: prompt size and step at the last recap (or at the start of the turn)."""
    policy: RecapPolicy
    last_tokens: int | None = None
    last_step: int = 0
    recaps: int = 0

    def check(self, prompt_tokens: int, num_ctx: int, step: int) -> bool:
        """True when a recap is due now; the first call only records the starting point."""
        if self.last_tokens is None:
            self.last_tokens, self.last_step = prompt_tokens, step
            return False
        # A mid-turn trim shrinks the prompt: measure the growth from the smaller size
        self.last_tokens = min(self.last_tokens, prompt_tokens)
        return self.policy.due(prompt_tokens - self.last_tokens, num_ctx, step - self.last_step)

    def done(self, prompt_tokens: int, step: int) -> None:
        self.last_tokens, self.last_step = prompt_tokens, step
        self.recaps += 1


def _shorten(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 3]
    if " " in cut[limit // 2:]:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "..."


def goal_of(request_text: str, limit: int = GOAL_CHARS) -> str:
    """First sentence of the request prose (code blocks dropped), shortened."""
    prose = CODE_FENCE.sub(" ", request_text or "")
    for sentence in SENTENCE_END.split(prose):
        if len(sentence.split()) >= 2:
            return _shorten(sentence, limit)
    return _shorten(prose, limit)


def key_constraints(request_text: str, numbered_requirements: str) -> list[str]:
    """Constraint-like requirements ("2. Do not ..."), else constraint sentences of the request."""
    items = []
    for line in (numbered_requirements or "").splitlines():
        match = NUMBERED.match(line)
        if match and CONSTRAINT_WORDS.search(match.group(2)):
            items.append(f"{match.group(1)}. {_shorten(match.group(2), ITEM_CHARS)}")
    if items or numbered_requirements:
        return items
    prose = CODE_FENCE.sub(" ", request_text or "")
    sentences = [s for s in SENTENCE_END.split(prose) if len(s.split()) >= 3]
    return [_shorten(s, ITEM_CHARS) for s in sentences[1:] if CONSTRAINT_WORDS.search(s)]


def _file_names(changed_files) -> list[str]:
    names = []
    for item in changed_files or []:
        text = str(item)
        if text and text not in names:
            names.append(text)
    return names


def _sections(request_text, numbered_requirements, changed_files, failing_tests, todo_lines, goal: str = "",
              constraints=()) -> list[tuple[str, str]]:
    """(label, text) in priority order. goal / constraints: from the Intent Contract (engine/agents/intent), when any."""
    sections = []
    goal = _shorten(goal, GOAL_CHARS) if goal else goal_of(request_text)
    if goal:
        sections.append(("Goal", goal))
    failing = [str(t).strip() for t in failing_tests or [] if str(t).strip()]
    if failing:
        more = f" (+{len(failing) - MAX_FAILING} more)" if len(failing) > MAX_FAILING else ""
        sections.append(("Still failing", ", ".join(failing[:MAX_FAILING]) + more))
    items = key_constraints(request_text, numbered_requirements)
    for extra in constraints or ():
        text = _shorten(str(extra), ITEM_CHARS)
        if text and not any(text in item for item in items):
            items.append(text)
    if items:
        sections.append(("Constraints", "; ".join(items)))
    files = _file_names(changed_files)
    if files:
        more = f" (+{len(files) - MAX_FILES} more)" if len(files) > MAX_FILES else ""
        sections.append(("Done so far", "edited " + ", ".join(files[:MAX_FILES]) + more))
    todo = [str(t).strip() for t in todo_lines or [] if str(t).strip()]
    if todo:
        sections.append(("To do", "; ".join(_shorten(t, ITEM_CHARS) for t in todo[:MAX_TODO])))
    return sections


ORDER = ("Goal", "Constraints", "Done so far", "Still failing", "To do")


def build_recap(request_text: str, numbered_requirements: str = "", changed_files=(), failing_tests=(),
                todo_lines=(), budget_chars: int = 700, goal: str = "", constraints=()) -> str:
    """
    The recap note ("" when there is nothing to recall). Sections are admitted by priority (goal, still failing,
    constraints, done, to do) within budget_chars, the last admitted one shortened; printed in a fixed order.
    goal / constraints: the Intent Contract's (agent.intent_contract), used instead of / added to the request's.
    """
    try:
        sections = _sections(request_text, numbered_requirements, changed_files, failing_tests, todo_lines,
                             goal, constraints)
    except Exception as exc:                          # a help: never a reason to fail the turn
        logger.warning("Recap not built: %s", exc)
        return ""
    if not sections:
        return ""
    room = max(0, budget_chars - len(TITLE) - 1)
    kept: dict[str, str] = {}
    for label, text in sections:
        line_room = room - len(label) - 3                 # "Label: " + newline
        if line_room < MIN_SECTION_CHARS:
            break
        line = _shorten(text, line_room)
        kept[label] = line
        room -= len(label) + 3 + len(line)
    if not kept:
        return ""
    lines = [f"{label}: {kept[label]}" for label in ORDER if label in kept]
    return f"{TITLE} " + "\n".join(lines)
