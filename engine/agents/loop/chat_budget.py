"""
What a chat turn may spend, delegated work included, kept by the harness (live 2026-10-31: asked the trains from a city to
its airport, `travel` was delegated 4 times in a row, each INCOMPLETE after 21 steps; the turn ran 2h15 and ended with no
answer). The turn is the DelegationTurn every sub-agent of the turn shares; chat_turn is set by the chat runner (never
for a coding or plan turn), so a long coding task, and a coder started from a chat, are not limited here.

  time     agent.chat_turn_seconds (0 = off) from the start of the turn: at the next step boundary of the main run or of
           a delegated run the loop stops and closes with TurnNoticesMixin._closing_answer (no tools). A step in
           progress is not interrupted. Deep and heavy effort ask for long work and are not limited; the time
           notice comes before that closing answer only when it is incomplete (incomplete())
  repeat   a delegation that came back incomplete or not accepted is refused when asked again of the same agent
           (delegation/helpers.py repeat_refusal), and the main run then closes the same way
  retry    the automatic retry of a run of a chat turn fits in what is left of the run's own budget (retry_steps)

Not the turn's work, so not on its clock: the user's time on a permission dialog (paused), the time the turn waited
for a model to load or start, or for the GPU (live 2026-12-17: a cold llama-server took 85 s inside the first call and
the turn closed after 2 of 15 steps), and a slow model's time beyond the reference speeds (owner 2026-12-17: a model
partly in RAM closed the turn after 5 of 15 steps, before its tool call): the turn's ModelWaits
(engine/llm/residency/model_waits.py, excluded() = waited() + slow()).

  cap      agent.chat_turn_max_seconds (default 1200, 0 = none, never below the budget): the turn's wall-clock time
           from its start, model waits and slow-model time included, closes it the same way; the permission dialogs
           still move its start (paused), so the user's time is never on this clock either

Another clock, for every turn, coding too: the caller's own time budget (request.time_budget_s: the benchmark, an
automation; strategy/turn_deadline.py). When only the closing step fits in what is left, the loop stops at the step
boundary, or in the middle of a model step at the very last moment (DeadlineCut), and says the honest state of the work
(deadline_close.py).
"""

from __future__ import annotations

import re
import time
from typing import Any

from engine.core.i18n import mark

LONG_EFFORTS = ("deep", "heavy")


class DeadlineCut(Exception):
    """A model step reached the end of the caller's time budget: the run closes now (AgentLoop.run)."""


def _delegation(loop: Any) -> Any:
    """The DelegationTurn of the run, a chat turn or not (None without one)."""
    return getattr(getattr(loop, "_ctx", None), "delegation", None)


def turn_of(loop: Any) -> Any:
    """The DelegationTurn of a chat turn this run belongs to, as main run or delegated (None = not one)."""
    turn = _delegation(loop)
    return turn if getattr(turn, "chat_turn", False) is True else None


def chat_run(loop: Any) -> bool:
    """A conversation with the user, or a run delegated from one; never a coding run."""
    config = getattr(loop, "_config", None)
    if getattr(config, "coding", True):
        return False
    return bool(getattr(config, "stream_to_user", False)) or turn_of(loop) is not None


def _agent(loop: Any) -> Any:
    return getattr(getattr(getattr(loop, "_services", None), "settings", None), "agent", None)


def _turn_seconds(loop: Any, turn: Any) -> float:
    """agent.chat_turn_seconds for this turn (0 = no time budget: off, or deep / heavy effort)."""
    agent = _agent(loop)
    seconds = getattr(agent, "chat_turn_seconds", 0)
    if not isinstance(seconds, (int, float)) or seconds <= 0 or getattr(turn, "effort", "") in LONG_EFFORTS:
        return 0.0
    if getattr(getattr(loop, "_config", None), "program", False) is True:
        # a program task (owner 2026-11-25): write, run, look, fix takes longer than a talk; its own, longer budget
        program = getattr(agent, "program_turn_seconds", 0)
        if isinstance(program, (int, float)) and program > seconds:
            return float(program)
    return float(seconds)


def _meter(turn: Any, name: str) -> float:
    waits = getattr(turn, "model_waits", None)
    try:
        return max(0.0, float(getattr(waits, name)())) if waits is not None else 0.0
    except (AttributeError, TypeError, ValueError):
        return 0.0


def model_waited(turn: Any) -> float:
    """Seconds the turn's budget leaves out: its waits for a model to load or start, or for the GPU, and a slow
    model's time beyond the reference speeds (0.0 without its meter)."""
    return _meter(turn, "excluded")


def slow_model(turn: Any) -> float:
    """The slow-model part of model_waited()."""
    return _meter(turn, "slow")


def _cap_seconds(loop: Any, seconds: float) -> float:
    """agent.chat_turn_max_seconds for a turn with the budget `seconds` (0.0 = no cap), never below the budget."""
    cap = getattr(_agent(loop), "chat_turn_max_seconds", 0)
    if not seconds or not isinstance(cap, (int, float)) or isinstance(cap, bool) or cap <= 0:
        return 0.0
    return max(float(cap), seconds)


