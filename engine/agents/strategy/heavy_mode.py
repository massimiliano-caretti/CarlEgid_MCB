"""
Heavy mode (effort "heavy"): several independent final answers, then a judge pass.

After the agent has finished its turn (tools included, run ONCE), the final answer is regenerated
N-1 more times from the same context with varied sampling (temperature / top_p / top_k / seed),
one after another on the model already loaded (one GPU: never in parallel, never another model).
A judge pass then compares the N candidates and writes the final answer, saying which candidate
parts it used. The candidates and the judge extend the conversation of the turn without the first
final answer: the prompt prefix stays the same, so the backend reuses its prompt cache.

It costs about N+1 answers of time: before starting, the extra work is estimated from the tokens/s
measured in the turn; when it would exceed agent.heavy_max_seconds heavy mode uses fewer candidates,
or is skipped with a message (the deep answer already written stays the answer).

The judge reads every candidate in ONE request: the candidates must fit in the context window of the turn (num_ctx)
together with the conversation and the judge's own answer, or the backend would silently cut the start of the
prompt. fitting_candidates() caps the number before any candidate is written (each counted at its full answer
budget), and the candidates actually written are counted again before the judge request (the extra ones dropped).
"""

from __future__ import annotations

import logging
import random
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable

from engine.core import stream_events
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.context.context_builder import estimate_text_tokens

logger = logging.getLogger(__name__)

HEAVY_EFFORT = "heavy"
MIN_CANDIDATES = 2
MAX_CANDIDATES = 6
MIN_ANSWER_TOKENS = 300
MAX_ANSWER_TOKENS = 4096
THINKING_FACTOR = 2.0          # with reasoning a candidate writes about as much thinking as answer
PROMPT_SPEED_FACTOR = 8.0      # reading a prompt is several times faster than writing
JUDGE_LENGTH_FACTOR = 1.3
JUDGE_OVERHEAD_TOKENS = 200    # the judge instructions and the candidate headings

# Sampling of the extra candidates (cycled); the first candidate is the answer the agent already wrote
VARIATIONS: list[dict[str, Any]] = [
    {"temperature": 0.9, "top_p": 0.95, "top_k": 60},
    {"temperature": 0.6, "top_p": 0.85, "top_k": 30},
    {"temperature": 1.0, "top_p": 0.9, "top_k": 80},
    {"temperature": 0.75, "top_p": 0.92, "top_k": 40},
    {"temperature": 0.5, "top_p": 0.8, "top_k": 20},
]
JUDGE_SAMPLING = {"temperature": 0.3, "top_p": 0.85}

CANDIDATE_REQUEST = (
    "[Heavy mode - candidate answer] Write your complete final answer to my last request now, from scratch, "
    "using only the information already in this conversation. Do not call tools. Think it through independently: "
    "a different approach or structure is welcome when it is better."
)
JUDGE_REQUEST = """[Heavy mode - final answer] Below are {count} independent candidate answers to my last request, written \
from the same information. Compare them carefully: correctness, completeness, clarity and whether they really answer the \
request. Then write the single best FINAL answer to my request, in my language, combining the strongest parts and fixing \
any mistake you find. Do not call tools and do not describe the comparison.
End with one short line in italics saying which candidates you used and for what, for example: \
"_Based on: structure of candidate 2, figures of candidates 1 and 3._"

{candidates}"""

ChatStream = Callable[..., AsyncIterator[dict]]
Emit = Callable[[stream_events.StreamEvent], Awaitable[None]]
SaveAnswer = Callable[[str, str, str, str], dict]


@dataclass
class HeavyPlan:
    candidates: int                  # answers compared, the one already written included (< 2 = skip)
    estimated_s: float               # estimated extra time
    notice: str = ""                 # msg() text for the user when the plan was reduced or skipped


@dataclass
class HeavyResult:
    text: str
    candidates: list[str] = field(default_factory=list)
    message: dict | None = None      # saved assistant message of the final answer


def answer_budget(first_answer: str) -> int:
    """Tokens each candidate may write: about twice the first answer, within sane limits."""
    return max(MIN_ANSWER_TOKENS, min(MAX_ANSWER_TOKENS, 2 * estimate_text_tokens(first_answer)))


def estimate_seconds(candidates: int, answer_tokens: int, tokens_per_s: float, think: bool) -> float:
    """Extra time of a plan: candidates 2..N, the judge reading them all and writing the final answer."""
    write = answer_tokens * (THINKING_FACTOR if think else 1.0)
    extra = (candidates - 1) * write + write * JUDGE_LENGTH_FACTOR
    reading = candidates * answer_tokens / PROMPT_SPEED_FACTOR
    return (extra + reading) / max(tokens_per_s, 0.1)


