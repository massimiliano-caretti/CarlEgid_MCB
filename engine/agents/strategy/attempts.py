"""
Attempts log of a coding turn and the "step back" strategy reset.

Every edit (file and function touched) and every command run (tests, scripts, shell) of the turn is logged, with
the error signature of the failing ones (engine/coding/turn/lessons.py error_signature, or the set of failing tests).
A strategy reset is triggered when:
  - the same error signature persists after FIX_ATTEMPTS_LIMIT fix attempts (a fix attempt = at least one edit
    between two runs of the same command), with no fewer failures than before;
  - the same file region is edited back and forth (an edit that undoes an earlier one);
  - the results of a command alternate: a failing set already seen comes back after a different one, ALTERNATION_LIMIT
    times (live 2026-11-20, FACE_TAG: tests 3 failing -> 8 -> 3 -> 8 for 35 minutes while the model rewrote one
    dataclass in variants; each return to 3 counted as progress, so nothing fired);
  - the stuck detection of the agent loop fires (steps without progress).
Normal progress never triggers it: fewer failing tests than ever before for that command, a different error, or a
command that now passes reset the count (fewer than the previous run only is no progress: it may be a return). The reset injects a "step back" note (requirements restated, attempts and why they failed, two alternative
hypotheses, a different approach or a question to the user). After MAX_RESETS resets with no progress in between,
the next trigger stops the turn with a report of what was tried instead of looping.

Every command run is also exposed as a measurement (last_command: key, failures, passing tests) for the best-state
tracker (engine/coding/workspace/checkpoints.py BestStateTracker): at a reset the loop restores the files of the best state
observed for the command in focus (reset_key) and says so in a note after the step-back note (agents/loop/progress.py).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from engine.agents.modes.edits import FILE_CHANGING_TOOLS, changed_paths, is_file_change
from engine.coding.turn.lessons import error_signature

EDITING_TOOLS = FILE_CHANGING_TOOLS                      # one shared definition (engine/agents/modes/edits.py)
COMMAND_TOOLS = {"run_tests", "run_python", "run_shell", "shell_session", "python_session", "try_candidates"}
FIX_ATTEMPTS_LIMIT = 2
ALTERNATION_LIMIT = 2              # a failing set seen before comes back after another one this many times
HISTORY = 8
MAX_RESETS = 2
MAX_LOGGED = 60
SHOWN_ATTEMPTS = 10

DEFINITION = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:def|class|function|func|fn)\s+([A-Za-z_]\w*)", re.MULTILINE)
TEST_SUMMARY = re.compile(r"(\d+) passed, (\d+) failed, (\d+) errors")

RESET_REASON_PERSISTENT = "the same error came back after {count} fix attempts: {signature}"
RESET_REASON_OSCILLATION = "you edited {region} back and forth (an edit undid an earlier one)"
RESET_REASON_STUCK = "several steps in a row made no progress"
RESET_REASON_ALTERNATION = ("the results of {command} keep alternating between the same states ({states}): the edits "
                            "flip between versions. The tests and the code (or two tests) ask for incompatible things: "
                            "re-read the specification, decide which side is wrong and change that side, tests "
                            "included, instead of another variant of the code")

STEP_BACK_NOTE = (
    "[Step back: {reason}. The current approach is not working: do NOT try a variation of it.]\n"
    "{requirements}"
    "What you tried in this turn and how it ended:\n{attempts}\n"
    "Before acting again write: 1) TWO alternative hypotheses about the real cause, different from the one you were "
    "following, and which evidence would tell them apart; 2) the hypothesis you choose and why; 3) the DIFFERENT "
    "approach you will take. Re-read the relevant code before editing. If you are blocked by something only the "
    "user can decide, ask them with ask_user instead of trying again."
)
STOP_REPORT = (
    "I stopped: the same problem persisted after {resets} changes of strategy, so further attempts would only loop.\n\n"
    "Problem: {reason}.\n\nWhat I tried:\n{attempts}\n\n"
    "Tell me how you would like to proceed, or give me a hint about the cause."
)


@dataclass
class Attempt:
    kind: str                       # edit | command
    tool: str
    target: str                     # file:function for edits, the command for runs
    ok: bool
    signature: str | None = None    # error signature of a failing run
    failures: int | None = None     # failing tests of a run_tests (None when unknown)

    def line(self) -> str:
        if self.kind == "edit":
            return f"- {self.tool} {self.target}"
        if self.ok:
            return f"- {self.tool} {self.target} -> OK"
        failing = f" ({self.failures} failing)" if self.failures is not None else ""
        return f"- {self.tool} {self.target} -> FAILED{failing}: {self.signature or 'error'}"


@dataclass
class _CommandState:
    signature: str | None = None
    failures: int | None = None
    edits_at_run: int = 0
    failing: bool = False
    streak: int = 0                 # fix attempts after which the same error came back
    best: int | None = None         # fewest failures seen for this command in the turn
    history: list = field(default_factory=list)   # signatures of its latest failing runs
    returns: int = 0                # a signature seen before came back after a different one


@dataclass
class AttemptsLog:
    attempts: list[Attempt] = field(default_factory=list)
    resets: int = 0
    resets_without_progress: int = 0
    stopped: bool = False
    last_reason: str = ""
    _commands: dict[str, _CommandState] = field(default_factory=dict)
    _edits: int = 0
    _edit_history: list[tuple[str, str, str]] = field(default_factory=list)   # (path, old hash, new hash)
    _trigger: str = ""
    _trigger_key: str = ""
    last_failing_key: str = ""
    last_command: tuple | None = None   # (key, failures, passed, label) of the latest run: best-state measurement
    reset_key: str = ""                 # command in focus of the latest reset (whose best state is restored)
    _total: int = 0                     # attempts ever logged in the turn (the list keeps the last MAX_LOGGED)
    _noted_total: int = 0               # _total when the previous step-back note was written (0 = none yet)

    # ------------------------------------------------------------------ observation
    def observe(self, call: dict, result) -> None:
        name = call.get("name", "")
        arguments = call.get("arguments") or {}
        if is_file_change(name, result):                  # edit tools, replace_symbol, refactor (edit_texts / changed_files)
            self._observe_edit(name, arguments, result)
        elif name in EDITING_TOOLS:
            return                                        # failed edit or refactor preview: nothing changed
        elif name in COMMAND_TOOLS:
            self._observe_command(name, arguments, bool(result.ok), result.output or "")

    def _log(self, attempt: Attempt) -> None:
        self.attempts = (self.attempts + [attempt])[-MAX_LOGGED:]
        self._total += 1

    def _observe_edit(self, tool: str, arguments: dict, result=None) -> None:
        paths = [str(p) for p in changed_paths(tool, arguments, result)] if result is not None else []
        path = str(arguments.get("path") or "") or ", ".join(paths[:3]) or "?"
        pieces = _edit_pieces(tool, arguments, result)
        functions = [str(arguments.get("symbol"))] if tool == "replace_symbol" and arguments.get("symbol") else []
        for old, new in pieces:
            if tool == "replace_symbol":
                break                                     # whole-file texts: the symbol is the function touched
            for name in DEFINITION.findall(f"{old}\n{new}"):
                if name not in functions:
                    functions.append(name)
        self._edits += 1
        self._log(Attempt("edit", tool, f"{path}{' (' + ', '.join(functions[:3]) + ')' if functions else ''}", True))
        for old, new in pieces:
            old_hash, new_hash = _digest(old), _digest(new)
            if old_hash == new_hash:
                continue
            # Back and forth: this edit puts back exactly what an earlier edit of the same file replaced
            if any(p == path and o == new_hash and n == old_hash for p, o, n in self._edit_history):
                region = f"{path} ({functions[0]})" if functions else path
                self._trigger = self._trigger or RESET_REASON_OSCILLATION.format(region=region)
            self._edit_history = (self._edit_history + [(path, old_hash, new_hash)])[-MAX_LOGGED:]

    def _observe_command(self, tool: str, arguments: dict, ok: bool, output: str) -> None:
        key = f"{tool}:{_command_target(tool, arguments)}"
        state = self._commands.setdefault(key, _CommandState())
        failures = _failures(output) if tool == "run_tests" else None
        signature = None if ok else (_signature(tool, output) or "error")
        fixed_since = self._edits > state.edits_at_run
        target = _command_target(tool, arguments)
        passed = _passed(output) if tool == "run_tests" else None
        self.last_command = (key, failures if failures is not None else (0 if ok else 1), passed,
                             f"{tool} {target}".strip()[:80])
        if not ok and not (failures == 0):
            self.last_failing_key = key
        if ok or failures == 0:
            if state.failing:
                self.progress()                                   # a failing command passes now
            state.streak, state.failing, state.history, state.returns = 0, False, [], 0
        elif state.failing and fixed_since:
            fewer = failures is not None and state.failures is not None and failures < state.failures
            if fewer and state.best is not None and failures >= state.best:
                fewer = False                                     # back to a count already reached: not progress
            if signature in state.history[:-1] and signature != (state.history[-1] if state.history else None):
                state.returns += 1
                if state.returns >= ALTERNATION_LIMIT:
                    state.returns = 0
                    states = " / ".join(dict.fromkeys(str(s)[:90] for s in state.history[-3:] + [signature]))
                    if not self._trigger:
                        self._trigger_key = key
                    self._trigger = self._trigger or RESET_REASON_ALTERNATION.format(command=key, states=states)
            if fewer:
                self.progress()                                   # 5 failing -> 2 failing is progress
                state.streak = 0
            elif signature == state.signature:
                state.streak += 1
            else:
                state.streak = 0                                  # a different error: something changed
            if state.streak >= FIX_ATTEMPTS_LIMIT:
                state.streak = 0
                if not self._trigger:
                    self._trigger_key = key
                self._trigger = self._trigger or RESET_REASON_PERSISTENT.format(count=FIX_ATTEMPTS_LIMIT,
                                                                                 signature=signature)
        if not ok:
            state.failing, state.signature, state.failures = True, signature, failures
            state.history = (state.history + [signature])[-HISTORY:]
            if failures is not None and (state.best is None or failures < state.best):
                state.best = failures
        state.edits_at_run = self._edits
        self._log(Attempt("command", tool, _command_target(tool, arguments)[:80] or tool, bool(ok) and not failures,
                          signature, failures))

    def progress(self) -> None:
        self.resets_without_progress = 0

    def flag_stuck(self) -> None:
        """The stuck detection of the agent loop fired."""
        self._trigger = self._trigger or RESET_REASON_STUCK

    # ------------------------------------------------------------------ decision
    @property
    def triggered(self) -> bool:
        return bool(self._trigger)

    @property
    def pending_reason(self) -> str:
        """Why the next strategy check will reset ("" = no reset pending)."""
        return self._trigger

    def drop_trigger(self) -> None:
        """A fix checked in an isolated copy was applied (the second opinion): the pending reset would restore the
        files of an older state over it, so it is dropped; the next failure triggers again as usual."""
        self._trigger = self._trigger_key = ""
        self.progress()

    def decide(self) -> str | None:
        """Consumes a pending trigger: "reset" (inject the step-back note), "stop" (end the turn) or None."""
        if not self._trigger:
            return None
        self.last_reason, self._trigger = self._trigger, ""
        self.reset_key, self._trigger_key = self._trigger_key or self.last_failing_key, ""
        if self.resets_without_progress >= MAX_RESETS:
            self.stopped = True
            return "stop"
        self.resets += 1
        self.resets_without_progress += 1
        for state in self._commands.values():
            state.streak = 0
        return "reset"

    def attempts_text(self, limit: int = SHOWN_ATTEMPTS) -> str:
        shown = self.attempts[-limit:]
        lines = [attempt.line() for attempt in shown]
        if len(self.attempts) > len(shown):
            lines.insert(0, f"- ... {len(self.attempts) - len(shown)} earlier attempts")
        return "\n".join(lines) or "- nothing recorded"

    def attempts_since_note(self, limit: int = SHOWN_ATTEMPTS) -> str:
        """
        attempts_text without the attempts the previous step-back note already listed (agent.prompt_diet): they are
        counted in its first line instead. The same as attempts_text before the turn's first note.
        """
        shown = self.attempts[-limit:]
        first = self._total - len(shown) + 1               # the turn-wide number of shown[0]
        listed = max(0, min(len(shown), self._noted_total - first + 1)) if self._noted_total else 0
        if not listed:
            return self.attempts_text(limit)
        earlier = len(self.attempts) - len(shown) + listed
        lines = [f"- ... {earlier} earlier attempts (the last {listed} of them listed in the previous step back)"]
        lines += [attempt.line() for attempt in shown[listed:]] or ["- nothing new since the previous step back"]
        return "\n".join(lines)

    def step_back_note(self, requirements: str = "", since_previous: bool = False) -> str:
        """The step-back note; since_previous (agent.prompt_diet): the attempts the previous note listed, counted."""
        section = f"Requirements of the request (restated):\n{requirements}\n" if requirements else ""
        attempts = self.attempts_since_note() if since_previous else self.attempts_text()
        self._noted_total = self._total
        return STEP_BACK_NOTE.format(reason=self.last_reason, requirements=section, attempts=attempts)

    def stop_report(self) -> str:
        return STOP_REPORT.format(resets=self.resets, reason=self.last_reason, attempts=self.attempts_text())

    # ------------------------------------------------------------------ durable task state (agents/task_store.py)
    def to_state(self) -> dict:
        return {"attempts": [vars(a).copy() for a in self.attempts], "resets": self.resets,
                "resets_without_progress": self.resets_without_progress, "stopped": self.stopped,
                "last_reason": self.last_reason}

    @classmethod
    def from_state(cls, state: dict) -> "AttemptsLog":
        log = cls()
        fields = set(Attempt.__dataclass_fields__)
        log.attempts = [Attempt(**{k: v for k, v in item.items() if k in fields})
                        for item in state.get("attempts") or [] if isinstance(item, dict)][-MAX_LOGGED:]
        log.resets = int(state.get("resets") or 0)
        log.resets_without_progress = int(state.get("resets_without_progress") or 0)
        log.last_reason = str(state.get("last_reason") or "")
        log._total = len(log.attempts)                # resumed: the next step back lists them all again
        return log                                    # "stopped" is not carried over: the resumed turn may go on

    def tried_lines(self, limit: int = 5) -> list[str]:
        """Failed attempts, for the "Code state" of the working memory when the turn stopped."""
        failed = [a for a in self.attempts if a.kind == "command" and not a.ok]
        return [f"{a.tool} {a.target}: {a.signature or 'error'}"[:200] for a in failed[-limit:]]


def _digest(text: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", " ", text or "").strip().encode("utf-8")).hexdigest()[:16]


def _edit_pieces(tool: str, arguments: dict, result=None) -> list[tuple[str, str]]:
    if tool not in ("write_file", "multi_edit", "edit_file"):
        # replace_symbol and other tools: the whole file before / after (result.edit_texts) when known;
        # multi-file tools (refactor) are logged without pieces (no back-and-forth detection)
        edit = getattr(result, "edit_texts", None)
        if edit and isinstance(edit, (tuple, list)) and len(edit) >= 3:
            return [(str(edit[1] or ""), str(edit[2] or ""))]
        return []
    if tool == "write_file":
        # the file before / after when known: with "" as the old text a write back and forth was never seen (review
        # 2026-10-29)
        edit = getattr(result, "edit_texts", None)
        if edit and isinstance(edit, (tuple, list)) and len(edit) >= 3:
            return [(str(edit[1] or ""), str(edit[2] or ""))]
        return [("", str(arguments.get("content") or ""))]
    if tool == "multi_edit":
        edits = arguments.get("edits") or []
        return [(str(e.get("old_text") or ""), str(e.get("new_text") or "")) for e in edits if isinstance(e, dict)]
    return [(str(arguments.get("old_text") or ""), str(arguments.get("new_text") or ""))]


def _command_target(tool: str, arguments: dict) -> str:
    if tool in ("run_shell", "shell_session"):
        return str(arguments.get("command") or arguments.get("input") or "").strip()
    if tool == "run_tests":
        return str(arguments.get("path") or arguments.get("target") or arguments.get("tests") or "").strip()
    if tool == "run_python":
        return str(arguments.get("filename") or arguments.get("path") or "").strip()
    return ""                                                     # sessions, candidates: one key per tool


def _passed(output: str) -> int | None:
    match = TEST_SUMMARY.search(output or "")
    return int(match.group(1)) if match else None


def _failures(output: str) -> int | None:
    match = TEST_SUMMARY.search(output or "")
    return int(match.group(2)) + int(match.group(3)) if match else None


TIMED_OUT = re.compile(r"Timed out after (\d+) s", re.IGNORECASE)


def _signature(tool: str, output: str) -> str | None:
    signature = error_signature(output)
    if signature:
        return signature
    # Live 2026-11-17: a pip install stopped at the 300 s limit was handed to the bigger model as
    # "-> FAILED: error", and both models read it as "the Internet is blocked"
    timed_out = TIMED_OUT.search(output or "")
    if timed_out:
        return f"timed out after {timed_out.group(1)} s (time limit, not an error of the command)"
    if tool == "run_tests":
        failing = re.findall(r"^\[\d+\]\s*(.+)$", output or "", re.MULTILINE)
        if failing:
            return "failing: " + ", ".join(sorted(line.strip()[:60] for line in failing)[:4])
    return None
