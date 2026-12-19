"""
A small CPU model as an optional cognitive assistant, as an experiment arm only (RSN-10, the client; switch
reasoning.assistant_model, OFF). No model is downloaded here: its model needs the owner's OK (RSN-SMALL-MODEL).

On a hard turn whose structure is known (RSN-1) and whose single hint slot is still free after every higher source
(simulation > method > rule > plan > experience: slot.py), the client sends a COMPACT sub-problem (the structure's
abstract form: objective, relation and constraint kinds, domains, properties, a few essential facts; no file, no
chat) to a small model on a CPU-only llama-server on this computer (reasoning.assistant_url, loopback only), asking
for a schema-constrained answer {"abstain": bool, "hint": str}. Within reasoning.assistant_timeout_s (3 s) the
answer is checked (the schema, one line, no code, a length cap); a hint takes the slot as source "assistant", an
abstain or any failure (timeout, refused connection, a wrong answer) falls back to today: the slot stays as it was,
and what happened is recorded (exposure.assistant, item_ms). With the slot held, the server is not asked and the
assistant is recorded as suppressed. No tool authority: the request carries no tools and the answer is only text in
the optional hint line.

server_command() writes the llama-server command for the experiment (-ngl 0: CPU only; --threads capped at half the
cores so the GPU runtime's own threads are not starved); starting it is the experiment's job, never this turn's.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

ASSISTANT_VERSION = 1
HINT_CHARS = 200
ESSENTIAL_SHOWN = 3
FACT_CHARS = 120
ANSWER_TOKENS = 96
LOOPBACK = ("127.0.0.1", "localhost", "::1")
ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["abstain", "hint"],
                 "properties": {"abstain": {"type": "boolean"}, "hint": {"type": "string", "maxLength": HINT_CHARS}}}
# Model-facing (English), the small model's only instruction
SYSTEM = ("You see an abstract problem structure. If one known method or principle clearly fits it, give it as ONE "
          "short hint (at most 30 words, no code). If you are not sure, abstain. Answer only the JSON object "
          "{\"abstain\": true|false, \"hint\": \"...\"}.")
HINT, ABSTAIN, FALLBACK, NOT_ASKED = "hint", "abstain", "fallback", "not_asked"


@dataclass
class Answer:
    outcome: str                         # hint | abstain | fallback | not_asked
    hint: str = ""
    reason: str = ""
    ms: float = 0.0

    def record(self) -> dict[str, Any]:
        return {"version": ASSISTANT_VERSION, "outcome": self.outcome, "reason": self.reason, "ms": round(self.ms, 3),
                "hint_chars": len(self.hint)}


def _settings(settings: Any) -> Any:
    return getattr(settings, "reasoning", None)


def enabled(settings: Any) -> bool:
    return getattr(_settings(settings), "assistant_model", False) is True


def compact(structure: Any) -> dict[str, Any]:
    """The sub-problem the small model sees: the structure's abstract form (flags, kinds, a few short facts)."""
    return {"objective": structure.objective, "relations": sorted(structure.relation_kinds()),
            "constraints": sorted(structure.constraint_kinds()), "domains": sorted(structure.domains()),
            "properties": sorted(structure.properties), "quantities": len(structure.quantities),
            "essential": [str(fact)[:FACT_CHARS] for fact in structure.essential[:ESSENTIAL_SHOWN]]}


def request_body(structure: Any, model: str = "") -> dict[str, Any]:
    """The OpenAI-compatible request (llama-server /v1/chat/completions), schema-constrained, no tools."""
    body = {"messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": json.dumps(compact(structure), sort_keys=True)}],
            "temperature": 0, "max_tokens": ANSWER_TOKENS, "stream": False,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "hint", "strict": True, "schema": ANSWER_SCHEMA}}}
    if model:
        body["model"] = model
    return body


