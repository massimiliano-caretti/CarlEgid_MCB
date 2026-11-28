"""
Verification level of a coding turn and the adaptive cost of the independent review.

Levels (Settings > Programming, per-project override in the project dialog):
  off        no automatic verification, no review
  light      today's cheap check: diagnostics, tests, one side-question review on the resident model
  standard   diagnostics, tests and the independent reviewer (fresh context, read-only tools)
  thorough   as standard, with more reviewer steps, a larger time budget and the full test suite

Resolution: project override > the level sent with the request (user preference) > agent.verification (the
setting of the verification package, engine/coding/verification).
The reviewer is skipped, with a stated reason, when its estimated time (from the tokens/s measured in the
turn) exceeds the budget; with a slightly smaller step count it may still fit (adaptive, any hardware). It is also
skipped when less than agent.review_min_budget_share of the turn's time budget is left (strategy_budget.py: the
request's time_budget_s, else the configured soft budget): a review that starts with the budget nearly spent has no
fix round to feed (low_budget_reason; the reason goes to the verification card).

Fix rounds: fix_rounds_for(level) per turn (2, light 1, off 0). With agent.fix_rounds_adaptive (off by default) the
coordinator asks extra_fix_round() for one more round each time they are used up: granted only while the failure
count decreases and the measured duration of a round fits the time left in the turn's budget (strategy_budget),
up to agent.fix_rounds_ceiling. [Aider Polyglot first -> second try: +25 to +36 points across models.]
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.core.i18n import msg

OFF, LIGHT, STANDARD, THOROUGH = "off", "light", "standard", "thorough"
LEVELS = (OFF, LIGHT, STANDARD, THOROUGH)
DEFAULT_LEVEL = STANDARD
# Fix rounds after the checks, shared by the verification and the review (whole turn)
MAX_FIX_ROUNDS = 2
LIGHT_FIX_ROUNDS = 1
# Adaptive extra rounds (agent.fix_rounds_adaptive): hard ceiling of the whole turn, and the time an extra round
# must find left in the turn's budget, as a multiple of the measured duration of the previous round
DEFAULT_FIX_ROUNDS_CEILING = 6
ROUND_TIME_MARGIN = 1.5
# Reviewer steps per level and the minimum that is still worth running
REVIEW_STEPS = {STANDARD: 8, THOROUGH: 14}
MIN_REVIEW_STEPS = 3
# Rough output of one reviewer step (a tool call with a short reasoning) and of its final JSON
TOKENS_PER_REVIEW_STEP = 180
FINAL_REVIEW_TOKENS = 700
# Reading the prompt is much faster than writing: tokens read count this much less than tokens written
PROMPT_READ_SPEEDUP = 25
DEFAULT_REVIEW_MAX_SECONDS = 300
THOROUGH_BUDGET_FACTOR = 2.0
DEFAULT_MIN_BUDGET_SHARE = 0.25     # of the turn's time budget still left, below which the reviewer is skipped


def normalize_level(value) -> str | None:
    if value is False:
        return OFF                        # YAML reads an unquoted `off` (or `no`) as False: it means off
    text = str(value or "").strip().lower()
    return text if text in LEVELS else None


def resolve_level(request_level=None, project: dict | None = None, settings=None) -> str:
    """Effective level of a turn: project override, then the request, then the configuration."""
    agent = getattr(settings, "agent", None)
    for candidate in ((project or {}).get("verification_level"), request_level,
                      getattr(agent, "verification", None), getattr(agent, "verification_level", None)):
        level = normalize_level(candidate)
        if level:
            return level
    return DEFAULT_LEVEL


def fix_rounds_for(level: str) -> int:
    return LIGHT_FIX_ROUNDS if level == LIGHT else (0 if level == OFF else MAX_FIX_ROUNDS)


def adaptive_enabled(settings) -> bool:
    from engine.agents.strategy.strategy_overrides import agent_of

    agent = agent_of(settings)                    # agent.fix_rounds_adaptive, or the model's override of the turn
    return bool(getattr(agent, "fix_rounds_adaptive", False)) if agent is not None else False


def fix_rounds_ceiling(settings) -> int:
    agent = getattr(settings, "agent", None)
    try:
        return max(0, int(getattr(agent, "fix_rounds_ceiling", DEFAULT_FIX_ROUNDS_CEILING)))
    except (TypeError, ValueError):
        return DEFAULT_FIX_ROUNDS_CEILING


def extra_fix_round(*, used: int, base_rounds: int, ceiling: int, failure_counts: list[int],
                    round_seconds: float | None, remaining_s: float | None) -> tuple[bool, str]:
    """
    Adaptive fix-round budget (agent.fix_rounds_adaptive): after the rounds of the level are used up, one
    more round is granted while ALL of these hold:
      - the level has fix rounds at all (off never gets any) and `used` is below the ceiling;
      - the failure count (failing tests + problems + blocking findings + unmet requirements) measured at this check
        is lower than at the previous check: the last round made progress (no progress = stop);
      - the time budget of the turn allows another round as long as the last one (round_seconds, measured) with a
        margin; without a measured round or a known budget nothing is granted (the default stays).
    Returns (grant, reason); the reason is logged and recorded as a decision of the turn.
    """
    if base_rounds <= 0 or used < base_rounds:
        return False, ""
    if used >= ceiling:
        return False, f"fix-round ceiling reached ({ceiling})"
    if len(failure_counts) < 2:
        return False, "no failure count to compare"
    previous, current = failure_counts[-2], failure_counts[-1]
    if current <= 0:
        return False, "nothing left to fix"
    if current >= previous:
        return False, f"no progress in the last round ({previous} -> {current} failures)"
    if not round_seconds or remaining_s is None:
        return False, "no measured round time or no time budget"
    needed = round_seconds * ROUND_TIME_MARGIN
    if needed > remaining_s:
        return False, f"time budget: about {round(needed)} s needed, {round(remaining_s)} s left"
    return True, (f"failures decreasing ({previous} -> {current}), about {round(needed)} s of "
                  f"{round(remaining_s)} s left")


@dataclass
class ReviewPlan:
    run: bool
    steps: int = 0
    estimated_seconds: float | None = None
    reason: str = ""                      # why it is skipped or reduced (msg(): translatable)


def min_budget_share(settings) -> float:
    """agent.review_min_budget_share clamped to 0..1 (0 = the time left never skips the review)."""
    agent = getattr(settings, "agent", None)
    try:
        return max(0.0, min(1.0, float(getattr(agent, "review_min_budget_share", DEFAULT_MIN_BUDGET_SHARE))))
    except (TypeError, ValueError):
        return DEFAULT_MIN_BUDGET_SHARE


def budget_left(loop) -> tuple[float, float] | None:
    """(seconds left, whole budget) of the turn's time budget (loop.strategy_budget); None without a known budget."""
    budget = getattr(loop, "strategy_budget", None)
    try:
        total = float(getattr(budget, "budget_s", 0) or 0)
        return (max(0.0, float(budget.remaining())), total) if total > 0 else None
    except Exception:                                  # a budget object of another shape: no opinion
        return None