def _elapsed(turn: Any) -> float:
    """The turn's own time so far: its model waits and slow-model time left out."""
    return time.monotonic() - turn.started - model_waited(turn)


def _capped(loop: Any, turn: Any, seconds: float) -> bool:
    """The turn's wall-clock time (only the permission dialogs left out) reached its absolute cap."""
    cap = _cap_seconds(loop, seconds)
    return bool(cap) and time.monotonic() - turn.started >= cap


def _time_over(loop: Any, turn: Any) -> bool:
    seconds = _turn_seconds(loop, turn)
    return bool(seconds) and (_elapsed(turn) >= seconds or _capped(loop, turn, seconds))


def time_left(loop: Any) -> tuple[float, float] | None:
    """(seconds left, seconds of the budget) of the chat turn this run belongs to (None = no turn or no budget)."""
    turn = turn_of(loop)
    if turn is None or getattr(getattr(loop, "_config", None), "coding", True):
        return None
    seconds = _turn_seconds(loop, turn)
    if not seconds:
        return None
    left = seconds - _elapsed(turn)
    cap = _cap_seconds(loop, seconds)
    if cap:
        left = min(left, cap - (time.monotonic() - turn.started))
    return max(0.0, left), seconds


def paused(loop: Any, seconds: float) -> None:
    """The user took `seconds` to answer a dialog of the turn (a permission): his time, not the turn's work, so the
    turn's clock moves on by it (23/11: a smile approved after 9 minutes closed the turn by its time after 1 step)."""
    turn = turn_of(loop)
    if turn is not None and seconds > 0:
        turn.started += float(seconds)
    deadline = getattr(loop, "attempt_deadline", None)       # best_of_n_budget split: the same for its time share
    if isinstance(deadline, float) and seconds > 0:
        loop.attempt_deadline = deadline + float(seconds)


def deadline_over(loop: Any) -> bool:
    """Only the closing step fits in the caller's time budget (False without one): marked and traced."""
    from engine.agents.strategy import turn_deadline

    if not turn_deadline.over(loop):
        return False
    loop._trace.event("turn_deadline", f"{turn_deadline.left(loop):.0f} s left of the turn: closing", problem=False)
    loop._closed_by_deadline = loop._closed_by_time = True
    return True


def must_close(loop: Any, step: int = 1) -> bool:
    """The run stops here and closes without tools (asked at the step boundaries; before the first step only the
    caller's deadline counts)."""
    if deadline_over(loop):
        return True
    if not step:
        return False
    deadline = getattr(loop, "attempt_deadline", None)       # best_of_n_budget split: attempt 1's time share
    if isinstance(deadline, float) and time.monotonic() - model_waited(_delegation(loop)) >= deadline:
        loop._trace.event("attempt_time_over", "time share of the turn's best-of-N attempt over", problem=False)
        loop._closed_by_attempt_time = True
        return True
    turn = turn_of(loop)
    if turn is None or getattr(loop._config, "coding", True):
        return False
    refused = turn.must_answer and loop._config.stream_to_user      # the other agents of a parallel call may finish
    if not refused and not _time_over(loop, turn):
        return False
    capped = not refused and _capped(loop, turn, _turn_seconds(loop, turn))
    loop._trace.event("chat_turn_closed", "a delegation refused" if refused else
                      "absolute time cap of the chat turn reached" if capped else "time budget of the chat turn over",
                      problem=False)
    loop._closed_by_time = not refused
    loop._closed_by_cap = capped
    return True


def stop_text(loop: Any) -> str:
    """The trace line of a run that left its step loop: its step limit, or the turn's time (live 2026-11-17: "stopped at
    the limit of 15 steps" for a chat turn closed by its 300 s after ONE step)."""
    steps = getattr(getattr(loop, "_config", None), "max_steps", 0)
    if getattr(loop, "_closed_by_deadline", False) is True:
        return f"stopped by the caller's time budget of the turn after {getattr(loop, 'steps', 0)} of {steps} steps"
    if getattr(loop, "_closed_by_attempt_time", False) is True:
        return f"stopped by the time share of its best-of-N attempt after {getattr(loop, 'steps', 0)} of {steps} steps"
    if getattr(loop, "_closed_by_time", False) is True:
        turn = turn_of(loop)
        slow = slow_model(turn)
        waited = model_waited(turn) - slow
        parts = ([f"{waited:.0f} s of waiting for the model"] if waited >= 1 else []) + \
            ([f"{slow:.0f} s of slow-model time"] if slow >= 1 else [])
        left_out = f" ({' and '.join(parts)} not counted)" if parts else ""
        cap = _cap_seconds(loop, _turn_seconds(loop, turn)) if getattr(loop, "_closed_by_cap", False) is True else 0
        limit = f"the absolute {cap:.0f} s cap of the chat turn" if cap else "the time budget of the chat turn"
        return f"stopped by {limit} after {getattr(loop, 'steps', 0)} of {steps} steps{left_out}"
    return f"stopped at the limit of {steps} steps"