def check(payload: Any) -> Answer:
    """The server's answer checked: a hint, an abstain, or a fallback with its reason."""
    try:
        content = payload["choices"][0]["message"]["content"]
        answer = json.loads(content) if isinstance(content, str) else None
    except (KeyError, IndexError, TypeError, ValueError):
        return Answer(FALLBACK, reason="unreadable answer")
    if not isinstance(answer, dict) or set(answer) != {"abstain", "hint"} \
            or not isinstance(answer["abstain"], bool) or not isinstance(answer["hint"], str):
        return Answer(FALLBACK, reason="answer outside the schema")
    if answer["abstain"]:
        return Answer(ABSTAIN, reason="the model abstained")
    hint = " ".join(answer["hint"].split())
    if not hint:
        return Answer(FALLBACK, reason="empty hint")
    if len(hint) > HINT_CHARS or "```" in hint or "\n" in answer["hint"].strip():
        return Answer(FALLBACK, reason="hint not one short line of text")
    return Answer(HINT, hint=hint)


def local_url(url: str) -> bool:
    parsed = urlparse(url or "")
    return parsed.scheme == "http" and (parsed.hostname or "") in LOOPBACK


async def ask(settings: Any, structure: Any, transport: Any = None) -> Answer:
    """One schema-constrained question to the local server, within the timeout; never raises."""
    from engine.core.platform.http_client import LOCAL, make_client

    reasoning = _settings(settings)
    url = str(getattr(reasoning, "assistant_url", "") or "")
    timeout = float(getattr(reasoning, "assistant_timeout_s", 3.0) or 3.0)
    started = time.perf_counter()
    if not local_url(url):
        return Answer(FALLBACK, reason="no local server configured (reasoning.assistant_url, loopback only)")
    options = {"transport": transport} if transport is not None else {}
    try:
        async with make_client(LOCAL, timeout=timeout, **options) as client:
            response = await asyncio.wait_for(
                client.post(url.rstrip("/") + "/v1/chat/completions",
                            json=request_body(structure, str(getattr(reasoning, "assistant_name", "") or ""))),
                timeout)
        if response.status_code != 200:
            found = Answer(FALLBACK, reason=f"HTTP {response.status_code}")
        else:
            found = check(response.json())
    except asyncio.TimeoutError:
        found = Answer(FALLBACK, reason=f"timeout after {timeout:g} s")
    except Exception as exc:                            # refused, reset, unreadable: today's turn goes on
        found = Answer(FALLBACK, reason=f"{type(exc).__name__}")
    found.ms = (time.perf_counter() - started) * 1000
    return found


async def apply_turn(loop: Any, contract: Any, structure: Any, exposure: Any, transport: Any = None) -> Answer:
    """Ask only with the slot free; the hint takes it as source "assistant"; everything recorded."""
    from engine.agents.reasoning import slot

    if exposure.hint_sent or getattr(contract, "hint", ""):
        holder = exposure.hint_source or "outside the record"
        exposure.suppressed[slot.ASSISTANT] = f"not asked: slot held by {holder}"
        found = Answer(NOT_ASKED, reason=f"slot held by {holder}")
    else:
        settings = getattr(getattr(loop, "_services", None), "settings", None)
        found = await ask(settings, structure, transport)
        if found.outcome == HINT:
            key = f"assistant@{ASSISTANT_VERSION}:{hashlib.sha1(found.hint.encode()).hexdigest()[:8]}"
            slot.place(contract, exposure, slot.ASSISTANT, key, f"(from a small helper model) {found.hint}")
    exposure.assistant = found.record()
    exposure.item_ms["assistant"] = round(found.ms, 3)
    return found


def threads_for(requested: int, cores: int | None = None) -> int:
    """The CPU threads of the small model: what was asked, at most half the cores (at least 1)."""
    cores = cores or os.cpu_count() or 2
    return max(1, min(int(requested or 1), cores // 2))


def server_command(binary: str, model_path: str, port: int, threads: int, context: int = 2048,
                   cores: int | None = None) -> list[str]:
    """The CPU-only llama-server command for the experiment (loopback, one slot, capped threads)."""
    count = str(threads_for(threads, cores))
    return [binary or "llama-server", "-m", model_path, "--host", "127.0.0.1", "--port", str(int(port)),
            "-ngl", "0", "--threads", count, "--threads-batch", count, "-c", str(int(context)), "--parallel", "1"]