def plan_heavy(requested: int, answer_tokens: int, tokens_per_s: float | None, max_seconds: float,
               think: bool = False) -> HeavyPlan:
    """How many candidates fit in the time budget (speed unknown: the requested number, checked while running)."""
    requested = max(MIN_CANDIDATES, min(MAX_CANDIDATES, int(requested or 3)))
    if not tokens_per_s:
        return HeavyPlan(requested, 0.0)
    for count in range(requested, MIN_CANDIDATES - 1, -1):
        seconds = estimate_seconds(count, answer_tokens, tokens_per_s, think)
        if seconds <= max_seconds:
            notice = "" if count == requested else msg(
                "Heavy mode: {count} answers instead of {requested} (about {minutes} min at {rate} tokens/s)",
                count=count, requested=requested, minutes=max(1, round(seconds / 60)), rate=round(tokens_per_s, 1))
            return HeavyPlan(count, seconds, notice)
    seconds = estimate_seconds(MIN_CANDIDATES, answer_tokens, tokens_per_s, think)
    return HeavyPlan(0, seconds, msg(
        "Heavy mode skipped: comparing answers would take about {minutes} min at {rate} tokens/s. "
        "The answer above is the in-depth one.", minutes=max(1, round(seconds / 60)), rate=round(tokens_per_s, 1)))


def judge_reply_tokens(answer_tokens: int, think: bool) -> int:
    """num_predict of the judge: a little longer than one candidate (thinking included when on)."""
    return int(answer_tokens * JUDGE_LENGTH_FACTOR * (3 if think else 1))


def context_room(model: str, messages: list[dict], tools: list[dict] | None, options: dict, answer_tokens: int,
                 think: bool) -> int | None:
    """
    Tokens left for the candidates in the judge request: the turn's num_ctx minus the conversation, the tool
    definitions, the judge instructions and the judge's answer. None when the window is not known (no cap).
    """
    from engine.llm.context.call_context import prompt_tokens

    window = int((options or {}).get("num_ctx") or 0)
    if window <= 0:
        return None
    used = prompt_tokens(model, messages, tools) + JUDGE_OVERHEAD_TOKENS + judge_reply_tokens(answer_tokens, think)
    return window - used


