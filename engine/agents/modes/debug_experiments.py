"""
The debugging loop as checkable steps (agent.debug_experiment_gate: off by default | note).

The debugging protocol (debug_mode.py) asks for 2-3 hypotheses and how to test each. Longer reasoning is not the
measure of a good diagnosis; a short loop with checkable steps is:

    symptom -> hypotheses -> a testable PREDICTION that tells them apart -> experiment -> result -> decision

This board keeps that loop next to the protocol of the turn: the hypotheses (from the protocol), the prediction of
each (written by the model: "H1 predicts ...", "if H2 then ...", "expect ..."), the experiments (test / script /
trace runs after the hypotheses and before the fix, with their result) and the decisions ("H1 confirmed", "H2 ruled
out"). The gate: when two or more hypotheses are still open and no experiment has told them apart, a fix that edits
a SECOND subsystem (a change for each competing cause, e.g. the cache and the locking) gets one note: run the
experiment that distinguishes them first. A note, never a block: the edit is already done and stays.

Mode note also asks once for the distinguishing prediction when the hypotheses carry none. Off: nothing is created,
nothing is said (the protocol works exactly as before). With the task ledger on (engine/coding/turn/task_ledger.py)
the board is listed in its "Debugging" section (H and X entries), and the model's status edits there come back here.
Pure state plus the two hooks at the end.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from engine.core.settings.agent_coding import turn_setting

logger = logging.getLogger(__name__)

MODE_OFF, MODE_NOTE = "off", "note"
MAX_EXPERIMENTS = 8
RESULT_CHARS = 200
OPEN, CONFIRMED, REFUTED = "open", "confirmed", "refuted"
EXPERIMENT_TOOLS = {"run_tests", "run_python", "run_shell", "shell_session", "python_session", "trace_execution"}

# Decisions and predictions written by the model (multilingual user-facing data: keep English and Italian)
_H = r"(?:\bH|\bhypothes[ie]s\s*#?|\bipotesi\s*#?)\s*(\d)\b"
CONFIRM_WORDS = r"(confirmed|is the cause|verified|confermata|è la causa)"
REFUTE_WORDS = r"(refuted|ruled out|rejected|excluded|disproved|eliminated|smentita|esclusa|scartata)"
DECIDED = re.compile(_H + r"[^.\n]{0,60}?\b(?:" + CONFIRM_WORDS + "|" + REFUTE_WORDS + r")", re.I)
PREDICTION = re.compile(_H + r"[^.\n]{0,40}?\b(?:predicts?|prediction|expects?|would (?:show|make|give)|prevede|"
                        r"previsione)\b[:\s]*([^\n]{8,200})", re.I)
INLINE_PREDICTION = re.compile(r"\b(?:predicts?|prediction|expect(?:ed|s)?|if (?:so|true)|then we should see|"
                               r"test(?:ed)? by|check(?:ed)? by|prevede|previsione|si vedrebbe)\b[:\s]*(.{8,200})", re.I)

GATE_NOTE = (
    "[Debugging: experiment first] Hypotheses {open} are still open and no experiment has told them apart, yet the fix "
    "now changes a second subsystem ({first} and {second}): one change per competing cause hides which one was "
    "the bug. Write the prediction that distinguishes them (what each hypothesis expects to see), run that experiment "
    "(a test, a probe, trace_execution), record the result and mark the hypothesis confirmed or refuted; then fix "
    "only the subsystem the result points to (and undo the other change if it is not needed).")
PREDICTION_NOTE = (
    "[Debugging: predictions] For each hypothesis write what it predicts you will observe (\"H1 predicts ...\"), "
    "choosing an experiment whose outcome differs between them; after running it, write \"H<n> confirmed\" or "
    "\"H<n> refuted\".")


def mode(settings) -> str:
    agent = getattr(settings, "agent", None)
    return _mode_of(getattr(agent, "debug_experiment_gate", MODE_OFF))


def loop_mode(loop) -> str:
    """mode() of this loop: the turn's own value (the coding bench's paired arms) or the setting."""
    return _mode_of(turn_setting(loop, "debug_experiment_gate", MODE_OFF))


def _mode_of(value) -> str:
    value = str(value or MODE_OFF).strip().lower()
    return MODE_NOTE if value in (MODE_NOTE, "on", "true") else MODE_OFF


def subsystem(path: str) -> str:
    """The subsystem of a project path: its first two folders (a leading src/ skipped), the root otherwise."""
    parts = [p for p in PurePosixPath(str(path).replace("\\", "/")).parts[:-1] if p not in ("/", ".")]
    if parts and parts[0] in ("src", "lib", "app"):
        parts = parts[1:] or parts
    return "/".join(parts[:2]) or "(root)"


@dataclass
class Hypothesis:
    number: int
    text: str
    prediction: str = ""
    status: str = OPEN


@dataclass
class Experiment:
    number: int
    label: str
    result: str
    ok: bool
    open_then: list[int] = field(default_factory=list)      # the hypotheses still open when it ran


@dataclass
class DebugBoard:
    hypotheses: list[Hypothesis] = field(default_factory=list)
    experiments: list[Experiment] = field(default_factory=list)
    fix_subsystems: dict[str, str] = field(default_factory=dict)    # subsystem -> first fixed file in it
    notes_given: set[str] = field(default_factory=set)
    version: int = 0

    def open_hypotheses(self) -> list[Hypothesis]:
        return [h for h in self.hypotheses if h.status == OPEN]

    def sync_hypotheses(self, texts: list[str]) -> None:
        """The protocol's hypotheses (in order); a known one keeps its prediction and status."""
        for number, text in enumerate(texts, 1):
            known = next((h for h in self.hypotheses if h.number == number), None)
            if known is None:
                prediction = INLINE_PREDICTION.search(text)
                self.hypotheses.append(Hypothesis(number, " ".join(text.split())[:240],
                                                  prediction.group(1).strip()[:200] if prediction else ""))
                self.version += 1

    def observe_text(self, text: str) -> None:
        for match in PREDICTION.finditer(text or ""):
            hypothesis = self._get(int(match.group(1)))
            if hypothesis is not None and not hypothesis.prediction:
                hypothesis.prediction, self.version = match.group(2).strip()[:200], self.version + 1
        for match in DECIDED.finditer(text or ""):
            self.decide(int(match.group(1)), CONFIRMED if match.group(2) else REFUTED)

    def decide(self, number: int, status: str) -> None:
        hypothesis = self._get(number)
        if hypothesis is not None and hypothesis.status != status:
            hypothesis.status, self.version = status, self.version + 1

    def _get(self, number: int) -> Hypothesis | None:
        return next((h for h in self.hypotheses if h.number == number), None)

    def observe_experiment(self, label: str, ok: bool, output: str) -> None:
        if len(self.open_hypotheses()) < 1:
            return
        lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
        result = (lines[-1] if lines else ("ok" if ok else "failed"))[:RESULT_CHARS]
        number = (self.experiments[-1].number + 1) if self.experiments else 1
        self.experiments = (self.experiments + [Experiment(number, label[:160], result, ok,
                                                           [h.number for h in self.open_hypotheses()])])[-MAX_EXPERIMENTS:]
        self.version += 1

    def told_apart(self) -> bool:
        """An experiment ran and at least one hypothesis was decided (or only one is left open)."""
        return len(self.open_hypotheses()) < 2

    def observe_fix(self, path: str, gate: str) -> str | None:
        """A fix edit of the turn: the gate note when it opens a second subsystem with the hypotheses undecided."""
        area = subsystem(path)
        if area in self.fix_subsystems:
            return None
        first = next(iter(self.fix_subsystems.values()), None)
        self.fix_subsystems[area] = path
        self.version += 1
        if gate != MODE_NOTE or first is None or self.told_apart() or "gate" in self.notes_given:
            return None
        self.notes_given.add("gate")
        return GATE_NOTE.format(open=", ".join(f"H{h.number}" for h in self.open_hypotheses()), first=first,
                                second=path)

    def prediction_note(self, gate: str) -> str | None:
        if gate != MODE_NOTE or len(self.hypotheses) < 2 or "prediction" in self.notes_given:
            return None
        if any(h.prediction for h in self.hypotheses):
            return None
        self.notes_given.add("prediction")
        return PREDICTION_NOTE

    # ------------------------------------------------------------------ the ledger and the durable state
    def ledger_lines(self) -> list[tuple[str, str, str, str]]:
        """(kind, key, status, text) of the board for the task ledger's Debugging section."""
        lines = [("H", f"hyp:{h.number}", h.status, f"H{h.number}: {h.text}"
                  + (f"; predicts: {h.prediction}" if h.prediction else "; prediction: (to write)"))
                 for h in self.hypotheses]
        lines += [("X", f"exp:{x.number}", "done", f"{x.label} -> {x.result}"
                   + (f"; open then: {', '.join(f'H{n}' for n in x.open_then)}" if x.open_then else ""))
                  for x in self.experiments]
        return lines

    def apply_ledger_status(self, key: str, status: str) -> None:
        """A status the model wrote on an H entry of the ledger ("confirmed", "refuted", "open")."""
        if key.startswith("hyp:") and status:
            word = status.split(":")[0].strip().lower()
            if re.match(CONFIRM_WORDS, word, re.I):
                self.decide(int(key[4:]), CONFIRMED)
            elif re.match(REFUTE_WORDS, word, re.I):
                self.decide(int(key[4:]), REFUTED)

    def to_state(self) -> dict:
        return {"hypotheses": [vars(h) for h in self.hypotheses], "experiments": [vars(x) for x in self.experiments],
                "fix_subsystems": dict(self.fix_subsystems), "notes_given": sorted(self.notes_given)}

    @classmethod
    def from_state(cls, state: dict | None) -> "DebugBoard":
        state = state or {}
        return cls([Hypothesis(**h) for h in state.get("hypotheses") or [] if isinstance(h, dict)],
                   [Experiment(**x) for x in state.get("experiments") or [] if isinstance(x, dict)],
                   dict(state.get("fix_subsystems") or {}), set(state.get("notes_given") or []))


