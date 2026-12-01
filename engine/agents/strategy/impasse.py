"""
The impasse rule of a work turn (R20.13, I212; agent.impasse_rule, off by default).

Owner's decision (2026-12-01): a work turn records its failed attempts, and the same attempt failing the same way three
times is an impasse; then the turn changes approach or asks the user. Recorded attempts:
  failed command    run_shell / run_python / shell_session / python_session / try_candidates that failed
  red test run      run_tests that failed or reported failing tests (the failing set is part of the outcome)
  rejected edit     an edit refused by its tool (old text not found, syntax guard, invalid arguments) or refused by
                    the user / a policy / plan mode (the loop's `denied`)
  undone edit       an edit that puts back what an earlier edit of the same file replaced (the pair A -> B, B -> A is
                    one attempt, whichever way it goes), or a successful undo_changes of edits made in this turn (the
                    same edits made and undone again are the same attempt; an undo with no edit of the turn since the
                    previous one, e.g. rolling back several earlier turns, is not an attempt)
"Identical" = the same tool with the same arguments (an edit undone: the same file and the same two texts) AND the same
outcome (the normalised error signature: quoted values, paths and numbers do not count; lessons.error_signature, or the
failing tests) AND, for commands, test runs and rejected edits, no successful file change in between: a red run after a
new fix is a new attempt (persistent errors across edits are the strategy reset's job, attempts.py), never a repeat. A
command or test that then succeeds with the same arguments clears its count: it is not stuck.

What the turn does (engine/agents/loop/impasse_hooks.py): at the third identical failure one note names the attempt and
asks for a different approach or a question to the user (ask_user); the same attempt failing again after the model
has read that note (not in the same step: parallel calls of one step never saw it) ends the turn with a question to the user instead of looping. Nothing is added to any request until an impasse: the
prompts of a normal turn are byte-identical with the rule on or off.

SCIENCE: an impasse is the state in which the problem solver's current representation yields no further move, and
progress needs a change of that representation (Ohlsson 1992, representational change theory; Knoblich, Ohlsson,
Haider & Rhenius 1999, constraint relaxation). The same failed move made again is its behavioural sign; the rule
complements the strategy reset of engine/agents/strategy/attempts.py, which needs edits between two runs and never
sees rejected edits, refused calls or a command re-run unchanged.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from engine.agents.modes.edits import FILE_CHANGING_TOOLS, is_file_change
from engine.agents.strategy.attempts import COMMAND_TOOLS, _command_target, _digest, _edit_pieces, _failures, _signature
from engine.coding.turn.lessons import error_signature

REPEATS = 3                       # identical failures that make an impasse (owner, 2026-12-01)
UNDO_TOOL = "undo_changes"
MAX_KEYS = 200                    # distinct attempts remembered per turn (a turn of thousands of calls stays small)

FAILED_COMMAND, RED_TESTS, REJECTED_EDIT, UNDONE_EDIT = "failed command", "red test run", "rejected edit", "undone edit"

IMPASSE_NOTE = (
    "[Impasse: the same attempt failed the same way {count} times in this turn: {kind} {label} -> {outcome}. Doing it "
    "again will give the same result: do NOT repeat it, nor a cosmetic variant of it. Either change approach (another "
    "hypothesis about the cause, another file, tool or command; say in one line which and why) or, if only the user "
    "can unblock it (a decision, a permission, information you do not have), ask them with ask_user.]"
)
IMPASSE_STOP = (
    "I stopped: I reached an impasse. The same attempt failed the same way {count} times, also after I was told to "
    "change approach, so trying again would only loop.\n\nRepeated attempt: {kind} {label} -> {outcome}\n\n"
    "Tell me how you would like to proceed, or give me a hint about the cause."
)

_NUMBERS = re.compile(r"\b0x[0-9a-f]+\b|\b\d+(\.\d+)?\b", re.IGNORECASE)
_PATHS = re.compile(r"(?:[A-Za-z]:)?(?:[\\/][\w.\-]+){2,}")
_SPACES = re.compile(r"\s+")


@dataclass
class _Record:
    attempt: str                     # tool + arguments digest (_key)
    kind: str
    label: str
    outcome: str
    count: int = 0
    noted: bool = False              # its note was queued
    delivered: bool = False          # ... and handed to the model (take_note): only then can a repeat end the turn


@dataclass
class ImpasseLog:
    """The failed attempts of one turn, by identity (see the module docstring); pure bookkeeping, no I/O."""

    repeats: int = REPEATS
    records: dict[str, _Record] = field(default_factory=dict)
    pending_note: str = ""           # a note to add before the next request ("" = none)
    stop_text: str = ""              # the turn must end with this question ("" = go on)
    impasses: int = 0                # impasses of the turn (trace, statistics)
    _edit_history: list[tuple[str, str, str]] = field(default_factory=list)   # (path, old hash, new hash)
    _generation: int = 0             # successful file changes of the turn (edits, undos): part of a failure's identity
    _since_undo: list[tuple[str, str]] = field(default_factory=list)   # (edit key, path) since the last undo
    _pending: _Record | None = None  # the record whose note is pending

    def observe(self, call: dict, result, denied: bool = False) -> None:
        """One finished tool call of the turn."""
        name = str(call.get("name") or "")
        if name not in COMMAND_TOOLS and name not in FILE_CHANGING_TOOLS and name != UNDO_TOOL:
            return                                        # reads, searches, memory: never an attempt of this rule
        arguments = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
        ok = bool(getattr(result, "ok", False))
        output = str(getattr(result, "output", "") or "")
        if name in FILE_CHANGING_TOOLS:
            if denied or not ok:
                self._fail(REJECTED_EDIT, name, arguments, _edit_label(name, arguments),
                           "refused" if denied else _outcome(name, output))
            elif is_file_change(name, result):
                self._observe_edit(name, arguments, result)
            return
        if name == UNDO_TOOL:
            if ok and not denied and str(arguments.get("action") or "") in ("undo", "undo_commands"):
                self._generation += 1
                if self._since_undo:                      # this turn's edits undone (else: earlier turns rolled back)
                    paths = ", ".join(sorted({path for _, path in self._since_undo}))
                    edits = [key for key, _ in self._since_undo]
                    self._since_undo = []
                    self._fail(UNDONE_EDIT, name, {"edits": edits}, f"{name} of the edits to {_short(paths)}",
                               "undone")
            return
        failures = _failures(output) if name == "run_tests" else None
        if not denied and ok and not failures:
            if self.records:                                  # it works now: that attempt is not stuck
                attempt = _key(name, arguments)
                for key in [key for key, record in self.records.items() if record.attempt == attempt]:
                    del self.records[key]
            return
        kind = RED_TESTS if name == "run_tests" else FAILED_COMMAND
        label = _command_target(name, arguments) or _first_line(arguments.get("code") or arguments.get("input"))
        self._fail(kind, name, arguments, _short(label) or name, "refused" if denied else _outcome(name, output))

    def _observe_edit(self, name: str, arguments: dict, result) -> None:
        path = str(arguments.get("path") or "") or str((getattr(result, "edit_texts", None) or ("?",))[0])
        self._generation += 1
        self._since_undo = (self._since_undo + [(_key(name, arguments), path)])[-MAX_KEYS:]
        for old, new in _edit_pieces(name, arguments, result):
            old_hash, new_hash = _digest(old), _digest(new)
            if old_hash == new_hash:
                continue
            if any(p == path and o == new_hash and n == old_hash for p, o, n in self._edit_history):
                pair = "|".join(sorted((old_hash, new_hash)))
                self._fail(UNDONE_EDIT, "edit", {"path": path, "pair": pair}, _short(path), "put back an earlier text")
            self._edit_history = (self._edit_history + [(path, old_hash, new_hash)])[-MAX_KEYS:]

    def _fail(self, kind: str, tool: str, arguments: dict, label: str, outcome: str) -> None:
        attempt = _key(tool, arguments)
        key = f"{kind}|{attempt}|{outcome}" + ("" if kind == UNDONE_EDIT else f"|{self._generation}")
        record = self.records.get(key)
        if record is None:
            if len(self.records) >= MAX_KEYS:
                self.records.pop(next(iter(self.records)))
            record = self.records[key] = _Record(attempt, kind, label if kind == UNDONE_EDIT else f"{tool} {label}",
                                                 outcome)
        record.count += 1
        if record.count < self.repeats:
            return
        if not record.noted:
            if self.pending_note:                         # another impasse's note waits: this one gets its own note
                return                                    # at its next failure (never a stop without a note)
            record.noted = True
            self.impasses += 1
            self._pending = record
            self.pending_note = IMPASSE_NOTE.format(count=record.count, kind=record.kind, label=record.label,
                                                    outcome=record.outcome)
        elif record.delivered and not self.stop_text:
            self.stop_text = IMPASSE_STOP.format(count=record.count, kind=record.kind, label=record.label,
                                                 outcome=record.outcome)

    def take_note(self) -> str:
        """The pending impasse note, once ("" = none)."""
        note, self.pending_note = self.pending_note, ""
        if note and self._pending is not None:
            self._pending.delivered = True
        self._pending = None
        return note


def _key(tool: str, arguments: dict) -> str:
    try:
        text = json.dumps(arguments, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = repr(arguments)
    return f"{tool}:{hashlib.sha1(text.encode('utf-8', 'replace')).hexdigest()[:16]}"


def _outcome(tool: str, output: str) -> str:
    """The normalised outcome of a failure: its error signature, the failing tests, or its last line without numbers."""
    signature = _signature(tool, output) if tool in COMMAND_TOOLS else error_signature(output)
    if signature:
        return signature[:160]
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    if not lines:
        return "error"
    line = lines[0] if lines[0].upper().startswith("ERROR") else lines[-1]
    line = _NUMBERS.sub("N", _PATHS.sub("PATH", line))
    return _SPACES.sub(" ", line)[:160]


def _edit_label(tool: str, arguments: dict) -> str:
    return _short(str(arguments.get("path") or arguments.get("symbol") or "")) or tool


def _first_line(text) -> str:
    return next((line.strip() for line in str(text or "").splitlines() if line.strip()), "")


def _short(text: str, limit: int = 80) -> str:
    text = _SPACES.sub(" ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"
