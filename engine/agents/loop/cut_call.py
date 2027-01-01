"""
A tool call cut by the output limit that the model server kept back (agent.cut_call_note: off | auto = size class small
| on; off until a GPU run).

Ollama parses a tool call on its side and streams none of it: when a step reaches num_predict in the middle of one (the
step output cap under a deadline, step_output_cap.py), the answer comes back with done_reason "length", no tool call,
no nameless call and only the few words written before it. The loop then took it for prose cut mid-sentence and sent
the generic TRUNCATION_NUDGE ("If you wanted to use a tool, call it now correctly"): the model wrote the same long call
again and was cut again. Dev runs of 2026-12-23/24 (docs/research/2026-12-24-coding-failure-analysis.md): 14 answers
cut at the limit with no call, 1,204 s of generation (v2/13: 170 s and then 79 s on one test file, 282 s in another
arm), 13 of them in failed tasks.

With the setting on, such an answer (most of its tokens are not in its visible text or thinking, the context was not
full) goes the way of a cut call (robustness._reject_truncated_calls: not executed, the output limit raised once) with a
note that names the limit and asks for pieces that fit the NEXT step's cap (half of it): a long file's first part with
write_file now and the rest with edits, one function per edit. No model call, no tool schema change.

  hidden(loop, turn, options)   the answer is a tool call the server kept back (setting on)
  note(loop, turn, options)     the note for it ("" = the setting is off: the caller's own note)
"""

from __future__ import annotations

import logging
from typing import Any

from engine.agents.loop import endless_call

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 4             # visible text and thinking: about four characters a token
MIN_TOKENS = 400                # a shorter cut answer is prose cut short, not a long call
HIDDEN_SHARE = 0.5              # at least this share of the answer's tokens not visible
CONTEXT_FULL = 0.95             # prompt + answer this close to num_ctx: the context was full, not the output limit
ENDLESS_PIECE = 2000            # after a call that reached the ceiling of any step: half of it is still too long
TOKENS_PER_LINE = 12            # a line of code, for the size the note asks for
NOTE = ("[System note] ERROR: your last answer reached this step's output limit ({limit} tokens) while you were "
        "writing a tool call: the call was cut off and NOT executed, and nothing of it was kept. Write it again in "
        "pieces of at most about {piece} tokens (about {lines} lines) each: a new or rewritten file with write_file "
        "holding only its first part now, the rest added with edits in the next steps; an edit one function or block "
        "at a time.")


def wanted(loop: Any) -> bool:
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        config = getattr(loop, "_config", None)
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        return bool(getattr(config, "coding", False)) and on_for_size(agent, "cut_call_note",
                                                                      getattr(config, "model", None), "off")
    except Exception as exc:                     # a help: off on any doubt
        logger.debug("cut_call_note not read: %s", exc)
        return False


def hidden(loop: Any, turn: Any, options: dict | None = None) -> bool:
    """An answer cut at the output limit whose tokens went into a call the server kept back (setting on)."""
    if getattr(turn, "done_reason", "") != "length" or getattr(turn, "tool_calls", None) \
            or getattr(turn, "unparsed_calls", 0) or getattr(turn, "call_failed", False):
        return False
    written = int(getattr(turn, "eval_count", 0) or 0)
    if written < MIN_TOKENS or not getattr(loop, "_tools", None):
        return False
    num_ctx = int((options or {}).get("num_ctx") or 0)
    if num_ctx and int(getattr(turn, "prompt_eval_count", 0) or 0) + written >= CONTEXT_FULL * num_ctx:
        return False
    visible = (len(getattr(turn, "content", "") or "") + len(getattr(turn, "thinking", "") or "")) / CHARS_PER_TOKEN
    return written - visible >= HIDDEN_SHARE * written and (wanted(loop) or endless_call.reached(loop, turn))


def _next_cap(loop: Any) -> int | None:
    """The next step's output cap under the deadline (step_output_cap.py), None without one."""
    try:
        from engine.agents.loop import step_output_cap as cap
        if not cap.enabled(loop):
            return None
        agent = getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)
        found = cap.current_limit(loop, float(getattr(agent, "step_output_time_share", cap.DEFAULT_SHARE)))
        return found[0] if found is not None else None
    except Exception:
        return None


def note(loop: Any, turn: Any, options: dict | None = None) -> str:
    """The note of a hidden cut call ("" when the setting is off: the caller keeps its own)."""
    endless = endless_call.reached(loop, turn)       # agent.step_output_ceiling: whatever this setting says
    if not endless and not wanted(loop):
        return ""
    written = int(getattr(turn, "eval_count", 0) or 0) or int((options or {}).get("num_predict") or 0)
    following = _next_cap(loop)
    piece = max(200, min(written, following or written) // 2)
    if endless:
        piece = min(piece, ENDLESS_PIECE)
    try:
        loop._trace.event("cut_call", f"a tool call cut at {written} tokens, kept back by the server: pieces of about "
                                      f"{piece} tokens asked", problem=True, eval_count=written)
    except Exception:
        pass
    return NOTE.format(limit=written, piece=piece, lines=max(20, piece // TOKENS_PER_LINE))


__all__ = ["NOTE", "hidden", "note", "wanted"]