def low_budget_reason(left: tuple[float, float] | None, share: float):
    """Why the review is skipped for the time left in the turn ("" = enough is left, no budget known or share 0)."""
    if left is None or share <= 0:
        return ""
    remaining, total = left
    if remaining >= total * share:
        return ""
    return msg("Independent review skipped: less than {share}% of the turn's time budget is left ({left} s of {budget} s)",
               share=round(share * 100), left=round(remaining), budget=round(total))


def estimate_review_seconds(steps: int, prompt_tokens: int, tokens_per_s: float) -> float:
    written = steps * TOKENS_PER_REVIEW_STEP + FINAL_REVIEW_TOKENS
    read = steps * prompt_tokens / PROMPT_READ_SPEEDUP
    return (written + read) / max(tokens_per_s, 0.1)


def plan_review(level: str, tokens_per_s: float | None, prompt_tokens: int, max_seconds: float | None = None,
                spent_seconds: float = 0.0) -> ReviewPlan:
    """
    Whether the independent reviewer runs and with how many steps. Without a measured speed it runs with the
    steps of the level; otherwise the steps shrink until the estimate fits the budget (never below the minimum).
    """
    if level not in REVIEW_STEPS:
        return ReviewPlan(False, reason=msg("Independent review not used at the {level} level", level=level))
    steps = REVIEW_STEPS[level]
    budget = float(max_seconds if max_seconds is not None else DEFAULT_REVIEW_MAX_SECONDS)
    if level == THOROUGH:
        budget *= THOROUGH_BUDGET_FACTOR
    budget -= spent_seconds
    if not tokens_per_s:
        return ReviewPlan(True, steps)
    while steps >= MIN_REVIEW_STEPS:
        seconds = estimate_review_seconds(steps, prompt_tokens, tokens_per_s)
        if seconds <= budget:
            return ReviewPlan(True, steps, seconds)
        steps -= 2 if steps > MIN_REVIEW_STEPS + 1 else 1
    seconds = estimate_review_seconds(MIN_REVIEW_STEPS, prompt_tokens, tokens_per_s)
    return ReviewPlan(False, 0, seconds, msg(
        "Independent review skipped: about {minutes} min at {rate} tokens/s, over the time budget of {budget} min",
        minutes=max(1, round(seconds / 60)), rate=round(tokens_per_s, 1), budget=max(0, round(budget / 60))))
