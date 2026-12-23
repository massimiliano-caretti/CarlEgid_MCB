"""
The summary threshold of trial perf-1c-next-cut (PERF-1c, scripts/trials/trial_next_cut.py), computed with CarlEgid's
own budgeting code and no model: when does a scripted chat's history leave the window, so that the summary the trial
counts is triggered?

The night of 2026-12-23 both arms made 0 summary calls in 112 turns: the history budget was not the "12,288-token
window" the trial assumed. CarlEgid raises the context to fit the fixed prompt (system prompt, tool definitions, the
turn's dynamic part: required_context and the planner's headroom), and with performance.grow_before_compaction (on by
default) the history grows to the model's recommended maximum (64k for qwen3.5:4b) before anything is summarised. The
chats (about 13k estimated tokens of history in 28 turns) never got near it.

So the numbers come from the engine's code, not from a constant:
  window_for(fixed)       the context the memory planner (engine/llm/residency/memory_planner) sends a turn with, for
                          a fixed prompt of `fixed` estimated tokens: ollama.num_ctx the floor, adaptive context off,
                          no growth before compaction (the trial's settings), the model not loaded
  history_budget(...)     the history budget of the summary update after a turn (engine/agents/chat/post_turn.py):
                          ContextBuilder.history_budget at that window minus the fixed prompt and SUMMARY_TOKEN_RESERVE
  first_summary_turn(...) the first turn after which ContextBuilder.convert_and_split leaves a stored message out of
                          the window (the OFF arm's summary update then runs: short_term_memory.prepare_next), on the
                          chat's real text with the shortest answer ("Annotato.") and no turn notes: a lower bound of
                          the history, so a real run cuts no later
  preflight(...)          every chat, over a band of fixed prompt sizes (FIXED_BAND), cuts before its first recall
                          question; else the trial cannot compare and says so before any model is used
  live_gate(...)          the same with the fixed prompt and the window the copy really sent at the warm-up (the
                          counting proxy reads them from the request: request_shape), before the measured chats
  request_shape(body)     what the counting proxy keeps of a model request: its num_ctx, the estimated tokens of
                          everything but the last user message (call_context.estimated_prompt_tokens), tools or not

Nothing here starts anything; the engine modules are imported when a function runs (the dry run stays light).
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import next_cut_chats as chats  # noqa: E402

FLOOR_CTX = 12288                       # the trial's ollama.num_ctx: the floor of the planned window
FIXED_BAND = tuple(range(1000, 16001, 1000))   # fixed prompt sizes the dry run proves (estimated tokens)
SHORTEST_ANSWER = "Annotato."           # the stand-in answer: the least history a turn can add
STAMP = "2026-12-23T01:00:00+00:00"


@dataclass(frozen=True)
class Threshold:
    """Where one chat leaves the window for one fixed prompt size."""
    chat: str
    fixed_tokens: int
    num_ctx: int
    budget: int                         # estimated tokens of history the summary update keeps
    first_cut_turn: int | None          # the first turn after which a summary is triggered (None: never)

    @property
    def before_recall(self) -> bool:
        return self.first_cut_turn is not None and self.first_cut_turn < chats.FIRST_RECALL


class _OfflineOllama:
    """The memory planner's client with no model loaded and no model listed (a fresh load is decided)."""

    async def list_running(self) -> list[dict]:
        return []

    async def list_models(self) -> list[dict]:
        return []


def _model(name: str):
    from engine.llm.catalogue.model_registry import ModelInfo

    return ModelInfo(name=name, capabilities=["tools"])     # no native maximum assumed: the window is the plan's


def _builder(floor_ctx: int):
    from engine.llm.context.context_builder.builder import ContextBuilder

    return ContextBuilder(floor_ctx)       # no planner bound: no ceiling (grow_before_compaction off), no allowance


async def window_for(fixed_tokens: int, model: str = "trial-model", floor_ctx: int = FLOOR_CTX) -> int:
    """The context the memory planner gives a turn whose fixed prompt is `fixed_tokens` (module docstring)."""
    from engine.agents.loop.common import required_context
    from engine.llm.residency.gpu_memory import GpuMemory
    from engine.llm.residency.memory_planner import MemoryPlanner
    from engine.llm.residency.memory_planner.policy import ContextPolicy

    planner = MemoryPlanner(_OfflineOllama(), floor_ctx, policy=ContextPolicy(adaptive=False, grow_history=False))

    async def no_gpu() -> GpuMemory:
        return GpuMemory()

    planner.gpu = no_gpu
    info = _model(model)
    options = await planner.options_for(info, _builder(floor_ctx).context_window(info),
                                        min_ctx=required_context(int(fixed_tokens)))
    return int(options["num_ctx"])


