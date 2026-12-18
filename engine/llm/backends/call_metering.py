"""
The meter around every model call of OllamaClient (engine/llm/speeds/inference_metrics.py): its two entry points,
chat_stream and chat, carry the decorators below, so every engine behind them (Ollama, CarlEgid's llama-server,
colibri, vLLM, an endpoint) is measured the same way, and nothing else changes for the caller.

  metered_stream     a streamed call: the time to the first piece, the gaps between pieces, the end and how it ended
                     (ok / error / stopped: the reader stopped reading, the user's stop or a repetition guard)
  metered_call       a call answered in one body: its total time and how it ended
  note_final(...)    call_observers.observe_final hands the final chunk (counts, the engine's own durations, the
                     cached / fresh prompt tokens) to the call of this context
  ApiTag, API_CLIENT the /v1 probe (engine/api/compat/monitor_middleware.py) tags the calls a /v1 request makes with
                     its client; a request no call measured was forwarded as it is, and the probe records it itself

Who served a call: "<model>@<engine>" names its endpoint (colibri, vllm, an endpoint), else OllamaClient.served_by
("llamacpp" = CarlEgid's llama-server, "" = Ollama). What the turn asked for (the engine requested, a fallback and
why, RT-3) comes from the turn's engine route when the selector's turn_route module is loaded (sys.modules: nothing
is imported for it). The cost per call is a few microseconds, per piece well under one.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import sys
from typing import Any, AsyncIterator, Callable

from engine.llm.residency import warm_state
from engine.llm.speeds import inference_metrics
from engine.llm.speeds.inference_metrics import CURRENT

ENGINE_NAMES = {"": "ollama", "llamacpp": "llama-server", "openai_compatible": "endpoint"}


class ApiTag:
    """The /v1 request a call belongs to: its client, and whether a call of it was measured."""

    __slots__ = ("client", "metered")

    def __init__(self, client: str):
        self.client = client
        self.metered = False


API_CLIENT: contextvars.ContextVar[ApiTag | None] = contextvars.ContextVar("carlegid_api_client", default=None)


def client_label() -> str:
    """Who asked: a /v1 client (its User-Agent product), a chat's own step ("chat"), or anything else ("background":
    titles, summaries, memories, indexing...)."""
    tag = API_CLIENT.get()
    if tag is not None:
        tag.metered = True
        return f"API {tag.client}".strip()
    return "chat" if warm_state.is_main_call() else "background"


def engine_label(client: Any, model: str) -> str:
    if "@" in model:
        return model.rsplit("@", 1)[1] or "endpoint"
    served = (getattr(client, "served_by", None) or {}).get(model)
    if served is None:
        return "unknown"
    return ENGINE_NAMES.get(served, served)


def route_of(model: str, engine: str) -> dict | None:
    """The turn's attribution of a call of `model` answered by `engine` (None: no route, the selector never ran)."""
    routes = sys.modules.get("engine.llm.engines.turn_route")
    return routes.attribution(model, engine) if routes is not None else None


def _options(args: tuple, kwargs: dict) -> dict:
    """The `options` of chat_stream / chat(model, messages, tools, think, options)."""
    options = kwargs.get("options", args[3] if len(args) > 3 else None)
    return options if isinstance(options, dict) else {}


def _context(options: dict) -> int | None:
    try:
        return int(options.get("num_ctx") or 0) or None
    except (TypeError, ValueError):
        return None


def _is_piece(chunk: dict) -> bool:
    message = chunk.get("message")
    return bool(message) and bool(message.get("content") or message.get("thinking") or message.get("tool_calls"))


def _outcome(error: BaseException | None) -> tuple[str, str]:
    if error is None:
        return "ok", ""
    if isinstance(error, (GeneratorExit, asyncio.CancelledError)):
        return "stopped", ""
    return "error", type(error).__name__


def _forget(token: contextvars.Token) -> None:
    try:
        CURRENT.reset(token)
    except ValueError:                                # closed from another context (a finalizer): nothing to undo
        pass


async def _metered(client: Any, model: str, options: dict, stream: AsyncIterator[dict]) -> AsyncIterator[dict]:
    call = inference_metrics.metrics().begin(model, client_label(), True, _context(options))
    token, failure = CURRENT.set(call), None
    try:
        async for chunk in stream:
            if _is_piece(chunk):
                call.piece()
            yield chunk
    except BaseException as exc:                      # recorded, then raised as before (a stop included)
        failure = exc
        raise
    finally:
        _forget(token)
        engine = engine_label(client, model)
        call.end(engine, *_outcome(failure), route=route_of(model, engine))
        closer = getattr(stream, "aclose", None)
        if failure is not None and closer is not None:
            await closer()                            # the inner stream ends now, not at a later collection


def metered_stream(method: Callable) -> Callable:
    """Decorator of OllamaClient.chat_stream (an async generator method)."""
    @functools.wraps(method)
    def wrapper(self, model: str, *args: Any, **kwargs: Any) -> AsyncIterator[dict]:
        return _metered(self, model, _options(args, kwargs), method(self, model, *args, **kwargs))
    return wrapper


def metered_call(method: Callable) -> Callable:
    """Decorator of OllamaClient.chat (a coroutine method)."""
    @functools.wraps(method)
    async def wrapper(self, model: str, *args: Any, **kwargs: Any) -> Any:
        call = inference_metrics.metrics().begin(model, client_label(), False, _context(_options(args, kwargs)))
        token, failure = CURRENT.set(call), None
        try:
            return await method(self, model, *args, **kwargs)
        except BaseException as exc:
            failure = exc
            raise
        finally:
            _forget(token)
            engine = engine_label(self, model)
            call.end(engine, *_outcome(failure), route=route_of(model, engine))
    return wrapper


def note_final(final: dict, new_tokens: int | None) -> None:
    """The final chunk (or body) of the call of this context, with the fresh prompt tokens Ollama's tracker inferred."""
    call = CURRENT.get()
    if call is not None and not call.ended:
        call.final, call.new_tokens = final, new_tokens


__all__ = ["API_CLIENT", "ApiTag", "client_label", "engine_label", "metered_call", "metered_stream", "note_final"]