# Live 2026-11-06 06:40 (qwen3-vl:8b, its thinking variant): the weather was read, the turn's time ran out in its
# reasoning, the closing answer came back empty, and the chat got "Ho raggiunto il limite di 8 passaggi senza completare
# il compito" after ONE step - false, and a machine's words. Plain words now, with what a tool already wrote for the
# person in their language (READY: the weather's summary by part of the day), shown as it is.
TIME_NOTICE = mark("Sorry, I took too long over this and stopped before I could answer you properly.")
READY_NOTICE = mark("Here is what I had already found:")
AGAIN_NOTICE = mark("Ask me again and I will try to be quicker.")
READY = re.compile(r"^Summary[^\n]*\(computed by CarlEgid in the person's language[^\n]*\n((?:.+\n?)+?)(?:\n|$)",
                   re.MULTILINE)


def ready_part(loop: Any) -> str:
    """What a tool of the turn already wrote for the person, in their language ("" when none did)."""
    for output in reversed([str(item) for item in getattr(loop, "tool_outputs", []) or []]):
        found = READY.search(output)
        if found:
            return found.group(1).strip()
    return ""


def closing_notice(loop: Any, language: str) -> str:
    """The turn closed by its time (never its steps): plain words, and what is ready ("" = not closed by time)."""
    if not getattr(loop, "_closed_by_time", False):
        return ""
    from engine.core.i18n import localized, msg

    ready = ready_part(loop)
    words = [localized(msg(TIME_NOTICE), language)]
    words += [f"{localized(msg(READY_NOTICE), language)}\n\n{ready}"] if ready \
        else [localized(msg(AGAIN_NOTICE), language)]
    return "\n\n".join(words)


# The owner, 2026-11-16: "risposta interrotta per timeout" only when the answer really is incomplete, never on a
# complete answer that met the timer. A closing answer is INCOMPLETE when it is empty, cut in mid-sentence (its last
# line ends with no closing mark: a word, a comma, a colon announcing what never came), leaves a code block open,
# promises work still to come ("sto ancora cercando", "ti farò sapere", "let me check"), or announces N items and
# lists fewer. Language-light: the marks are universal; the promises are Italian and English.
ENDS = re.compile(r"[.!?…)\]»”\"'*_`>|]\s*$|[\U0001F300-\U0001FAFF☀-➿]\s*$")
PROMISE = re.compile(r"(?<!\w)(?:sto\s+ancora\s+(?:cercando|controllando|lavorando|verificando)|ti\s+far[òo]\s+sapere|"
                     r"continuo\s+(?:a\s+cercare|dopo|tra\s+poco)|un\s+(?:attimo|momento)\s+e\s+(?:ti|te)|"
                     r"ora\s+(?:cerco|controllo|verifico|guardo)|adesso\s+(?:cerco|controllo|verifico|guardo)|"
                     r"(?:i\s+am|i'm)\s+still\s+(?:looking|searching|checking|working)|let\s+me\s+(?:check|look|search)|"
                     r"i(?:'ll|\s+will)\s+(?:get\s+back|let\s+you\s+know|check|look))(?!\w)", re.IGNORECASE)
COUNTED = re.compile(r"(?<!\w)(?:ecco\s+(?:le\s+|i\s+|gli\s+)?|here\s+are\s+(?:the\s+)?)(\d|due|tre|quattro|cinque|sei|"
                     r"sette|otto|nove|dieci|two|three|four|five|six|seven|eight|nine|ten)\s", re.IGNORECASE)
NUMBERS = {"due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8, "nove": 9, "dieci": 10,
           "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S", re.MULTILINE)


def incomplete(text: str) -> bool:
    """The closing answer is not a finished answer (see ENDS and the comment above): the time notice is due."""
    text = str(text or "").strip()
    if not text or text.count("```") % 2:
        return True
    last = text.splitlines()[-1]
    listed = ITEM.match(last) is not None and not last.rstrip().endswith((",", ":", ";"))   # a list's last item
    if not listed and not ENDS.search(last):
        return True
    if PROMISE.search(text):
        return True
    counted = COUNTED.search(text)
    if counted:
        word = counted.group(1).lower()
        wanted = int(word) if word.isdigit() else NUMBERS[word]
        items = len(ITEM.findall(text[counted.end():]))
        if items and items < wanted:
            return True
    return False


def retry_steps(loop: Any) -> int | None:
    """The steps an automatic retry of this run may take (None = not a chat turn's run, no limit from here)."""
    turn = turn_of(loop)
    if turn is None or getattr(loop._config, "coding", True):
        return None
    return 0 if _time_over(loop, turn) else max(0, int(loop._config.max_steps) - int(loop.steps))


def step_options(loop, options: dict) -> dict:
    """A step's output cap under a real deadline (step_output_cap.py); imported here, at the first step, so the
    start-up module count does not grow."""
    from engine.agents.loop import step_output_cap

    return step_output_cap.apply(loop, options)


__all__ = ["DeadlineCut", "chat_run", "closing_notice", "deadline_over", "incomplete", "model_waited", "must_close", "paused", "ready_part",
           "retry_steps", "slow_model", "step_options", "stop_text", "time_left", "turn_of"]
