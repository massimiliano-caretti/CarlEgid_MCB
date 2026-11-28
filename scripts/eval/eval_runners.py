"""
Running the model in the capability evaluation (scripts/eval/run_eval.py): the think budget, the Ollama and engine
runners, and one case run end to end.
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import learning_counts  # noqa: E402
from eval_grading import ERROR, NO_ANSWER, build_prompt, grade  # noqa: E402

DEFAULT_TOKENS = 4096
SOFT_LIMIT_REPLY_BUDGET = 1024
HARD_LIMIT_REPLY_BUDGET = 512
CHARS_PER_TOKEN = 4                                # streaming estimate; Ollama's eval_count is recorded at the end
REASONING_TAIL_CHARS = 6000                        # reasoning carried into the "write the answer now" request
CASE_TIMEOUT_S = 900

SYSTEM_PROMPT = ("You are solving an evaluation question. Reason carefully. "
                 "The final answer must follow the requested format exactly.")
CLOSE_THINKING_NOTE = ("The reasoning budget is used up. Do not reason any further: using the reasoning so far, "
                       "write the final line now, exactly in the requested format.")
# Phrases that show the reasoning has reached its conclusion (soft limit: close it there).
SOFT_CLOSE_CUES = re.compile(r"(final answer|the answer is|answer\s*:|so the answer|therefore,? the|"
                             r"i am confident|i'm confident|that settles|this confirms)", re.IGNORECASE)


@dataclass
class ThinkBudget:
    """Soft/hard limits on the reasoning, in (estimated) tokens of the generation budget."""
    max_tokens: int = DEFAULT_TOKENS
    soft_reply: int = SOFT_LIMIT_REPLY_BUDGET
    hard_reply: int = HARD_LIMIT_REPLY_BUDGET

    def check(self, thinking: str) -> str | None:
        """'hard' / 'soft' when the reasoning must be closed now, None to let it continue."""
        remaining = self.max_tokens - len(thinking) // CHARS_PER_TOKEN
        if remaining <= self.hard_reply:
            return "hard"
        if remaining <= self.soft_reply and SOFT_CLOSE_CUES.search(thinking[-400:]):
            return "soft"
        return None


@dataclass
class RunOutput:
    output: str = ""
    thinking: str = ""
    seconds: float = 0.0
    truncated: bool = False
    think_close: str | None = None
    error: str | None = None
    steps: int = 0
    tokens: int | None = None
    extra: dict = field(default_factory=dict)
    memory: dict | None = None        # engine mode: lessons / skills / feedback rules after the case (must stay still)


def close_request(prompt: str, thinking: str) -> str:
    """Request that turns a cut reasoning into the final answer line."""
    tail = thinking[-REASONING_TAIL_CHARS:]
    return f"{prompt}\n\nYour reasoning so far:\n{tail}\n\n{CLOSE_THINKING_NOTE}"


class OllamaRunner:
    """Raw-model mode: /api/chat of Ollama, no CarlEgid prompts or tools."""

    def __init__(self, client: httpx.Client, base_url: str, model: str, think: str = "auto",
                 temperature: float | None = None, num_ctx: int | None = None, timeout_s: float = CASE_TIMEOUT_S):
        self.client, self.base, self.model = client, base_url.rstrip("/"), model
        self.think_mode, self.temperature, self.num_ctx, self.timeout_s = think, temperature, num_ctx, timeout_s
        self._thinking_capable: bool | None = None

    def thinking_capable(self) -> bool:
        if self._thinking_capable is None:
            try:
                info = self.client.post(f"{self.base}/api/show", json={"model": self.model}).json()
                self._thinking_capable = "thinking" in (info.get("capabilities") or [])
            except (httpx.HTTPError, ValueError):
                self._thinking_capable = False
        return self._thinking_capable

    def think_enabled(self) -> bool | None:
        """True/False to send as "think", None when the model has no thinking switch."""
        if not self.thinking_capable():
            if self.think_mode == "on":
                print(f"    note: {self.model} does not support thinking; running without", file=sys.stderr)
            return None
        return self.think_mode != "off"

    def _stream(self, messages: list[dict], think: bool | None, num_predict: int, budget: ThinkBudget | None,
                deadline: float) -> RunOutput:
        options = {"num_predict": num_predict}
        if self.temperature is not None:
            options["temperature"] = self.temperature
        if self.num_ctx:
            options["num_ctx"] = self.num_ctx
        payload = {"model": self.model, "messages": messages, "stream": True, "options": options}
        if think is not None:
            payload["think"] = think
        out = RunOutput(steps=1)
        with self.client.stream("POST", f"{self.base}/api/chat", json=payload) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])
                message = chunk.get("message") or {}
                if message.get("thinking"):
                    out.thinking += message["thinking"]
                    if budget and not out.output:
                        out.think_close = budget.check(out.thinking)
                        if out.think_close:
                            break                       # closing the stream stops the generation
                out.output += message.get("content") or ""
                if chunk.get("done"):
                    out.truncated = chunk.get("done_reason") == "length"
                    out.tokens = chunk.get("eval_count")
                    break
                if time.monotonic() > deadline:
                    out.truncated, out.error = True, "timeout"
                    break
        return out

    def run(self, case: dict, prompt: str, budget: ThinkBudget) -> RunOutput:
        started = time.monotonic()
        deadline = started + self.timeout_s
        think = self.think_enabled()
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}]
        out = self._stream(messages, think, budget.max_tokens, budget if think else None, deadline)
        if out.think_close:
            messages[1] = {"role": "user", "content": close_request(prompt, out.thinking)}
            final = self._stream(messages, False if think is not None else None, budget.hard_reply, None,
                                 time.monotonic() + self.timeout_s)
            out.output, out.truncated, out.steps = final.output, final.truncated, 2
            out.tokens = (len(out.thinking) // CHARS_PER_TOKEN) + (final.tokens or 0)
        out.seconds = round(time.monotonic() - started, 1)
        return out


class EngineRunner:
    """Engine mode: a temporary CarlEgid chat (same prompts, routing and profiles as the interface).
    No computer access: permission requests are refused."""

    def __init__(self, client: httpx.Client, base: str, model: str, profile: str | None = None, think: bool = False,
                 effort: str = "normal", timeout_s: float = CASE_TIMEOUT_S, freeze_memory: bool = True):
        self.client, self.base, self.model, self.profile = client, base, model, profile
        self.think, self.effort, self.timeout_s = think, effort, timeout_s
        self.freeze_memory = freeze_memory     # no learned lessons/skills/rules used, nothing learned (repeatable)

    def _turn(self, conversation_id: str, message: str, think: bool, budget: ThinkBudget | None,
              deadline: float) -> RunOutput:
        body = {"conversation_id": conversation_id, "message": message, "model": self.model, "think": think,
                "profile": self.profile, "computer_access": False, "full_access": False, "effort": self.effort,
                "freeze_memory": self.freeze_memory, "self_note": False}   # a test turn: the self untouched
        out = RunOutput()
        with self.client.stream("POST", f"{self.base}/api/chat", json=body) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                kind = event.get("type")
                if kind == "message_start":
                    out.steps += 1
                elif kind == "token":
                    out.output += event.get("text", "")
                elif kind == "thinking":
                    out.thinking += event.get("text", "")
                    if budget and not out.output:
                        out.think_close = budget.check(out.thinking)
                        if out.think_close:
                            break
                elif kind == "permission_request":
                    self.client.post(f"{self.base}/api/permissions/{event['request_id']}", json={"decision": "deny"})
                elif kind == "error":
                    out.error = event.get("text") or event.get("message") or str(event)
                elif kind == "done":
                    break
                if time.monotonic() > deadline:
                    out.truncated, out.error = True, "timeout"
                    break
        return out

    def _stop(self, conversation_id: str) -> None:
        self.client.post(f"{self.base}/api/chat/{conversation_id}/stop")
        for _ in range(30):
            try:
                if not self.client.get(f"{self.base}/api/chat/{conversation_id}/busy").json().get("busy"):
                    return
            except (httpx.HTTPError, ValueError):
                return
            time.sleep(0.5)

    def run(self, case: dict, prompt: str, budget: ThinkBudget) -> RunOutput:
        started = time.monotonic()
        conversation = self.client.post(f"{self.base}/api/conversations", json={"temporary": True}).json()
        conversation_id = conversation["id"]
        try:
            message = f"{SYSTEM_PROMPT}\n\n{prompt}"
            out = self._turn(conversation_id, message, self.think, budget if self.think else None,
                             started + self.timeout_s)
            if out.think_close or out.error == "timeout":
                self._stop(conversation_id)
            if out.think_close:
                final = self._turn(conversation_id, close_request(prompt, out.thinking), False, None,
                                   time.monotonic() + self.timeout_s)
                out.output, out.truncated, out.steps = final.output, final.truncated, out.steps + final.steps
                out.error = final.error
        finally:
            try:
                self.client.delete(f"{self.base}/api/conversations/{conversation_id}")
            except httpx.HTTPError:
                pass
        out.seconds = round(time.monotonic() - started, 1)
        out.memory = learning_counts(self.client, self.base)
        return out


def case_budget(case: dict, args, retry: bool = False) -> ThinkBudget:
    """--tokens wins; otherwise the case's own max_tokens or the default. A retry doubles it."""
    tokens = args.tokens or case.get("max_tokens") or DEFAULT_TOKENS
    if retry:
        tokens *= 2
    return ThinkBudget(tokens, args.soft_limit_reply_budget, args.hard_limit_reply_budget)


def run_case(runner, case: dict, args, labels: dict, retry: bool = False) -> tuple[dict, dict]:
    """(result, trace record) of one case."""
    prompt = build_prompt(case)
    budget = case_budget(case, args, retry)
    try:
        out = runner.run(case, prompt, budget)
    except Exception as exc:                          # one broken case does not stop the evaluation
        out = RunOutput(error=f"{type(exc).__name__}: {exc}")
    if out.error and out.error != "timeout" and not out.output:
        graded = {"status": ERROR, "got": NO_ANSWER, "passed": False, "format_ok": False}
    else:
        graded = grade(case, out.output, out.truncated)
    result = {"id": case["id"], "suite": case.get("suite"), "kind": case["kind"],
              "difficulty": case.get("difficulty"), **labels, **graded, "expected": case["answer"],
              "seconds": out.seconds, "steps": out.steps, "tokens": out.tokens, "max_tokens": budget.max_tokens,
              "truncated": out.truncated, "think_close": out.think_close, "error": out.error,
              "attempt": 2 if retry else 1, "memory": out.memory,
              "freeze_memory": getattr(runner, "freeze_memory", None)}
    trace = {"type": "case", **result, "prompt": prompt, "output": out.output, "thinking": out.thinking}
    return result, trace
