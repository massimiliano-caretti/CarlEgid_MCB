"""
The stuck watch of a lean-mode coding turn (agent.coding_lean_mode, engine/agents/loop/lean_mode.py), in place of the
impasse rule's ImpasseLog (engine/agents/strategy/impasse.py) for that turn: the same interface (observe, take_note,
stop_text, impasses: engine/agents/loop/impasse_hooks.py) with two more watches.

  identical failures     the impasse rule as it is: the same attempt failing the same way three times gets a note,
                         the same failure after the note ends the turn
  same result            a command (run_shell, shell_session, run_python...) that succeeds with the SAME output as
                         SAME_RESULT_REPEATS - 1 earlier runs, with no file changed in between: a note; once more
                         after the note, the turn ends with a plain "I stopped" text
  monologue              replies without a tool call in a row (counted by lean_mode.prepare_calls): one nudge

Its notes never name ask_user (not offered in the lean mode): the model is told to say it with finish.
"""

from __future__ import annotations

import hashlib

from engine.agents.strategy.impasse import COMMAND_TOOLS, ImpasseLog, _key

SAME_RESULT_REPEATS = 3            # the same command with the same result, nothing changed in between: a note
ASK_USER_TEXT = "ask them with ask_user"
SAME_RESULT_NOTE = ("[Stuck: you ran {label} {count} times and got the same result each time, with nothing changed in "
                    "between. Running it again will not help: change something first, or call finish saying what is "
                    "still open and why.]")
SAME_RESULT_STOP = ("I stopped: the same command kept giving the same result, also after I noted it, so going on "
                    "would only loop.\n\nRepeated: {label}\n\nNothing was claimed as done: tell me how to proceed.")


# --------------------------------------------------------------------------- #

class LeanWatch(ImpasseLog):
    """The impasse rule (identical failures: a note, then a stop) plus a command giving the same result again with
    nothing changed, and the monologue count (prepare_calls). Same interface as ImpasseLog (impasse_hooks)."""

    def __init__(self) -> None:
        super().__init__()
        self.talking = 0                  # replies in a row without a tool call
        self.monologue_noted = False
        self._results: dict[str, int] = {}
        self._noted_results: set[str] = set()
        self._delivered_results: set[str] = set()

    def observe(self, call: dict, result, denied: bool = False) -> None:
        super().observe(call, result, denied)
        name = str(call.get("name") or "")
        if name not in COMMAND_TOOLS or denied or not getattr(result, "ok", False):
            return                                         # failures: the impasse rule above
        arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        output = str(getattr(result, "output", "") or "")
        digest = hashlib.sha1(output.encode("utf-8", "replace")).hexdigest()[:16]
        key = f"{_key(name, arguments)}|{digest}|{self._generation}"
        self._results[key] = count = self._results.get(key, 0) + 1
        label = f"{name} {str(arguments.get('command') or '')[:80]}".strip()
        if count >= SAME_RESULT_REPEATS and key not in self._noted_results and not self.pending_note:
            self._noted_results.add(key)
            self.impasses += 1
            self.pending_note = SAME_RESULT_NOTE.format(label=label, count=count)
            self._pending_result = key
        elif key in self._delivered_results and not self.stop_text:
            self.stop_text = SAME_RESULT_STOP.format(label=label)

    def take_note(self) -> str:
        key = self.__dict__.pop("_pending_result", None)
        note = super().take_note()
        if key is not None and note:
            self._delivered_results.add(key)
        return note.replace(ASK_USER_TEXT, "call finish saying what only they can decide")
