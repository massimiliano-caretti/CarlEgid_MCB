"""
Scenarios of the coding benchmark (P2-10), applied to any v2 / external task with --scenario:

  delegation   the prompt asks to hand the work to a sub-agent; the row counts the delegations (delegate_task /
               delegate_parallel / delegate calls) and the task is graded as usual
  concurrent   a second client asks a plain chat question in another conversation CONCURRENT_AFTER_S into the
               task's turn; the row says whether it was answered and in how long (two clients at once)
  turns30      29 follow-up turns in the same conversation after the task (the owner's long working chats): each
               turn's wall and prompt tokens, so the growth of a long chat is measured; graded after the last turn,
               so a follow-up that breaks the work fails the task; CARLEGID_BENCH_FOLLOW_UPS=N runs only the first N
               (a quick check of one change)

The task's grading, constraints and record fields stay the same; the scenario adds row["scenario"] and its numbers.
"""

from __future__ import annotations

import os
import threading
import time

import httpx

import bench_hygiene as hygiene

SCENARIOS = ("delegation", "concurrent", "turns30")
DELEGATE_TOOLS = ("delegate_task", "delegate_parallel", "delegate")
DELEGATION_NOTE = ("\n\nHand this work to a sub-agent (delegate it) and check its result before you answer.")
CONCURRENT_AFTER_S = 20.0
CONCURRENT_QUESTION = "Mentre lavori: in una frase, che differenza c'è tra una lista e una tupla in Python?"
CONCURRENT_BUDGET_S = 600.0
# Follow-ups of a working chat: questions, checks and small requests that must not break the work
FOLLOW_UPS = (
    "Riassumi in tre righe cosa hai cambiato.", "Esegui di nuovo i test visibili e dimmi il risultato.",
    "Quale file hai modificato di più?", "C'è un caso limite che non hai coperto?",
    "Spiegami la modifica principale come a un collega.", "I nomi che hai usato sono coerenti con il resto?",
    "Ci sono import non più usati?", "Ricontrolla lo stato di git: cosa risulta modificato?",
    "Quanto è costoso il codice che hai scritto, in termini di complessità?", "Rileggi il diff e cerca errori.",
)
TURNS30 = 29


def prompt_for(scenario: str | None, prompt: str) -> str:
    return prompt + DELEGATION_NOTE if scenario == "delegation" else prompt


def follow_ups(scenario: str | None) -> list[str]:
    """The follow-up turns of the scenario (turns30: the list repeated up to 29 turns)."""
    if scenario != "turns30":
        return []
    count = int(os.environ.get("CARLEGID_BENCH_FOLLOW_UPS") or TURNS30)
    return [FOLLOW_UPS[index % len(FOLLOW_UPS)] for index in range(max(0, min(count, TURNS30)))]


def answers(client: httpx.Client, base: str, conversation_id: str, limit: int = 400) -> list[dict]:
    """Each follow-up and the last answer text it got (what the person would have read), for the row."""
    try:
        messages = client.get(f"{base}/api/conversations/{conversation_id}").json().get("messages") or []
    except (httpx.HTTPError, ValueError):
        return []
    return answers_of(messages, limit)


def answers_of(messages: list[dict], limit: int = 400) -> list[dict]:
    """answers() from the chat's messages (any transport)."""
    found: list[dict] = []
    for message in messages:
        if message.get("role") == "user":
            found.append({"question": str(message.get("content") or "")[:120], "answer": ""})
        elif message.get("role") == "assistant" and found and str(message.get("content") or "").strip():
            found[-1]["answer"] = str(message["content"]).strip()[:limit]
    return found[1:]                                   # the first is the task itself


def delegations(tools: dict | None) -> int:
    return sum(int((tools or {}).get(name) or 0) for name in DELEGATE_TOOLS)


def merge_turn(total: dict, turn: dict) -> None:
    """Adds one follow-up turn's stream stats to the task's: counts summed, tools merged, flags or-ed."""
    for key in ("steps", "tool_calls", "tool_errors", "permissions"):
        total[key] = int(total.get(key) or 0) + int(turn.get(key) or 0)
    for name, count in (turn.get("tools") or {}).items():
        total.setdefault("tools", {})[name] = total["tools"].get(name, 0) + count
    total.setdefault("errors", []).extend(turn.get("errors") or [])
    for key in ("timed_out", "read_timeout"):
        total[key] = bool(total.get(key)) or bool(turn.get(key))


class ConcurrentClient:
    """A second client's plain chat turn in its own conversation, started `after_s` into the task's turn."""

    def __init__(self, base: str, stream_turn, after_s: float = CONCURRENT_AFTER_S):
        self.base, self.stream_turn, self.after_s = base, stream_turn, after_s
        self.result: dict = {"answered": None, "wall_s": None, "errors": []}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="bench-concurrent", daemon=True)

    def start(self) -> "ConcurrentClient":
        self._thread.start()
        return self

    def _run(self) -> None:
        if self._stop.wait(self.after_s):
            self.result["answered"] = None                    # the task ended first: nothing measured
            return
        with httpx.Client(timeout=httpx.Timeout(CONCURRENT_BUDGET_S, connect=10), verify=False) as client:
            conversation_id = None
            try:
                conversation_id = client.post(f"{self.base}/api/conversations", json={"temporary": True}).json()["id"]
                started = time.monotonic()
                stats = self.stream_turn(client, self.base, {"conversation_id": conversation_id,
                                                             "message": CONCURRENT_QUESTION, "autonomous": True},
                                         budget_s=CONCURRENT_BUDGET_S)
                self.result.update(wall_s=round(time.monotonic() - started, 1), errors=stats.get("errors") or [],
                                   answered=not (stats.get("timed_out") or stats.get("read_timeout") or stats.get("errors")),
                                   output_tokens=(stats.get("turn_stats") or {}).get("output_tokens"))
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                self.result.update(answered=False, errors=[f"{type(exc).__name__}: {exc}"])
            finally:
                if conversation_id:
                    hygiene.delete_conversation(client, self.base, conversation_id)

    def finish(self) -> dict:
        """Waits for the second client's answer (the task already ended) and returns its numbers."""
        self._stop.set()
        self._thread.join(CONCURRENT_BUDGET_S + 30)
        return dict(self.result)
