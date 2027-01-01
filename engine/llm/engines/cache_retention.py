"""
Explicit prompt-cache retention (A63-08, beside INF-3's stable prefix): a /v1 client may ask how long the prompt cache
of its request should stay reusable ("prompt_cache_retention", integrations.openai_api.prompt_cache_retention, off by
default). The answer is only what the engine that serves the request can honor as it is configured:

  ollama     the model, and so its prompt cache, stays loaded for ollama.keep_alive after the last request: every
             duration up to that keep_alive ("12h" and "24h" only when it is longer, or forever); Ollama loses it when it
             restarts or unloads the model for another one (a ceiling, not a promise)
  llamacpp   CarlEgid's llama-server keeps a prompt in its slot until another prompt takes the slot, the server stops
             when idle or the engine restarts: "in_memory" only, no duration
  the agent  ("carlegid") picks its model itself: "in_memory" only

The opt-in never changes residency (no other keep_alive is sent, nothing is loaded or kept longer) nor the engine that
serves the request (no other provider is tried for a duration). A value the engine cannot honor is refused with a 400
that names the values it can; a value that is not a retention at all, likewise.

Retention is reported apart from the measured cache hits (the backend's own usage numbers, untouched): the usage of a
JSON answer gets "prompt_cache_retention", every answer the X-CarlEgid-Prompt-Cache-Retention header. Its scope is one
account and one model on one engine (the ledger's key): one caller's opt-in never says another's prompt is kept, nor
another model's. The ledger lives in memory: after CarlEgid restarts no earlier window is claimed, as llama-server's
slots are gone too; a window past its end is forgotten.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any

from engine.llm.engines import OLLAMA

FIELD = "prompt_cache_retention"
HEADER = "X-CarlEgid-Prompt-Cache-Retention"
AGENT = "agent"
IN_MEMORY = "in_memory"
# value -> the seconds it asks for (0 = the engine's own in-memory cache, no duration promised)
RETENTIONS: dict[str, int] = {IN_MEMORY: 0, "5m": 300, "30m": 1800, "1h": 3600, "12h": 43200, "24h": 86400}
LEDGER_SIZE = 1024                       # (account, engine, model) windows kept at most; the oldest go first


def enabled(settings: Any) -> bool:
    """integrations.openai_api.prompt_cache_retention (off: the field is forwarded as before, nothing is checked)."""
    section = (getattr(settings, "integrations", None) or {}).get("openai_api", {}) or {}
    value = section.get(FIELD, False) if isinstance(section, dict) else getattr(section, FIELD, False)
    return value is True


def _keep_alive_s(value: Any) -> float | None:
    """ollama.keep_alive in seconds; None = forever (a negative value); 0 = unloaded at once."""
    text = str(value if value is not None else "").strip().lower()
    if text.startswith("-"):
        return None
    unit = {"s": 1, "m": 60, "h": 3600}.get(text[-1:], None)
    try:
        return max(0.0, float(text[:-1]) * unit if unit else float(text))
    except ValueError:
        return 0.0                       # unreadable: no duration is promised


def supported(engine: str, settings: Any) -> list[str]:
    """The retention values `engine` can honor as configured, shortest first (the capability table's column)."""
    if engine != OLLAMA:                 # llama-server, the agent and any other engine: their own cache, no duration
        return [IN_MEMORY]
    keep = _keep_alive_s(getattr(getattr(settings, "ollama", None), "keep_alive", None))
    return [value for value, seconds in RETENTIONS.items() if keep is None or seconds <= keep]


@dataclass
class Retention:
    value: str
    engine: str
    seconds: int


class RetentionError(ValueError):
    """A value that is not a retention, or one the engine cannot honor: the client's 400."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code

    def body(self) -> dict:
        return {"error": {"message": str(self), "type": "invalid_request_error", "param": FIELD, "code": self.code}}


def take(body: dict) -> Any:
    """The requested value, taken out of the body (the backend does not know the field); None = not asked."""
    return body.pop(FIELD, None)


def check(value: Any, engine: str, settings: Any) -> Retention:
    """The opt-in validated for the engine that serves the request (RetentionError otherwise)."""
    if not isinstance(value, str) or value not in RETENTIONS:
        raise RetentionError(f"{FIELD} must be one of {', '.join(RETENTIONS)}; got {value!r}",
                             "unknown_prompt_cache_retention")
    can = supported(engine, settings)
    if value not in can:
        why = ("its keep_alive (ollama.keep_alive) is shorter" if engine == OLLAMA else
               "it keeps no prompt cache for a set time")
        raise RetentionError(f"{FIELD} {value!r} cannot be honored by {engine}: {why}. Supported here: "
                             f"{', '.join(can)}. Residency and the engine are never changed for it.",
                             "unsupported_prompt_cache_retention")
    return Retention(value=value, engine=engine, seconds=RETENTIONS[value])


def account_of(caller: Any) -> str:
    """The account of a /v1 caller: a per-user key's user (or the key itself), else the owner at this computer."""
    if caller is None:
        return "owner"
    who = getattr(caller, "user_id", None) or f"key:{getattr(caller, 'key_id', '')}"
    return hashlib.sha256(str(who).encode()).hexdigest()[:16]


class Ledger:
    """The open retention windows, by (account, engine, model): in memory only (gone with a restart)."""

    def __init__(self, clock=time.time, size: int = LEDGER_SIZE):
        self._clock, self._size = clock, size
        self._windows: dict[tuple[str, str, str], float] = {}

    def open(self, account: str, model: str, retention: Retention) -> dict[str, Any]:
        """Records this request's window and says what it is (never the hits: those are the backend's numbers)."""
        now, key = self._clock(), (account, retention.engine, model)
        self._windows = {k: end for k, end in self._windows.items() if end > now}         # past windows forgotten
        renewed = key in self._windows
        expires = now + retention.seconds if retention.seconds else None
        self._windows.pop(key, None)
        if expires is not None:
            self._windows[key] = expires
            while len(self._windows) > self._size:
                self._windows.pop(next(iter(self._windows)))
        return {"requested": retention.value, "engine": retention.engine, "retained_for_s": retention.seconds or None,
                "expires_at": int(expires) if expires is not None else None, "renewed": renewed,
                "scope": "account+model", "survives_restart": False}


LEDGER = Ledger()


def header_value(report: dict[str, Any]) -> str:
    parts = [report["requested"], f"engine={report['engine']}"]
    if report.get("expires_at") is not None:
        parts.append(f"expires_at={report['expires_at']}")
    return "; ".join(parts)
