"""
Adaptive thinking per step (hybrid reasoning models such as Qwen3: `think` can be switched per request).

Thinking costs output tokens and time; it pays off where the next action must be DECIDED, not where it is already
planned. In coding turns of a model that supports `think` (Ollama /api/show capability "thinking") the agent loop
asks decide() before every model call:

  ON   first step of the turn (localization / plan), the initial analysis and the requirements question,
       after a failed tool result (failing tests included), after a strategy reset, after a result check asked a
       repair (the visual check of a script's image), after a step without tool calls
       that did not end the turn (a check sent the model back: verification / fix rounds, or new user input),
       after steps without progress, after successful tests (the model judges whether it is done), and again after
       MAX_QUICK_STEPS consecutive steps without thinking (re-plan)
  OFF  a step that follows only successful reads / searches / listings / edits / other actions: the previous step
       already planned what comes next and the next action is mechanical

The user's choices win: effort "fast" never thinks, "deep" / "heavy" always think, an explicit think request always
thinks; models without the capability get no `think` field at all; chat (non-coding) turns keep the turn setting,
except a PROGRAM request (engine/coding/turn/program_request.py: "draw a mountain by writing it in python", in any chat,
a person's included; agent.program_request_thinking): it gets the coding policy, adaptive.

Prefix-cache contract: `think` is a request flag, not part of the messages. The thinking text of earlier steps is
never put back into the history (transcripts / context_builder send only content and tool calls), so the messages of
a step stay a byte-exact prefix extension of the previous one whatever the flags are. The rendered PROMPT is not
always: Ollama's qwen3.5 renderer draws an empty think block before every assistant message after the last user
message only when the request thinks, so a switch re-reads the history from the first such message (measured on the
night trial ca0-new3arm-r1: 28 of 141 steps, docs/research/2026-12-22-prefix-reuse.md). agent.stable_prefix
(stable_prefix.py, off by default) closes a thinking step's request with a short user note so nothing changes. A custom
template that wrote "/think" or "/no_think" into the last user message would cost a re-read from that message on a
switch (none of the installed models does; adaptive_thinking: false in the settings turns the switching off).
"""

from __future__ import annotations

from dataclasses import dataclass, field

ALWAYS, NEVER, ADAPTIVE = "always", "never", "adaptive"
MAX_QUICK_STEPS = 4
TEST_TOOLS = frozenset({"run_tests", "verify_changes", "mutation_test"})


@dataclass
class StepOutcome:
    """What happened since the previous model call of the turn."""
    first_step: bool = False
    had_tool_calls: bool = True
    tools: list[tuple[str, bool]] = field(default_factory=list)     # (tool, succeeded) of the previous step
    strategy_reset: bool = False
    no_progress: bool = False
    quick_streak: int = 0                                            # consecutive previous steps without thinking
    repair_asked: bool = False                                       # a result check asked a repair (visual_check)


@dataclass
class ThinkDecision:
    think: bool | None           # the value sent to the backend (None: the model has no thinking capability)
    reason: str
    mode: str = ADAPTIVE

    def as_trace(self) -> dict:
        return {"think": self.think, "reason": self.reason, "mode": self.mode}


def think_mode(*, has_thinking: bool, coding: bool, effort: str | None, explicit_think: bool,
               adaptive_enabled: bool = True, fast_mode: bool = False, program: bool = False) -> str | None:
    """None: no thinking capability; else always / never / adaptive (fast mode on the same model: never).
    `program`: a program request outside coding mode thinks like a coding turn (the caller reads its switch)."""
    if not has_thinking:
        return None
    effort = (effort or "normal").strip().lower()
    if effort == "fast" or fast_mode:
        return NEVER
    if effort in ("deep", "heavy") or explicit_think:
        return ALWAYS
    if (coding or program) and adaptive_enabled:
        return ADAPTIVE
    return NEVER


def decide(mode: str | None, outcome: StepOutcome) -> ThinkDecision:
    """The think flag of the next model call."""
    if mode is None:
        return ThinkDecision(None, "the model has no thinking capability", "none")
    if mode == ALWAYS:
        return ThinkDecision(True, "always (effort or explicit setting)", ALWAYS)
    if mode == NEVER:
        return ThinkDecision(False, "never (effort or turn setting)", NEVER)
    on = _reason_to_think(outcome)
    if on:
        return ThinkDecision(True, on)
    last = ", ".join(sorted({name for name, _ in outcome.tools})) or "tools"
    return ThinkDecision(False, f"mechanical step after successful {last}")


def for_role(decision: ThinkDecision, outcome: StepOutcome, editor_think: bool | None) -> ThinkDecision:
    """
    Thinking per role (model_families.editor_thinking, agent.family_sampling on): in adaptive mode the EDITOR steps
    take the family's flag; the planning steps (first step, after a strategy reset) keep the adaptive decision.
    editor_think None, or a mode chosen by the user (always / never / no capability): the decision unchanged.
    """
    if editor_think is None or decision.mode != ADAPTIVE or outcome.first_step or outcome.strategy_reset:
        return decision
    if decision.think == editor_think:
        return decision
    return ThinkDecision(editor_think, f"model family profile: editor steps {'think' if editor_think else 'do not think'}")


def _reason_to_think(outcome: StepOutcome) -> str:
    if outcome.first_step:
        return "first step: localization and plan"
    if outcome.strategy_reset:
        return "after a strategy reset"
    if outcome.repair_asked:
        return "a result check asked a repair"
    if not outcome.had_tool_calls:
        return "verification / fix round (the previous answer did not end the turn)"
    failed = [name for name, ok in outcome.tools if not ok]
    if failed:
        return ("after failing tests" if TEST_TOOLS.intersection(failed)
                else f"after a failed tool result ({', '.join(sorted(set(failed)))})")
    if TEST_TOOLS.intersection(name for name, _ in outcome.tools):
        return "final verification after the tests"
    if outcome.no_progress:
        return "no progress in the last steps"
    if outcome.quick_streak >= MAX_QUICK_STEPS:
        return f"re-plan after {outcome.quick_streak} quick steps"
    return ""