def fitting_candidates(room: int | None, answer_tokens: int) -> int | None:
    """How many candidates of answer_tokens each fit in room (None = no limit known)."""
    if room is None:
        return None
    return max(0, room // max(1, answer_tokens))


def fit_written(candidates: list[str], room: int | None, model: str) -> list[str]:
    """The written candidates that fit in room, in order (the first answer is always first)."""
    from engine.llm.context.context_builder import scaled_tokens

    if room is None:
        return candidates
    kept, used = [], 0
    for text in candidates:
        tokens = scaled_tokens(estimate_text_tokens(text) + 8, model)
        if used + tokens > room:
            break
        kept.append(text)
        used += tokens
    return kept


def heavy_applies(loop, final_text: str, plan_turn: bool, coding_task: bool) -> bool:
    """
    Heavy mode judges ANSWERS: not plans to approve, not code changes already made on disk (the tools are not
    re-run per candidate), not system messages that closed the turn (question to the user, step limit).
    """
    if plan_turn or not final_text.strip() or getattr(loop, "closed_by_system", False):
        return False
    return not (coding_task and getattr(loop, "modified_files", None))


def judge_request(candidates: list[str]) -> str:
    listed = "\n\n".join(f"### Candidate {index}\n{text.strip()}" for index, text in enumerate(candidates, 1))
    return JUDGE_REQUEST.format(count=len(candidates), candidates=listed)


@asynccontextmanager
async def _closing(stream):
    """contextlib.aclosing for any async iterator (fake streams in tests may lack aclose)."""
    try:
        yield stream
    finally:
        close = getattr(stream, "aclose", None)
        if close is not None:
            await close()


class HeavyMode:
    def __init__(self, chat_stream: ChatStream, model_name: str, emit: Emit, save: SaveAnswer | None = None, *,
                 requested: int = 3, max_seconds: float = 600, tokens_per_s: float | None = None):
        self._chat_stream = chat_stream
        self._model = model_name
        self._emit = emit
        self._save = save
        self._requested = requested
        self._max_seconds = max_seconds
        self._rate = tokens_per_s
        self.plan: HeavyPlan | None = None

    async def _status(self, text: str) -> None:
        await self._emit(stream_events.status(text))

    async def _generate(self, messages: list[dict], tools, think, options: dict, stream_to_user: bool) -> tuple[str, str]:
        """One answer of the model; measures tokens/s from Ollama's counters. Returns (content, thinking)."""
        content, thinking = "", ""
        started = time.monotonic()
        stream = self._chat_stream(self._model, messages, tools=tools, think=think, options=options)
        # aclosing: on Stop the stream (and the HTTP request to the backend) is closed at once, not left to the GC
        async with _closing(stream):
            async for chunk in stream:
                message = chunk.get("message") or {}
                if message.get("thinking"):
                    thinking += message["thinking"]
                    if stream_to_user:
                        await self._emit(stream_events.thinking(message["thinking"]))
                if message.get("content"):
                    content += message["content"]
                    if stream_to_user:
                        await self._emit(stream_events.token(message["content"]))
                if chunk.get("done"):
                    written = chunk.get("eval_count") or 0
                    seconds = (chunk.get("eval_duration") or 0) / 1e9 or (time.monotonic() - started)
                    if written and seconds > 0:
                        self._rate = written / seconds
        return content, thinking

    async def run(self, messages: list[dict], options: dict, tools: list[dict] | None, think: bool | None,
                  first_answer: str) -> HeavyResult | None:
        """
        messages / options / tools / think: the context of the turn right before its final answer
        (AgentLoop.answer_context). Returns the judged final answer (already streamed and saved), or None
        when heavy mode was skipped or produced fewer than two usable candidates.
        """
        budget = answer_budget(first_answer)
        self.plan = plan_heavy(self._requested, budget, self._rate, self._max_seconds, bool(think))
        room = context_room(self._model, messages, tools, options, budget, bool(think))
        fit = fitting_candidates(room, budget)
        if fit is not None and self.plan.candidates >= MIN_CANDIDATES and fit < self.plan.candidates:
            # The judge must read every candidate in one request inside the turn's context window
            if fit < MIN_CANDIDATES:
                self.plan = HeavyPlan(0, self.plan.estimated_s, msg(
                    "Heavy mode skipped: the context window ({window} tokens) has no room to compare answers. "
                    "The answer above is the in-depth one.", window=int(options.get("num_ctx") or 0)))
            else:
                self.plan = HeavyPlan(fit, self.plan.estimated_s, msg(
                    "Heavy mode: {count} answers instead of {requested} (the context window holds no more)",
                    count=fit, requested=self.plan.candidates))
        if self.plan.notice:
            await self._status(self.plan.notice)
        if self.plan.candidates < MIN_CANDIDATES:
            return None
        candidates = [first_answer]
        predict = int(budget * (3 if think else 1))
        started = time.monotonic()
        for index in range(2, self.plan.candidates + 1):
            if index > 2 and self._rate:
                # Measured speed: stop adding candidates when the rest would not fit in the budget any more
                # candidates still to write (this one included) + the judge
                remaining = estimate_seconds(self.plan.candidates - index + 2, budget, self._rate, bool(think))
                if time.monotonic() - started + remaining > self._max_seconds:
                    await self._status(msg("Heavy mode: stopping at {count} answers to stay within the time budget",
                                           count=len(candidates)))
                    break
            await self._status(msg("Heavy mode: writing candidate {index} of {total}", index=index, total=self.plan.candidates))
            variation = VARIATIONS[(index - 2) % len(VARIATIONS)]
            candidate_options = {**options, **variation, "seed": random.randint(1, 2**31 - 1), "num_predict": predict}
            try:
                text, _ = await self._generate([*messages, {"role": "user", "content": CANDIDATE_REQUEST}], tools, think,
                                               candidate_options, stream_to_user=False)
            except Exception as exc:                 # one failed candidate does not end the turn
                logger.warning("Heavy mode: candidate %d failed: %s", index, exc)
                continue
            if text.strip():
                candidates.append(text)
        fitting = fit_written(candidates, room, self._model)
        if len(fitting) < len(candidates):
            logger.info("Heavy mode: %d of %d candidates fit in the context window", len(fitting), len(candidates))
            candidates = fitting
        if len(candidates) < MIN_CANDIDATES:
            await self._status(msg("Heavy mode: no other usable answer, the first one stays"))
            return None

        await self._status(msg("Heavy mode: comparing {count} answers", count=len(candidates)))
        request = judge_request(candidates)
        judge_options = {**options, **JUDGE_SAMPLING, "num_predict": judge_reply_tokens(budget, bool(think))}
        message_id = new_id()
        await self._emit(stream_events.message_start(message_id, self._model))
        try:
            text, thinking = await self._generate([*messages, {"role": "user", "content": request}], tools, think,
                                                  judge_options, stream_to_user=True)
        except Exception:
            # The judge's stream broke halfway: its message is closed empty (as below) so the interface drops the half
            # answer, then the caller keeps the first one (review 2026-10-29)
            await self._emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))
            raise
        if not text.strip():
            await self._emit(stream_events.message_end({"id": message_id, "role": "assistant", "content": ""}))
            return None
        saved = self._save(text, thinking, self._model, message_id) if self._save else \
            {"id": message_id, "role": "assistant", "content": text}
        await self._emit(stream_events.message_end(saved))
        return HeavyResult(text, candidates, saved)