# --------------------------------------------------------------------------- #
# Hooks (engine/agents/loop/task_ledger_hooks.py calls them; never raise)
# --------------------------------------------------------------------------- #

def board_for(loop) -> DebugBoard | None:
    """The board of the turn, created when the protocol is active and the setting is on."""
    board = getattr(loop, "debug_board", None)
    if board is not None:
        return board
    session = getattr(loop, "debug", None)
    if session is None or not session.active or loop_mode(loop) == MODE_OFF:
        return None
    loop.debug_board = DebugBoard()
    return loop.debug_board


def observe_text(loop, content: str) -> None:
    try:
        board = board_for(loop)
        if board is None:
            return
        board.sync_hypotheses(list(loop.debug.protocol.hypotheses))
        board.observe_text(content)
        note = board.prediction_note(loop_mode(loop))
        if note:
            loop.add_note(note)
    except Exception as exc:
        logger.warning("Debugging board (text) failed: %s", exc)


def observe(loop, call: dict, result, fixed_before: set[str]) -> None:
    """After debug_mode.observe: experiments before the fix, the gate on the fix edits that came with this call."""
    try:
        board = board_for(loop)
        if board is None:
            return
        protocol = loop.debug.protocol
        board.sync_hypotheses(list(protocol.hypotheses))
        if call["name"] in EXPERIMENT_TOOLS and protocol.hypotheses and not fixed_before:
            from engine.agents.modes.debug_mode import _call_label
            board.observe_experiment(_call_label(call), bool(result.ok), str(result.output or ""))
        gate = loop_mode(loop)
        for path in sorted(set(protocol.fixed_files) - set(fixed_before)):
            note = board.observe_fix(path, gate)
            if note:
                loop.add_note(note)
                loop._trace.event("debug_experiment_gate", note[:160], problem=False)
    except Exception as exc:
        logger.warning("Debugging board (tool call) failed: %s", exc)
