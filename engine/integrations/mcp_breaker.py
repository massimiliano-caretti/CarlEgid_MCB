"""
A circuit breaker per MCP server (MCP-W, TODO 8d(d), 2026-10-24): a server that keeps failing is not called again for
a while, so a turn does not wait CALL_TIMEOUT_S (300 s) on every call of a dead server.

What others do: the circuit breaker of Nygard's "Release It!", as in Hystrix and resilience4j (CLOSED -> OPEN when the
failure rate of a sliding window passes a threshold after a minimum number of calls; OPEN refuses at once for a wait;
HALF_OPEN lets trial calls through, CLOSED again if they succeed); LiteLLM's router puts a failing deployment in a
cooldown. Their defaults (windows of 100 calls) suit services with thousands of calls; a personal assistant calls a
connector a few times per turn, so here:
  - a failure is what says the SERVER is unwell: a timeout, a connection or start-up failure, a transport error. A
    tool's own error result (isError) or a JSON-RPC "invalid params" is the call's fault, never counted;
  - OPEN after CONSECUTIVE failures in a row, or a failure rate >= RATE over the last WINDOW calls (at least MIN_CALLS);
  - OPEN lasts WAIT_S, doubled at every new opening up to WAIT_MAX_S (a server down for hours costs one trial call per
    15 minutes); then HALF_OPEN: ONE trial call at a time (the others are refused while it runs); a success closes it
    (and resets the wait), a failure opens it again;
  - kept in memory: a restart of CarlEgid starts closed (the measured history stays in mcp_stats).
Who uses it: McpRemoteTool.run (before connecting: refusal; after: record), McpRemoteTool.unavailable (find_tools and
the loop's enabling do not offer an open server's tools). The turn's list of tools is NOT changed (its definitions are
the cached prompt prefix): a model calling an open server's tool gets the refusal at once, naming when it retries.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Callable

WINDOW = 8
MIN_CALLS = 4
RATE = 0.5
CONSECUTIVE = 2
WAIT_S = 60.0
WAIT_MAX_S = 900.0
CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


class _Circuit:
    __slots__ = ("outcomes", "streak", "state", "until", "wait", "trial")

    def __init__(self) -> None:
        self.outcomes: deque[bool] = deque(maxlen=WINDOW)    # True = a server failure
        self.streak = 0
        self.state = CLOSED
        self.until = 0.0
        self.wait = 0.0
        self.trial = False


_lock = threading.Lock()
_circuits: dict[str, _Circuit] = {}
_clock: Callable[[], float] = time.monotonic


def _current(circuit: _Circuit, now: float) -> str:
    if circuit.state == OPEN and now >= circuit.until:
        circuit.state = HALF_OPEN
    return circuit.state


def state(server: str) -> str:
    with _lock:
        circuit = _circuits.get(server)
        return _current(circuit, _clock()) if circuit else CLOSED


def blocked_for(server: str) -> float:
    """Seconds until the server may be called again (0 = it may: closed, or half-open with no trial running)."""
    with _lock:
        circuit = _circuits.get(server)
        if circuit is None:
            return 0.0
        now = _clock()
        current = _current(circuit, now)
        if current == OPEN:
            return max(0.0, circuit.until - now)
        return 1.0 if current == HALF_OPEN and circuit.trial else 0.0


def acquire(server: str) -> float:
    """Before a call: 0 = go ahead (in HALF_OPEN this call becomes the trial), else the seconds to wait."""
    with _lock:
        circuit = _circuits.setdefault(server, _Circuit())
        now = _clock()
        current = _current(circuit, now)
        if current == OPEN:
            return max(0.001, circuit.until - now)
        if current == HALF_OPEN:
            if circuit.trial:
                return 1.0
            circuit.trial = True
        return 0.0


def record(server: str, failed: bool) -> None:
    """After a call: failed = the server is unwell (module docstring), not the call's own error."""
    with _lock:
        circuit = _circuits.setdefault(server, _Circuit())
        now = _clock()
        trial, circuit.trial = circuit.trial, False
        circuit.outcomes.append(failed)
        circuit.streak = circuit.streak + 1 if failed else 0
        if not failed and (trial or circuit.state != CLOSED):
            circuit.state, circuit.wait = CLOSED, 0.0              # the trial answered: closed, a clean window
            circuit.outcomes.clear()
            return
        # evaluated after every call, as resilience4j does: a flaky server (one call in two) opens too
        rate = len(circuit.outcomes) >= MIN_CALLS and sum(circuit.outcomes) / len(circuit.outcomes) >= RATE
        if (failed and trial) or circuit.streak >= CONSECUTIVE or rate:
            circuit.wait = min(WAIT_MAX_S, circuit.wait * 2 if circuit.wait else WAIT_S)
            circuit.state, circuit.until = OPEN, now + circuit.wait


def release(server: str) -> None:
    """A trial call that ended without saying anything about the server (refused, cancelled): another may try."""
    with _lock:
        circuit = _circuits.get(server)
        if circuit is not None:
            circuit.trial = False


def summary(server: str) -> dict:
    """{state, retry_in_s} for Settings > Connectors."""
    return {"state": state(server), "retry_in_s": round(blocked_for(server))}


def forget(clock: Callable[[], float] | None = None) -> None:
    """Tests: every circuit closed (clock: an injected monotonic clock)."""
    global _clock
    with _lock:
        _circuits.clear()
        _clock = clock or time.monotonic


__all__ = ["CLOSED", "CONSECUTIVE", "HALF_OPEN", "OPEN", "WAIT_MAX_S", "WAIT_S", "acquire", "blocked_for", "forget",
           "record", "release", "state", "summary"]
