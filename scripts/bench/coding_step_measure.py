"""
One replayed request and what is measured on its answer (coding_step_replay.py).

ask() sends a request through the engine's own OllamaClient, so the payload is the engine's. The model's tool calls are
READ, NEVER RUN: an edit is applied to a text in memory (coding_step_traces.edit_text), a repeated read is answered
from the request itself, anything else ends the step.

  edit_draw(...)    D: tokens and seconds written, the kind of answer, whether every write applies, the changed lines
  retry_draw(...)   T: whether the first call acts; on the draws followed, the seconds until a call that does
  stopped_thinking  T: the reasoning of a call stopped by the engine's ThinkingBudget, asked again (the traces keep
                    only its length); None when it ended inside the budget (`tries` times)
"""

from __future__ import annotations

import asyncio
import difflib
import sys
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
import coding_step_arms as arms  # noqa: E402
from coding_step_traces import WRITES, edit_text, relative  # noqa: E402
from engine.agents.loop.common import is_tool_call_parse_error  # noqa: E402
from engine.agents.loop.thinking_budget import ThinkingBudget  # noqa: E402
from engine.agents.loop.tool_call_repair import parse_edit_blocks, parse_text_tool_calls  # noqa: E402
from engine.coding.assist import decode_diet  # noqa: E402

FOLLOW_CALLS = 4                # model calls of one followed retry, the first included
TOKENS_PER_S = 30               # the recorded median: the tokens of a call that ended with no count of its own
LOOK_S = 0.5                    # how often a silent stream looks at its limit and at the guard


class Disturbed(RuntimeError):
    """Someone else used the GPU: the step is asked again later, or not measured."""


class OutOfTime(RuntimeError):
    """The run's own limit was reached: the step in progress is not measured."""


@dataclass
class Limits:
    """What stops a call: its own cap, the end of the run, somebody else at work."""
    call_s: float
    left: Callable[[], float] = lambda: float("inf")
    disturbed: Callable[[], bool] = lambda: False


@dataclass
class Answer:
    content: str = ""
    thinking: str = ""
    calls: list[dict] = field(default_factory=list)
    tokens: int = 0
    gen_s: float = 0.0
    prompt_s: float = 0.0
    wall_s: float = 0.0
    done: str = ""               # Ollama's done_reason; think_budget, cut (call_s), parse_error
    prompt_tokens: int = 0       # the prompt tokens read: without the cached ones where the server tells them apart
    drafted: int = 0             # llama-server's speculative drafts, and how many of them were kept
    accepted: int = 0
    schemas: dict = field(default_factory=dict)

    @property
    def acts(self) -> bool:
        """The first call does something new: a known tool that is not a read, with its required arguments."""
        if not self.calls:
            return False
        first = self.calls[0]
        schema = self.schemas.get(first["name"])
        return schema is not None and first["name"] not in arms.READS \
            and all(key in first["arguments"] for key in schema.get("required") or [])


def tool_schemas(tools: list[dict]) -> dict[str, dict]:
    return {item["function"]["name"]: item["function"].get("parameters") or {} for item in tools or []}


def read_calls(raw: list[dict], content: str, schemas: dict) -> list[dict]:
    """The answer's calls: the native ones, else those written in the text, by the engine's own recoveries."""
    found = [{"name": name, "arguments": arguments} for name, arguments in arms.calls_in({"tool_calls": raw}) if name]
    if not found and content:
        found = parse_text_tool_calls(content, set(schemas), schemas)[0] or parse_edit_blocks(content, set(schemas))[0]
    return [{"name": item["name"], "arguments": item.get("arguments") or {}} for item in found]


