"""
A colibrì / vLLM / Strata server CarlEgid has just started is READY only when it proves it can serve the turn (RT-3),
not when GET /health answers. lifecycle._start calls after_start() once the server answers /health and lists the model
it was started for (RT-1); then, in order:

  weights      the model's row of GET /v1/models: when it names the file it serves ("root", vLLM's model folder;
               "path" / "model_path" of the others) that file must be the one CarlEgid started it with (the folder,
               the GGUF of the colibrì import, the run config or its model file); another file under the same name is
               another model. A row that names no file: the start command named it (CarlEgid's own process)
  tools        and one real answer: POST /v1/chat/completions with the payload a turn sends (wire.request_payload: the
               model id, a one-line prompt, one tool, thinking off, a few tokens), within what is left of
               engines.start_timeout_s. A server that refuses tool calls (vLLM without --enable-auto-tool-choice) or
               answers an error, nothing or no choice is not ready: lifecycle stops it and the turn falls back with
               the reason. Any generated token proves the inference ran (an answer of only an EOS token included:
               RT-4's Inkling case is an engine that works)

The outcome is kept in data/engines/owned.json under the engine's entry ("ready": ok, reason, checks, at), read by
lifecycle.state (GET /api/engines) and model_states.state. A server another program started is never checked here
(it is used as it is, as before). Tests give the lifecycle a probe with models() and infer(); the real HttpProbe is
served by the HTTP functions below (nothing of this module is imported until a start).
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from engine.llm.engines import COLIBRI, LABELS, STRATA

logger = logging.getLogger(__name__)

PROMPT = "Reply with the single word: ready."
MAX_TOKENS = 16
MIN_TIMEOUT_S = 60.0
PATH_KEYS = ("root", "path", "model_path")
TOOL = {"type": "function", "function": {"name": "note", "description": "Write a short note.",
                                         "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                                                        "required": ["text"]}}}
NOT_CHECKED = "not checked"


async def _http_models(url: str, key: str = "") -> list[dict]:
    import httpx

    from engine.core.platform.http_client import make_client

    try:
        async with make_client("local", timeout=5, headers={"Authorization": f"Bearer {key}"} if key else {}) as client:
            body = (await client.get(f"{url.rstrip('/')}/models")).json()
    except (httpx.HTTPError, ValueError, OSError):
        return []
    rows = body.get("data") if isinstance(body, dict) else None
    return [row for row in rows or [] if isinstance(row, dict)]


async def _http_infer(url: str, key: str, payload: dict, timeout_s: float) -> tuple[int, Any]:
    """(HTTP status, JSON body or the error's text); status 0 = no answer."""
    import httpx

    from engine.core.platform.http_client import make_client

    headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
    try:
        async with make_client("local", timeout=httpx.Timeout(timeout_s, connect=10.0), headers=headers) as client:
            response = await client.post(f"{url.rstrip('/')}/chat/completions", json=payload)
    except (httpx.HTTPError, OSError) as exc:
        return 0, f"{type(exc).__name__}: {exc}"
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, response.text[:300]


def _method(probe: Any, name: str, default: Any) -> Any:
    """The probe's own method (a test's fake), the HTTP one for the real HttpProbe, None for an older fake."""
    from engine.llm.engines.lifecycle import HttpProbe

    found = getattr(probe, name, None)
    return found if found is not None else default if isinstance(probe, HttpProbe) else None


def _real(path: str) -> str:
    return os.path.realpath(os.path.expanduser(path)) if path else ""


def expected_files(owned: Any) -> set[str]:
    """The files a server CarlEgid started may name for its model: its model_path, and the GGUF of a colibrì import
    or the model file of a Strata run config."""
    from engine.llm.engines import identity

    found = {_real(owned.model_path)}
    if owned.engine == COLIBRI:
        item = identity.colibri_import(owned.model_path, owned.model_id)
        if item is not None and item.weights is not None:
            found.add(item.weights.path)
    if owned.engine == STRATA:
        config = identity.strata_config(owned.model_path, owned.model_id)
        if config is not None and config.model_file:
            found.add(_real(config.model_file))
    return {path for path in found if path}


def weights_problem(owned: Any, rows: list[dict]) -> tuple[str, str]:
    """(check, problem) of the weights the server says it serves for its model."""
    row = next((row for row in rows if str(row.get("id") or "") == owned.model_id), None)
    named = next((str(row[key]) for key in PATH_KEYS if row and isinstance(row.get(key), str) and row[key]), "")
    if not named:
        return "named by the start command", ""
    if _real(named) in expected_files(owned) or named == owned.model_id:     # vLLM's root may repeat the name
        return f"reported: {named}", ""
    return f"reported: {named}", (f"{LABELS[owned.engine]} serves {owned.model_id} from {named}, not from "
                                  f"{owned.model_path}: another file is another model")


def answer_problem(status: int, body: Any) -> str:
    """Why the test request's answer is not a real inference ("" = it is)."""
    if status == 0:
        return f"no answer to a test request ({str(body)[:200]})"
    text = str(body)[:300]
    if status != 200:
        if status in (400, 422) and "tool" in text.lower():
            return f"it refuses tool calls (HTTP {status}: {text[:200]})"
        return f"the test request failed (HTTP {status}: {text[:200]})"
    choices = body.get("choices") if isinstance(body, dict) else None
    first = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else None
    if first is None:
        return "the test request got no answer (no choice)"
    message = first.get("message") or {}
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    wrote = bool(message.get("content") or message.get("reasoning_content") or message.get("reasoning")
                 or message.get("tool_calls")) or int(usage.get("completion_tokens") or 0) > 0
    return "" if wrote else "the test request's answer is empty (no token generated)"


def payload(engine: str, model_id: str) -> dict:
    """What a turn would send: CarlEgid's own wire format, thinking off, a few tokens."""
    from engine.llm.backends.openai_compatible.local_server import SERVERS
    from engine.llm.backends.openai_compatible.wire import request_payload

    return request_payload(model_id, [{"role": "user", "content": PROMPT}], [TOOL],
                           {"num_predict": MAX_TOKENS, "temperature": 0}, stream=False, think=False,
                           reasoning=SERVERS[engine].reasoning if engine in SERVERS else "")


async def after_start(lifecycle: Any, owned: Any, timeout_s: float) -> str:
    """The checks after a start (module docstring): "" = ready, else why not. Recorded in owned.json. Never raises."""
    checks: dict[str, str] = {"health": "ok", "served": "ok"}
    problem = ""
    try:
        key = lifecycle._key(owned.engine)
        models = _method(lifecycle.probe, "models", _http_models)
        rows = await models(owned.url, key) if models is not None else []
        checks["weights"], problem = weights_problem(owned, rows) if models is not None else (NOT_CHECKED, "")
        infer = _method(lifecycle.probe, "infer", _http_infer)
        if not problem and infer is not None:
            status, body = await infer(owned.url, key, payload(owned.engine, owned.model_id),
                                       max(MIN_TIMEOUT_S, timeout_s))
            problem = answer_problem(status, body)
            checks["tools"] = "refused" if "tool calls" in problem else "ok" if status == 200 else NOT_CHECKED
            checks["answer"] = "ok" if not problem else "failed"
        elif infer is None:
            checks["answer"] = checks["tools"] = NOT_CHECKED
    except Exception as exc:                              # a check that breaks is a server not proven ready
        logger.warning("%s readiness not checked: %s", LABELS.get(owned.engine, owned.engine), exc, exc_info=True)
        problem = f"readiness not checked: {type(exc).__name__}: {exc}"
    record(lifecycle, owned, problem, checks)
    if problem:
        logger.warning("%s (pid %s) is not ready: %s", LABELS[owned.engine], owned.pid, problem)
    return f"{LABELS[owned.engine]} is not ready: {problem}" if problem else ""


def record(lifecycle: Any, owned: Any, problem: str, checks: dict[str, str]) -> None:
    """The outcome under the engine's entry of owned.json (its process only: a later start replaces it)."""
    entries = lifecycle._load()
    entry = entries.get(owned.engine)
    if not isinstance(entry, dict) or entry.get("pid") != owned.pid:
        return
    entry["ready"] = {"ok": not problem, "reason": problem, "checks": checks, "at": round(time.time(), 3)}
    lifecycle._save(entries)


__all__ = ["MAX_TOKENS", "PROMPT", "TOOL", "after_start", "answer_problem", "expected_files", "payload", "record",
           "weights_problem"]
