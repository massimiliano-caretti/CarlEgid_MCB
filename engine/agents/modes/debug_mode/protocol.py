"""Notes for the model and the DebugProtocol state machine (the six stages of a bug fix)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from engine.agents.modes.debug_mode.detection import (
    CLEANUP, DONE, FAILURE_EXCERPT_CHARS, FIX, HYPOTHESIZE, INSPECTION, INSTRUMENT, Leftover, MAX_GATE_ROUNDS,
    MAX_TRACES, REPRODUCE, RUN_FAILURE, STAGES, STAGE_TITLES, TEST_FILE, TODO_PREFIX, VERIFY, extract_hypotheses,
    find_leftover_instrumentation, is_debug_line,
)


# --------------------------------------------------------------------------- #
# Notes for the model
# --------------------------------------------------------------------------- #

PROTOCOL_NOTE = (
    "[Debugging protocol active for this bug] Work in these stages, in order:\n"
    "1. REPRODUCE: a failing test the request names is the reproduction (run it); otherwise write a minimal "
    "reproduction test in the project's tests folder (a script in $CARLEGID_SCRATCH if a test is impossible or the "
    "request forbids changing the tests), run it and record the exact failure. Do not edit the code before you have "
    "seen it fail.\n"
    "2. HYPOTHESES: write 2-3 numbered hypotheses about the cause, each with how you will test it.\n"
    "3. INSTRUMENT (if the cause is not obvious): trace_execution on the reproduction, or a probe script in "
    "$CARLEGID_SCRATCH that calls the project's functions and prints what they return; never rename, wrap or edit a "
    "project function to observe it (a DEBUG-marked print line at most); for a regression with git history you can "
    "use git_bisect with the reproduction command.\n"
    "4. FIX the root cause, not the symptom.\n"
    "5. VERIFY: run the same reproduction again and show that it passes now.\n"
    "6. CLEANUP: remove every DEBUG line you added before finishing."
)
STAGE_NOTES = {
    HYPOTHESIZE: ("[Debugging: stage 2/6 HYPOTHESES] Reproduced. Exact failure:\n{failure}\n"
                  "Now write 2-3 numbered hypotheses about the cause, each with how you will test it "
                  "(trace_execution on the reproduction shows the actual runtime values)."),
    INSTRUMENT: ("[Debugging: stage 3/6 INSTRUMENT] Test your hypotheses: read the code involved and run "
                 "trace_execution on the failing reproduction (runtime values block by block, nothing to clean up) "
                 "instead of manual prints; where it cannot help, a probe script in $CARLEGID_SCRATCH that calls the "
                 "project's functions (or a print marked `# DEBUG`), or git_bisect for a regression. Never rename, "
                 "wrap or rewrite a project function to observe it. Then fix the root cause."),
    VERIFY: ("[Debugging: stage 5/6 VERIFY] Fix applied. Run the reproduction again ({reproduction}) and show "
             "that it passes now."),
    CLEANUP: ("[Debugging: stage 6/6 CLEANUP] The reproduction passes. Remove the instrumentation you added "
              "(DEBUG prints/logging) before finishing."),
}
EDIT_BEFORE_REPRODUCE_NOTE = (
    "[Debugging] You changed the code before reproducing the failure. Run a failing test or a minimal script "
    "first, so the fix can be verified against the exact failure.")
EDIT_BEFORE_HYPOTHESES_NOTE = (
    "[Debugging] Before fixing, write 2-3 numbered hypotheses about the cause and how you tested them: a fix "
    "without a confirmed cause often hides the symptom.")
STILL_FAILING_NOTE = (
    "[Debugging] The reproduction still fails after your fix:\n{failure}\n"
    "Your hypothesis was probably wrong: go back to the hypotheses, test the next one, then fix again.")
UNVERIFIED_NOTE = (
    "[Debugging: VERIFY before finishing] You fixed the code but did not run the reproduction again "
    "({reproduction}). Run it now and show that it passes.")
LEFTOVER_NOTE = (
    "[Debugging: CLEANUP before finishing] The diff of this turn still contains debug instrumentation:\n{items}\n"
    "Remove these lines (or explain in the answer why one must stay), then finish.")


# --------------------------------------------------------------------------- #
# State machine
# --------------------------------------------------------------------------- #

@dataclass
class DebugProtocol:
    """The stages of one debugging turn. Pure state: no I/O (the loop hooks below do the I/O)."""
    symptom: str = ""
    active: bool = False
    stage: str = REPRODUCE
    failure: str = ""                                    # exact failure of the reproduction
    reproduction: str = ""                               # how it was reproduced (tool + command/path)
    reproduction_tool: str = ""
    hypotheses: list[str] = field(default_factory=list)
    instrumented: bool = False
    instrumentation: dict[str, set[str]] = field(default_factory=dict)   # path -> stripped debug lines added
    fixed_files: set[str] = field(default_factory=set)
    verified: bool = False
    leftovers: list[Leftover] = field(default_factory=list)
    notes_given: set[str] = field(default_factory=set)
    gate_rounds: int = 0
    changed: bool = False                                # stage changed since the last card/activity update
    repro: Any = None                                    # reproduction test (engine/coding/analysis/reproduction.py)
    traces: list[dict] = field(default_factory=list)     # trace_execution runs: target, outcome, excerpt
    prefetched: bool = False                             # the pre-fetch showed the failure: no hypotheses stage asked

    # -------------------------------------------------------------- transitions

    def activate(self, symptom: str = "") -> bool:
        """True when the protocol was off and is now on."""
        if symptom and not self.symptom:
            self.symptom = symptom[:300]
        if self.active:
            return False
        self.active, self.stage, self.changed = True, REPRODUCE, True
        return True

    def _go(self, stage: str) -> bool:
        if stage == self.stage:
            return False
        self.stage, self.changed = stage, True
        return True

    def stage_index(self) -> int:
        return STAGES.index(self.stage) + 1 if self.stage in STAGES else len(STAGES)

    def _once(self, key: str, note: str) -> list[str]:
        if key in self.notes_given:
            return []
        self.notes_given.add(key)
        return [note]

    def record_failure(self, failure: str, reproduction: str = "", tool: str = "") -> list[str]:
        self.failure = failure.strip()[-FAILURE_EXCERPT_CHARS:]
        self.reproduction = self.reproduction or reproduction
        self.reproduction_tool = self.reproduction_tool or tool
        if self.stage == REPRODUCE and self._go(HYPOTHESIZE):
            return [STAGE_NOTES[HYPOTHESIZE].format(failure=self.failure or "(see the output above)")]
        return []

    def record_hypotheses(self, hypotheses: list[str]) -> list[str]:
        items = [str(h).strip()[:300] for h in hypotheses if str(h).strip()][:3]
        if not items:
            return []
        self.hypotheses = items
        if self.stage in (REPRODUCE, HYPOTHESIZE) and self._go(FIX if self.prefetched else INSTRUMENT):
            return [] if self.prefetched else [STAGE_NOTES[INSTRUMENT] + self.trace_hint()]
        return []

    # -------------------------------------------------------------- runtime trace (trace_execution)

    def trace_hint(self) -> str:
        """The concrete trace_execution call for the reproduction, when it was a test id / trace target."""
        if self.reproduction_tool in ("run_tests", "trace_execution") and ": " in self.reproduction:
            target = self.reproduction.split(": ", 1)[1].strip()
            if target:
                return f' Suggested: trace_execution(target="{target[:160]}").'
        return ""

    def observe_trace(self, label: str, ok: bool, outcome: str, failed: bool, text: str) -> list[str]:
        """A trace_execution run: recorded in the state; it is instrumentation, a reproduction or a verification."""
        if not self.active:
            return []
        if ok:
            excerpt = "\n".join(line for line in (text or "").splitlines()
                                 if "raises " in line or "→ raised" in line or line.startswith("Outcome"))[:400]
            self.traces = (self.traces + [{"target": label[:200], "outcome": (outcome or "").splitlines()[0][:200]
                                           if outcome else "", "failed": bool(failed), "excerpt": excerpt}])[-MAX_TRACES:]
        if self.stage in (HYPOTHESIZE, INSTRUMENT):
            self.observe_probe()
            return []
        if ok and self.stage == REPRODUCE and failed:
            return self.record_failure(outcome or text[-FAILURE_EXCERPT_CHARS:], label, "trace_execution")
        if ok and self.stage in (FIX, VERIFY):
            return self.observe_run("trace_execution", label, not failed, outcome)
        return []

    def observe_text(self, text: str) -> list[str]:
        if not self.active or self.hypotheses or self.stage not in (REPRODUCE, HYPOTHESIZE):
            return []
        found = extract_hypotheses(text)
        return self.record_hypotheses(found) if found else []

    def observe_run(self, tool: str, label: str, ok: bool, output: str) -> list[str]:
        """A test/script/command ran: reproduction in stage 1, verification after the fix."""
        if not self.active or INSPECTION.match(label):
            return []
        failed = (not ok) or bool(RUN_FAILURE.search(output or ""))
        if self.stage == REPRODUCE:
            return self.record_failure(output or "", label, tool) if failed else []
        if self.stage in (FIX, VERIFY, CLEANUP) and self.fixed_files:   # a failing run undoes a verification (review 2026-10-29)
            same_kind = tool == self.reproduction_tool or tool == "run_tests" or not self.reproduction_tool
            if not same_kind:
                return []
            if failed:
                self.verified = False
                self._go(VERIFY)
                return [STILL_FAILING_NOTE.format(failure=(output or "").strip()[-FAILURE_EXCERPT_CHARS:])]
            self.verified = True
            return [STAGE_NOTES[CLEANUP]] if self._go(CLEANUP) and self.instrumentation else []
        return []

    def observe_probe(self) -> None:
        """A probe script, run_python or a bisect: the instrument stage is in use."""
        if self.active and self.stage in (HYPOTHESIZE, INSTRUMENT):
            self.instrumented = True
            self._go(INSTRUMENT)

    def observe_edit(self, path: str, lines: list[str], scratch: bool, observes: bool = False) -> list[str]:
        """An edit of the turn: instrumentation (DEBUG lines, probes in the scratch area) or the fix. observes: the edit
        changes nothing the code computes (same_behaviour.py), so it is no fix and undoes no verification."""
        if not self.active:
            return []
        if scratch:                                      # probe scripts in the chat's working folder
            self.observe_probe()
            return []
        lenient = self.stage in (HYPOTHESIZE, INSTRUMENT) or (self.stage == REPRODUCE and not self.fixed_files)
        debug = [line for line in lines if is_debug_line(line, lenient=lenient)]
        if debug:
            self.instrumentation.setdefault(path, set()).update(debug)
            self.instrumented = True
        if observes or (lines and len(debug) == len(lines)):         # only instrumentation: stage 3
            if debug and self.stage in (HYPOTHESIZE, INSTRUMENT):
                self._go(INSTRUMENT)
            return []
        if (self.stage == CLEANUP and not lines) or TEST_FILE.search(path):   # removal / failing test; a CLEANUP
            return []                                    # edit adding code is a new fix to verify (review 2026-10-29)
        notes: list[str] = []
        if self.stage == REPRODUCE:
            notes += self._once("edit_before_reproduce", EDIT_BEFORE_REPRODUCE_NOTE)
        elif not self.hypotheses and self.stage == HYPOTHESIZE and not self.prefetched:
            notes += self._once("edit_before_hypotheses", EDIT_BEFORE_HYPOTHESES_NOTE)
        self.fixed_files.add(path)
        self.verified = False
        if self._go(VERIFY) or self.stage == VERIFY:
            notes += self._once("verify_note", STAGE_NOTES[VERIFY].format(
                reproduction=self.reproduction or "the failing test or script"))
        return notes

    def end_check(self, diff_text: str, present: dict[str, list[str]] | None = None) -> str | None:
        """
        Turn end: a note when the fix is not verified or instrumentation is left in the diff (at most
        MAX_GATE_ROUNDS times); None = the model may finish.
        """
        if not self.active or self.gate_rounds >= MAX_GATE_ROUNDS:
            return None
        recorded = set().union(*self.instrumentation.values()) if self.instrumentation else set()
        leftovers = find_leftover_instrumentation(diff_text, recorded)
        known = {(item.path, item.text) for item in leftovers}
        for path, lines in (present or {}).items():
            leftovers += [Leftover(path, 0, line) for line in lines if (path, line) not in known]
        self.leftovers = leftovers
        if self.fixed_files and self.failure and not self.verified and "unverified_gate" not in self.notes_given:
            self.notes_given.add("unverified_gate")
            self.gate_rounds += 1
            self._go(VERIFY)
            return UNVERIFIED_NOTE.format(reproduction=self.reproduction or "the failing test or script")
        if leftovers:
            self.gate_rounds += 1
            self._go(CLEANUP)
            items = "\n".join(f"- {item.describe()}" for item in leftovers[:12])
            return LEFTOVER_NOTE.format(items=items)
        if self.fixed_files and (self.verified or not self.failure):
            self._go(DONE)
        return None

    # -------------------------------------------------------------- presentation

    def todo_items(self) -> list:
        from engine.agents.review.todos import CANCELLED, DONE as TODO_DONE, IN_PROGRESS, PENDING, TodoItem

        current = self.stage_index()
        items = []
        for index, stage in enumerate(STAGES, 1):
            text = STAGE_TITLES[stage]
            if stage == REPRODUCE and self.failure:
                text += f": {self.failure.strip().splitlines()[-1][:90]}"
            if stage in (REPRODUCE, VERIFY) and self.repro is not None and getattr(self.repro, "path", ""):
                text += f" [{self.repro.path}: {self.repro.status.replace('_', ' ')}]"
            if stage == HYPOTHESIZE and self.hypotheses:
                text += f" ({len(self.hypotheses)} listed)"
            if self.stage == DONE or index < current:
                status = CANCELLED if stage == INSTRUMENT and not self.instrumented else TODO_DONE
            elif index == current:
                status = IN_PROGRESS
            else:
                status = PENDING
            items.append(TodoItem(f"{TODO_PREFIX}{index}", text, status))
        return items

    def activity_detail(self) -> tuple[str, int]:
        if self.stage == DONE:
            return "Debugging: done", len(STAGES)
        return f"Debugging {self.stage_index()}/{len(STAGES)}: {STAGE_TITLES[self.stage]}", self.stage_index()

    # -------------------------------------------------------------- durable task state (agents/task_store.py)

    def to_state(self) -> dict:
        return {"active": self.active, "stage": self.stage, "symptom": self.symptom, "failure": self.failure,
                "reproduction": self.reproduction, "reproduction_tool": self.reproduction_tool,
                "hypotheses": list(self.hypotheses), "instrumented": self.instrumented,
                "instrumentation": {path: sorted(lines) for path, lines in self.instrumentation.items()},
                "fixed_files": sorted(self.fixed_files), "verified": self.verified, "traces": list(self.traces),
                "reproduction_test": self.repro.to_dict() if self.repro is not None else None}

    def restore(self, state: dict) -> None:
        """Back to a saved stage (resume after an interruption): the notes already given are not repeated."""
        self.active = bool(state.get("active", True))
        self.stage = state.get("stage") if state.get("stage") in (*STAGES, DONE) else REPRODUCE
        for name in ("symptom", "failure", "reproduction", "reproduction_tool"):
            setattr(self, name, str(state.get(name) or ""))
        self.hypotheses = [str(h) for h in state.get("hypotheses") or []][:3]
        self.instrumented = bool(state.get("instrumented"))
        self.instrumentation = {str(p): set(lines) for p, lines in (state.get("instrumentation") or {}).items()}
        self.fixed_files = set(state.get("fixed_files") or [])
        self.verified = bool(state.get("verified"))
        self.traces = [dict(t) for t in state.get("traces") or [] if isinstance(t, dict)][-MAX_TRACES:]
        if state.get("reproduction_test"):
            from engine.coding.analysis.reproduction import ReproductionTest
            self.repro = ReproductionTest.from_dict(state.get("reproduction_test"))
        self.changed = True