async def ask(client, model: str, messages: list[dict], tools: list[dict], think, options: dict, limits: Limits,
              budget: ThinkingBudget | None = None) -> Answer:
    """One request. Closing the stream frees the GPU at once, whatever ended it."""
    answer, raw = Answer(schemas=tool_schemas(tools)), []
    started, chunks = time.monotonic(), 0
    stream = client.chat_stream(model, messages, tools=tools, think=think, options=dict(options))
    reading = None
    try:
        async with aclosing(stream):
            try:
                while not answer.done:
                    reading = asyncio.ensure_future(anext(stream, None))
                    while not (await asyncio.wait({reading}, timeout=LOOK_S))[0]:
                        _check(limits)
                        if time.monotonic() - started >= limits.call_s:
                            answer.done = "cut"
                            break
                    if answer.done:
                        break
                    chunk = reading.result()
                    if chunk is None:                       # no final chunk: Ollama stopped; the run stops too
                        raise ConnectionError("Ollama closed the answer before its end")
                    _check(limits)
                    message = chunk.get("message") or {}
                    chunks += bool(message.get("thinking") or message.get("content"))
                    answer.thinking += message.get("thinking") or ""
                    answer.content += message.get("content") or ""
                    raw += message.get("tool_calls") or []
                    if budget is not None and message.get("thinking") and not answer.content and not raw \
                            and budget.feed(message["thinking"]):
                        answer.done = "think_budget"
                    if chunk.get("done"):
                        answer.done = str(chunk.get("done_reason") or "stop")
                        answer.tokens = int(chunk.get("eval_count") or 0)
                        answer.gen_s = (chunk.get("eval_duration") or 0) / 1e9
                        answer.prompt_s = (chunk.get("prompt_eval_duration") or 0) / 1e9
                        answer.prompt_tokens = int(chunk.get("prompt_new_tokens", chunk.get("prompt_eval_count")) or 0)
                        answer.drafted = int(chunk.get("draft_tokens") or 0)
                        answer.accepted = int(chunk.get("draft_accepted_tokens") or 0)
                    elif time.monotonic() - started >= limits.call_s:
                        answer.done = answer.done or "cut"
            finally:                            # a read still waiting ends before its stream is closed
                await _drop(reading)
    except Exception as exc:
        if not is_tool_call_parse_error(exc):
            raise
        answer.done = "parse_error"
    answer.wall_s = time.monotonic() - started
    if answer.done in ("cut", "parse_error", "think_budget"):   # no final count: what was seen
        answer.tokens = answer.tokens or max(chunks, round(answer.wall_s * TOKENS_PER_S))
        answer.gen_s = answer.gen_s or answer.wall_s
    else:
        answer.calls = read_calls(raw, answer.content, answer.schemas)
        if answer.done == "length":                                       # a cut call is never executed
            answer.calls = []
    return answer


async def _drop(reading) -> None:
    if reading is not None and not reading.done():
        reading.cancel()
        await asyncio.gather(reading, return_exceptions=True)


def _check(limits: Limits) -> None:
    if limits.disturbed():
        raise Disturbed()
    if limits.left() <= 0:
        raise OutOfTime()


# --------------------------------------------------------------------------- #
# D: the edit steps
# --------------------------------------------------------------------------- #

def changed_lines(before: str, after: str) -> int:
    """Lines removed plus lines added."""
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines(), autojunk=False)
    return sum((a1 - a0) + (b1 - b0) for tag, a0, a1, b0, b1 in matcher.get_opcodes() if tag != "equal")


def edit_draw(answer: Answer, files: dict[str, str], task: str) -> dict:
    """What the answer writes, on a copy of the files in memory. `applied`: it holds writes and every one applies."""
    writes = [call for call in answer.calls if call["name"] in WRITES]
    copy, applied, changed = dict(files), bool(writes), 0
    for call in writes:
        done = edit_text(copy, task, call["name"], call["arguments"])
        if done is None:
            applied = False
            continue
        changed += changed_lines(copy.get(done[0], ""), done[1])
        copy[done[0]] = done[1]
    kind = "none" if not answer.calls else "other"
    if writes:
        kind = "edit" if any(call["name"] in decode_diet.EDIT_TOOLS for call in writes) else "write"
    elif answer.done in ("length", "cut", "parse_error"):
        kind = "write"                                  # a write that never arrived whole: it must be written again
    return {"tokens": answer.tokens, "gen_s": round(answer.gen_s, 2), "wall_s": round(answer.wall_s, 2),
            "prompt_s": round(answer.prompt_s, 2), "done": answer.done, "kind": kind, "applied": applied,
            "changed": changed, "tools": [call["name"] for call in answer.calls],
            "resent": sum(decode_diet.call_cost(call["name"], call["arguments"]).excess_tokens for call in writes)}


