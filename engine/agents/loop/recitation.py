"""
Goal + plan recitation in long turns (mixin of AgentLoop).

In a long turn the request slides towards the middle of the prompt as tool results pile up and the model loses the
thread ("lost in the middle"; Manus-style todo recitation). Every K steps a short note is APPENDED (AgentLoop.add_note,
prefix-cache safe) that recites:

    [Recitation — step 16] Goal: make parse_date accept ISO week dates.
    Open requirements: 2. Keep Python 3.8 support; 3. Update the docstring
    Todos: done 2/4; in progress: write the tests; pending: update the changelog
    Attempts so far: - edit_file dates.py (parse_date) - run_tests tests -> FAILED (1 failing): AssertionError
    Files changed: dates.py, tests/test_dates.py

Every open requirement is recited: up to MAX_ITEMS spelled out, and when there are more a rotating window of at least
half of them (so each one is spelled at least every other recitation) with the others named by number ("also open:
7, 8, 9"); a requirement judged unmet by the end-of-turn check is always spelled out. The items are shortened so the
line fits half the note's budget: the note is never cut below the requirements line.

K comes from agent.recitation_every_steps (0 = off), halved for small models (model_profile.py size class), never
below MIN_EVERY. Short turns (fewer than K steps) never get one; at most one note per K steps, and the tail recap of
the model-gap assists (engine/coding/assist/recap.py) counts as one (no two reminders close together).
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

TITLE = "[Recitation — step {step}]"
MIN_EVERY = 3
DEFAULT_EVERY = 8
MAX_CHARS = {"small": 650}
DEFAULT_MAX_CHARS = 900
MAX_ITEMS = 4
ITEM_CHARS = 110
MIN_ITEM_CHARS = 40                    # requirements are shortened down to this to fit the line in half the note
ITEM_NUMBER = re.compile(r"^\s*(\d+)[.)]")


def recitation_interval(every: int, size_class: str) -> int:
    """K for a model: the setting, halved for small models (never below MIN_EVERY); 0 = off."""
    if every <= 0:
        return 0
    if size_class == "small":
        every = every // 2
    return max(MIN_EVERY, every)


def recitation_due(step_number: int, every: int, last_note_step: int) -> bool:
    """step_number: steps done in the turn (1-based). Due every K steps, never within K steps of the last note."""
    if every <= 0 or step_number < every:
        return False
    return step_number - last_note_step >= every


def _short(text: str, limit: int = ITEM_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def rotation(open_count: int) -> int:
    """How many rotating requirements one recitation spells out: all when few, else at least half (never under MAX_ITEMS)."""
    return open_count if open_count <= MAX_ITEMS else max(MAX_ITEMS, -(-open_count // 2))


def _number(item: str) -> str:
    match = ITEM_NUMBER.match(item)
    return match.group(1) if match else _short(item, 12)


def requirements_line(open_requirements: list[str], unmet: list[str], offset: int, max_chars: int) -> str:
    """
    "Open requirements: ..." with every open requirement: the unmet ones first (always spelled out), then a rotating
    window (rotation() items from `offset`) of the others, the rest named by number. Items shortened to fit half of
    max_chars, never below MIN_ITEM_CHARS each.
    """
    rotating = [item for item in open_requirements if item not in unmet]
    shown = list(unmet)
    count = rotation(len(rotating))
    if rotating:
        start = offset % len(rotating)
        shown += [rotating[(start + i) % len(rotating)] for i in range(count)]
    left_out = [item for item in open_requirements if item not in shown]
    prefix, suffix = "Open requirements: ", ("; also open: " + ", ".join(_number(item) for item in left_out)) if left_out else ""
    room = max_chars // 2 - len(prefix) - len(suffix) - 2 * (len(shown) - 1)
    budget = max(MIN_ITEM_CHARS, min(ITEM_CHARS, room // max(1, len(shown))))
    return prefix + "; ".join(_short(r, budget) for r in shown) + suffix


def build_recitation(step_number: int, goal: str, open_requirements: list[str], todos: list[tuple[str, str]],
                     attempts: list[str], files: list[str], max_chars: int = DEFAULT_MAX_CHARS, offset: int = 0,
                     unmet: list[str] | None = None) -> str:
    """
    The note ("" without a goal). todos: (status, text); attempts: lines of the attempts log; offset: where the
    rotating window of the requirements starts; unmet: the open requirements that are always spelled out.
    """
    if not goal:
        return ""
    lines = [f"{TITLE.format(step=step_number)} Goal: {_short(goal, 220)}"]
    if open_requirements:
        lines.append(requirements_line(open_requirements, list(unmet or []), offset, max_chars))
    if todos:
        done = sum(1 for status, _ in todos if status in ("done", "cancelled"))
        doing = [text for status, text in todos if status == "in_progress"]
        pending = [text for status, text in todos if status == "pending"]
        parts = [f"done {done}/{len(todos)}"]
        if doing:
            parts.append("in progress: " + "; ".join(_short(t) for t in doing[:2]))
        if pending:
            parts.append("pending: " + "; ".join(_short(t) for t in pending[:3]))
        lines.append("Todos: " + "; ".join(parts))
    if attempts:
        lines.append("Attempts so far: " + " ".join(_short(a, 140) for a in attempts[-MAX_ITEMS:]))
    if files:
        lines.append("Files changed: " + ", ".join(files[:6]) + (f" (+{len(files) - 6} more)" if len(files) > 6 else ""))
    lines.append("Check the goal and the open items before the next step; do not redo what is already done.")
    text = "\n".join(lines)
    if len(text) > max_chars:                     # the goal stays; the details are cut from the end
        text = text[:max_chars].rsplit("\n", 1)[0]
    return text


class RecitationMixin:
    """Recites goal, plan and attempts every K steps of a long turn (state in AgentLoop.__init__)."""

    def _recitation_every(self) -> tuple[int, str]:
        if self._recitation_interval is None:
            size_class = "unknown"
            every = DEFAULT_EVERY
            try:
                from engine.coding.assist.model_profile import profile_of
                agent = getattr(getattr(self._services, "settings", None), "agent", None)
                every = int(getattr(agent, "recitation_every_steps", DEFAULT_EVERY) if agent is not None else DEFAULT_EVERY)
                size_class = profile_of(self._config.model, agent).size_class
            except Exception as exc:
                logger.debug("Recitation interval: defaults used (%s)", exc)
            self._recitation_interval = (recitation_interval(every, size_class), size_class)
        return self._recitation_interval

    def _recitation_goal(self) -> str:
        text = self._request_text
        if not text and self.assist is not None:
            text = getattr(self.assist, "request_text", "")
        if not text:
            return ""
        from engine.coding.assist.recap import goal_of
        return goal_of(text)

    def _maybe_recite(self, step: int) -> None:
        """After the tool calls of step `step` (0-based): appends the recitation note when it is due. Never raises."""
        try:
            every, size_class = self._recitation_every()
            done = step + 1
            recap = getattr(self.assist, "recap", None) if self.assist is not None else None
            recaps = getattr(recap, "recaps", 0) if recap is not None else 0
            if recaps != self._recaps_seen:               # the tail recap just reminded the goal: counts as a note
                self._recaps_seen = recaps
                self._recitation_last_step = done
                return
            if not recitation_due(done, every, self._recitation_last_step) or not self._config.model.has_tools:
                return
            note = self._recitation_note(done, MAX_CHARS.get(size_class, DEFAULT_MAX_CHARS))
            if note:
                self.add_note(note)
                self._recitation_last_step = done
                self.recitations += 1
                self._trace.event("recitation", f"goal and plan recited at step {done} (every {every})", problem=False)
        except Exception as exc:                          # a help: never a reason to fail the turn
            logger.warning("Recitation skipped: %s", exc)

    def _recitation_note(self, step_number: int, max_chars: int) -> str:
        goal = self._recitation_goal()
        requirements: list[str] = []
        unmet: list[str] = []
        if self.requirements:
            requirements = [f"{item.id}. {item.text}" for item in self.requirements.items if item.status != "met"]
            unmet = [f"{item.id}. {item.text}" for item in self.requirements.items if item.status == "unmet"]
        offset = getattr(self, "_recitation_offset", 0)
        self._recitation_offset = offset + rotation(len(requirements) - len(unmet))   # the next window starts after
        todos: list[tuple[str, str]] = []
        try:
            from engine.agents.review.todos import TODO_STORE
            todos = [(item.status, item.text) for item in TODO_STORE.board(self._ctx.conversation_id).items]
        except Exception as exc:
            logger.debug("Todos not read for the recitation: %s", exc)
        attempts = [attempt.line() for attempt in self.attempts.attempts] if self.attempts is not None else []
        if not attempts:
            attempts = [f"- {name} {'ok' if ok else 'FAILED'}" for name, ok in self.tool_log[-MAX_ITEMS:]]
        files = list(dict.fromkeys(str(path) for path in self.modified_files))
        return build_recitation(step_number, goal, requirements, todos, attempts, files, max_chars, offset=offset,
                                unmet=unmet)
