"""
Context budget planner ("minimum sufficient context").

One token budget per turn for the material injected into the note of the turn (relevant memories, skills, document
excerpts, repo map), scaled to the context window and the kind of turn. Pure: no I/O, no model calls, deterministic
(same input -> same plan), so the turn note stays byte-identical for the whole turn (prompt-cache contract).

Rules:
  a) sources irrelevant to the kind of turn are not used: the repo map only in coding turns; in coding turns the
     personal memories ("user" type) keep only the most relevant few, unless highly similar to the request;
  b) over budget: low-priority sources (the workflow example) and the lowest-relevance items are dropped first (the
     best item of every other source stays), then the long items are shortened (an item holding a code block is
     never cut: it is dropped whole), then whatever is still needed is dropped: first an item that alone exceeds the
     budget, then the lowest relevance;
  c) protected sections (the request, permanent instructions, project/folder rules, the requirements note, the working
     memory, environment facts, instruction packs) are never candidates: they only count against the budget.

When everything fits nothing changes: the planner only removes material when the total is over the budget, apart
from rule (a).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace

from engine.llm.context.context_builder import clip_to_tokens, estimate_text_tokens

logger = logging.getLogger(__name__)

# Kinds of turn
CODING = "coding"
RESEARCH = "research"
CONVERSATION = "conversation"

# Action classes of the Intent Contract (P17) -> kind of turn (a coding request stays a coding turn)
ACTION_KINDS = {
    "answer": CONVERSATION, "act-outside": CONVERSATION, "act_outside": CONVERSATION,
    "explain": RESEARCH, "research": RESEARCH, "plan": RESEARCH, "create": RESEARCH, "modify": RESEARCH,
}

# Sources the planner handles
MEMORY = "memory"
SKILL = "skill"
SKILL_CODE = "skill_code"
DOCUMENT = "document"
REPO_MAP = "repo_map"
WORKFLOW = "workflow"           # one compact example of a successful workflow (engine/agents/tool_choice/workflow_examples.py)
# Low-priority sources: never kept as "the best of their source"; over budget they are the first to go
LOW_PRIORITY_SOURCES = frozenset({WORKFLOW})

DEFAULT_SHARE = 0.25            # dynamic sections <= this share of the context window
MIN_BUDGET_TOKENS = 1500        # never less than this, however small the window
MIN_CANDIDATE_TOKENS = 600      # the injected sources keep at least this much even when protected sections are large
MIN_SHORTENED_TOKENS = 120      # a shortened item keeps at least this much
CODING_PERSONAL_MEMORIES = 2    # personal memories kept in a coding turn...
HIGH_SIMILARITY = 0.7           # ...plus any memory at least this similar to the request
PERSONAL_MEMORY_TYPES = ("user",)
FEEDBACK_TYPE = "feedback"
DEFAULT_RELEVANCE = 0.5         # an item without a score (repo map)
SHORTENED_MARK = " [...]"


def turn_kind(coding: bool, complex_task: bool = False, deep: bool = False, action: str | None = None) -> str:
    """Kind of the turn from the signals the runner already has; `action` (Intent Contract) refines it when given."""
    if coding:
        return CODING
    if action:
        kind = ACTION_KINDS.get(str(action).strip().lower().replace(" ", "-"))
        if kind:
            return kind
    return RESEARCH if complex_task or deep else CONVERSATION


def budget_tokens(num_ctx: int, share: float = DEFAULT_SHARE) -> int:
    """Tokens the dynamic sections of the turn may use."""
    return max(MIN_BUDGET_TOKENS, int(max(0, num_ctx) * max(0.0, share)))


@dataclass(frozen=True)
class Candidate:
    """One injectable item. text: the trimmable body; overhead: tokens of its fixed header."""
    key: str
    source: str
    text: str
    score: float | None = None
    min_score: float = 0.0          # threshold of its search: relevance is the margin above it (comparable across sources)
    overhead: int = 0
    tag: str = ""                   # memory type

    @property
    def tokens(self) -> int:
        return self.overhead + estimate_text_tokens(self.text)

    @property
    def relevance(self) -> float:
        if self.score is None:
            return DEFAULT_RELEVANCE
        span = 1.0 - self.min_score
        return max(0.0, min(1.0, (self.score - self.min_score) / span)) if span > 0 else float(self.score)

    @property
    def atomic(self) -> bool:
        """Holds a code block: never cut, only dropped whole."""
        return "```" in self.text


@dataclass
class BudgetPlan:
    kind: str
    budget: int
    tokens_before: int
    tokens_after: int
    kept: dict[str, str] = field(default_factory=dict)          # key -> text (shortened when needed)
    dropped: dict[str, str] = field(default_factory=dict)       # key -> reason ("kind" / "budget")
    shortened: list[str] = field(default_factory=list)

    def keeps(self, key: str) -> bool:
        return key in self.kept

    def text(self, key: str, default: str = "") -> str:
        return self.kept.get(key, default)


def shorten(text: str, max_tokens: int) -> str:
    """The beginning of text within max_tokens, cut at a line or sentence end when one is near, marked as shortened."""
    room = max(1, max_tokens - estimate_text_tokens(SHORTENED_MARK) - 1)
    clipped = clip_to_tokens(text, room)
    if len(clipped) >= len(text):
        return text
    for separator in ("\n", ". "):
        cut = clipped.rfind(separator)
        if cut >= len(clipped) * 0.6:
            clipped = clipped[:cut + (1 if separator == ". " else 0)]
            break
    return clipped.rstrip() + SHORTENED_MARK


def _kind_filter(candidates: list[Candidate], kind: str, memory_floor: float = 0) -> dict[str, str]:
    """Rule (a): keys of the candidates irrelevant to the kind of turn (memory_floor: the least similar memory kept)."""
    dropped: dict[str, str] = {}
    for candidate in candidates:
        if candidate.source in (REPO_MAP, WORKFLOW) and kind != CODING:
            dropped[candidate.key] = "kind"
        elif (candidate.source == MEMORY and memory_floor and candidate.tag != FEEDBACK_TYPE
              and (candidate.score or 0.0) < memory_floor):
            dropped[candidate.key] = "kind"           # how the user wants the work done is never personal context
    if kind == CODING:
        personal = [c for c in candidates if c.source == MEMORY and c.tag in PERSONAL_MEMORY_TYPES]
        ranked = sorted(enumerate(personal), key=lambda item: (-(item[1].score or 0.0), item[0]))
        for rank, (_, candidate) in enumerate(ranked):
            if rank >= CODING_PERSONAL_MEMORIES and (candidate.score or 0.0) < HIGH_SIMILARITY:
                dropped[candidate.key] = "kind"
    return dropped


def plan_context(candidates: list[Candidate], num_ctx: int, kind: str, protected_tokens: int = 0,
                 share: float = DEFAULT_SHARE, memory_floor: float = 0) -> BudgetPlan:
    """What to inject of `candidates` (rules in the module docstring). protected_tokens: the dynamic sections that are
    never dropped (they count against the budget); memory_floor: memories below it are irrelevant (rule a)."""
    budget = budget_tokens(num_ctx, share)
    before = protected_tokens + sum(c.tokens for c in candidates)
    dropped = _kind_filter(candidates, kind, memory_floor)
    items = [c for c in candidates if c.key not in dropped]
    limit = max(budget - protected_tokens, MIN_CANDIDATE_TOKENS)
    total = sum(c.tokens for c in items)
    shortened: list[str] = []
    if total > limit:
        index = {c.key: i for i, c in enumerate(candidates)}
        best: dict[str, str] = {}
        for c in sorted(items, key=lambda c: (-c.relevance, index[c.key])):
            if c.source not in LOW_PRIORITY_SOURCES:
                best.setdefault(c.source if c.source != SKILL_CODE else SKILL, c.key)
        # Low-priority sources first, then lowest relevance; on equal relevance the later item first
        by_relevance = sorted(items, key=lambda c: (c.source not in LOW_PRIORITY_SOURCES, c.relevance, -index[c.key]))
        for c in by_relevance:                                        # 1. drop the least relevant items
            if total <= limit:
                break
            if c.key in best.values():
                continue
            dropped[c.key] = "budget"
            total -= c.tokens
        items = [c for c in items if c.key not in dropped]
        for c in sorted(items, key=lambda c: (-c.tokens, index[c.key])):   # 2. shorten the long items
            if total <= limit:
                break
            if c.atomic or c.tokens <= MIN_SHORTENED_TOKENS:
                continue
            target = max(MIN_SHORTENED_TOKENS, c.tokens - (total - limit)) - c.overhead
            text = shorten(c.text, max(1, target))
            if text != c.text:
                short = replace(c, text=text)
                total -= c.tokens - short.tokens
                items[items.index(c)] = short
                shortened.append(c.key)
        # 3. still over: drop whole items, first those that alone exceed the budget, then the least relevant
        for c in sorted(items, key=lambda c: (c.tokens <= limit, c.relevance, -index[c.key])):
            if total <= limit:
                break
            dropped[c.key] = "budget"
            total -= c.tokens
        items = [c for c in items if c.key not in dropped]
    plan = BudgetPlan(kind=kind, budget=budget, tokens_before=before,
                      tokens_after=protected_tokens + sum(c.tokens for c in items),
                      kept={c.key: c.text for c in items}, dropped=dropped, shortened=shortened)
    logger.debug("Context budget (%s): %d -> %d tokens (budget %d of num_ctx %d, protected %d); dropped %s; "
                 "shortened %s", kind, plan.tokens_before, plan.tokens_after, budget, num_ctx, protected_tokens,
                 sorted(dropped.items()) or "nothing", shortened or "nothing")
    return plan