# --------------------------------------------------------------------------- #
# T: the retry of a step whose thinking was stopped
# --------------------------------------------------------------------------- #

async def stopped_thinking(client, model: str, call, limits: Limits, budget_tokens: int, tries: int) -> tuple[str, int]:
    """(the reasoning, tries used); "" when no try passed the budget: the step is then not one of the setting's."""
    for number in range(1, tries + 1):
        answer = await ask(client, model, call.messages, call.tools, True, call.options, limits,
                           ThinkingBudget(budget_tokens))
        if answer.done == "think_budget":
            return answer.thinking, number
    return "", tries


def read_result(messages: list[dict], call: dict, files: dict[str, str], task: str) -> str | None:
    """What a read would show, without running it: the result the request holds, else the rebuilt file."""
    seen = arms.repeats_a_read(messages, call["name"], call["arguments"], task)
    if seen is not None or call["name"] != "read_file":
        return seen
    text = files.get(relative(call["arguments"].get("path", ""), task))
    return None if text is None else "\n".join(f"{number:>5}  {line}" for number, line in enumerate(text.splitlines(), 1))


async def retry_draw(client, model: str, call, task: str, thinking: str, on: bool, files: dict[str, str],
                     limits: Limits, budget_tokens: int, follow: bool) -> dict:
    """The retry with thinking off, as the engine asks it (on: with the end of the reasoning as a note). Followed: a
    read is answered and the next step asked, as the engine would, until a call acts or FOLLOW_CALLS are used."""
    messages, loop = list(call.messages), arms.carry_loop(model) if on else None
    if on and not arms.carry_note(loop, thinking, messages):
        raise ValueError("the engine added no note: the setting does not cover this model or the reasoning is empty")
    answer = await ask(client, model, messages, call.tools, False, call.options, limits)
    draw = {"acts": answer.acts, "first": [item["name"] for item in answer.calls][:3] or [answer.done],
            "tokens": answer.tokens, "seconds": round(answer.wall_s, 2), "calls": 1, "followed": False}
    if not follow:
        return draw
    seconds, tokens, asked = answer.wall_s, answer.tokens, 1
    while not answer.acts and answer.calls and asked < FOLLOW_CALLS:
        first = answer.calls[0]
        result = read_result(messages, first, files, task)
        if result is None:
            break
        messages = [*messages, {"role": "assistant", "content": answer.content,
                                "tool_calls": [{"function": {"name": first["name"], "arguments": first["arguments"]}}]},
                    {"role": "tool", "content": result, "tool_name": first["name"]}]
        think = arms.next_think(first["name"])
        answer = await ask(client, model, messages, call.tools, think, call.options, limits,
                           ThinkingBudget(budget_tokens) if think else None)
        seconds, tokens, asked = seconds + answer.wall_s, tokens + answer.tokens, asked + 1
        if answer.done == "think_budget" and asked < FOLLOW_CALLS:
            if on:
                arms.carry_note(loop, answer.thinking, messages)
            answer = await ask(client, model, messages, call.tools, False, call.options, limits)
            seconds, tokens, asked = seconds + answer.wall_s, tokens + answer.tokens, asked + 1
    return {**draw, "tokens": tokens, "seconds": round(seconds, 2), "calls": asked, "followed": answer.acts}


__all__ = ["Answer", "Disturbed", "Limits", "OutOfTime", "ask", "changed_lines", "edit_draw", "read_calls",
           "retry_draw", "stopped_thinking"]