def history_budget(fixed_tokens: int, num_ctx: int, model: str = "trial-model", floor_ctx: int = FLOOR_CTX) -> int:
    """The history the summary update after a turn keeps (post_turn._fold_and_prepare, the OFF arm)."""
    from engine.agents.runs.transcripts import SUMMARY_TOKEN_RESERVE

    return _builder(floor_ctx).history_budget(_model(model), "", int(num_ctx)) - int(fixed_tokens) \
        - SUMMARY_TOKEN_RESERVE


async def first_summary_turn(chat: chats.Chat, fixed_tokens: int, num_ctx: int | None = None,
                             model: str = "trial-model", floor_ctx: int = FLOOR_CTX) -> Threshold:
    """The first turn of `chat` after which a summary is triggered (module docstring); num_ctx None: planned."""
    window = num_ctx or await window_for(fixed_tokens, model, floor_ctx)
    budget = history_budget(fixed_tokens, window, model, floor_ctx)
    builder, info = _builder(floor_ctx), _model(model)
    history: list[dict] = []
    for step in chats.script(chat):
        for role, text in (("user", step["message"]), ("assistant", SHORTEST_ANSWER)):
            seq = len(history) + 1
            history.append({"id": f"m{seq}", "seq": seq, "role": role, "content": text, "created_at": STAMP})
        split = await builder.convert_and_split(list(history), info, budget, state_key=f"{chat.id}#next-turn",
                                                turn_start=True)
        if split.dropped_stored:
            return Threshold(chat.id, int(fixed_tokens), window, budget, step["turn"])
    return Threshold(chat.id, int(fixed_tokens), window, budget, None)


def _all(fixed_sizes, num_ctx: int | None = None, model: str = "trial-model") -> list[Threshold]:
    async def every() -> list[Threshold]:
        return [await first_summary_turn(chat, fixed, num_ctx, model) for fixed in fixed_sizes for chat in chats.CHATS]
    return asyncio.run(every())


def _verdict(found: list[Threshold], what: str) -> tuple[bool, str]:
    late = [row for row in found if not row.before_recall]
    if not late:
        worst = max(row.first_cut_turn or 0 for row in found)
        windows = sorted({row.num_ctx for row in found})
        budgets = [row.budget for row in found]
        return True, (f"summary triggered in every chat by turn {worst}, before the first recall (turn "
                      f"{chats.FIRST_RECALL}), {what}: windows {', '.join(map(str, windows))} tokens, history budget "
                      f"{min(budgets)}-{max(budgets)} estimated tokens (CarlEgid's planner and context builder)")
    row = late[0]
    return False, (f"no summary before the first recall (turn {chats.FIRST_RECALL}) {what}: chat {row.chat} with a "
                   f"fixed prompt of {row.fixed_tokens} tokens in a {row.num_ctx}-token window keeps "
                   f"{row.budget} tokens of history and first cuts at turn {row.first_cut_turn or 'never'} "
                   f"({len(late)} of {len(found)} cases late)")


def preflight(fixed_band=FIXED_BAND, model: str = "trial-model") -> tuple[bool, str]:
    """(ok, plain words): every chat cuts before its first recall for every fixed prompt size of the band."""
    return _verdict(_all(fixed_band, model=model),
                    f"for any fixed prompt of {min(fixed_band)}-{max(fixed_band)} estimated tokens")


def live_gate(fixed_tokens: int, num_ctx: int, model: str = "trial-model") -> tuple[bool, str]:
    """(ok, plain words) for the fixed prompt and the window the copy really sent (request_shape of the warm-up)."""
    return _verdict(_all((int(fixed_tokens),), num_ctx=int(num_ctx), model=model),
                    f"with the copy's own fixed prompt ({fixed_tokens} tokens) and window ({num_ctx} tokens)")


def request_shape(request: dict) -> dict:
    """What the counting proxy keeps of a model request (module docstring); {} when it carries no messages."""
    from engine.llm.context.call_context import estimated_prompt_tokens

    messages = [m for m in request.get("messages") or [] if isinstance(m, dict)]
    if not messages:
        return {}
    last_user = max((index for index, m in enumerate(messages) if m.get("role") == "user"), default=len(messages))
    fixed = [m for index, m in enumerate(messages) if index != last_user]
    tools = request.get("tools") if isinstance(request.get("tools"), list) else None
    options = request.get("options") if isinstance(request.get("options"), dict) else {}
    return {"num_ctx": int(options.get("num_ctx") or 0), "fixed_tokens": estimated_prompt_tokens(fixed, tools),
            "tools": bool(tools), "messages": len(messages)}


def turn_shape(records: list[dict]) -> dict:
    """The warm-up turn's step among the proxy's records of it: the request with tools and the largest fixed prompt
    (a side call, e.g. the title, has no tools); {} when none was seen."""
    shaped = [r for r in records if r.get("num_ctx") and r.get("fixed_tokens")]
    if not shaped:
        return {}
    best = max(shaped, key=lambda r: (bool(r.get("tools")), r["fixed_tokens"]))
    return {"num_ctx": best["num_ctx"], "fixed_tokens": best["fixed_tokens"]}
