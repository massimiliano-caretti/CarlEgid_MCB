"""
Pure parts of the candidate fixes (agent.candidate_fixes, candidate_fixes.py): the time budget, the diverse framings,
the hypothesis a candidate names, the selection and the edit_file calls that apply the chosen one. No I/O here.

Budget (the arithmetic of step_output_cap.py, for several model calls):

    slice     = min(seconds left x agent.candidate_fixes_time_share, agent.candidate_fixes_max_s)
    one       = new prompt tokens / reading speed + EXPECTED_PATCH_TOKENS / writing speed + test run + copy
    fixed     = one baseline test run + copy (only when related tests exist) + the chat prompt re-read after the
                candidates (0 when they continue the chat's cached prompt)
    count     = min(agent.candidate_fixes_max, floor((slice - fixed) / one))

count < 2 = nothing runs and no model call is made: the turn goes on exactly as without the setting. Each candidate's
num_predict is cut to what still fits the slice, so a long answer cannot overrun it. The speeds are the turn's own
(the writing speed as step_output_cap.writing_speed measures it), else the model's stored ones.

Diversity: each candidate gets another framing (a different kind of cause to look for) and temperature, names its
hypothesis on a first "HYPOTHESIS:" line, and from the second one on is shown the hypotheses already proposed and asked
for a different one. A candidate whose diff equals an earlier one is not validated again (an identical retry).

Selection: among the candidates that pass everything (the reproduction, the tests the request names, no related test
broken), the smallest diff, then the fewest files touched, then the earliest.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

MODE_OFF, MODE_AUTO, MODE_ON = "off", "auto", "on"
DEFAULT_MAX = 3                    # agent.candidate_fixes_max: candidates per turn, at most (2..4)
MIN_CANDIDATES, MAX_CANDIDATES = 2, 4
DEFAULT_SHARE = 0.5                # agent.candidate_fixes_time_share: of the seconds left; the rest is the loop's
DEFAULT_MAX_S = 240.0              # agent.candidate_fixes_max_s: the slice's ceiling (also without a deadline)
EXPECTED_PATCH_TOKENS = 600        # what one SEARCH/REPLACE answer writes, for the count (see the module docstring)
PATCH_TOKENS = 1400                # num_predict of one candidate, at most
MIN_PATCH_TOKENS = 250             # below this a candidate is not asked for (no room for a fix)
DEFAULT_PREFILL_TPS = 800.0        # prompt reading speed when nothing is measured (the 9B read 1,146/s in the trial)
DEFAULT_TEST_S = 10.0              # one test run in a copy when the turn has not timed one
COPY_S = 2.0                       # making one isolated copy (git worktree add + uncommitted files)
HYPOTHESIS_CHARS = 200

# (temperature, approach): a different KIND of cause per candidate, never the same prompt sampled again
FRAMINGS: tuple[tuple[float, str], ...] = (
    (0.2, "the most likely root cause, fixed with the smallest change that makes the failing test pass."),
    (0.6, "a cause in how values are created, copied or shared: defaults evaluated once, state kept between calls, "
          "objects mutated in place or aliased."),
    (0.8, "a cause in a boundary or a condition: off-by-one, empty or missing input, a comparison, rounding, ordering "
          "or a wrong branch."),
    (0.7, "a cause one level away from the reported function: a helper it calls or the code that calls it."),
)
HYPOTHESIS_LINE = re.compile(r"^\W*(?:HYPOTHESIS|IPOTESI)\W*:?\s*(.+)$", re.IGNORECASE | re.MULTILINE)
WORDS = re.compile(r"[a-z0-9_]+")


@dataclass
class Budget:
    left_s: float | None            # seconds left of the turn (None = no deadline: agent.candidate_fixes_max_s alone)
    slice_s: float
    gen_tps: float
    prefill_tps: float
    one_s: float                    # one candidate: prompt, answer, test run, copy
    fixed_s: float                  # baseline run + copy, chat prompt re-read
    count: int
    reason: str

    def as_dict(self) -> dict:
        return {"left_s": None if self.left_s is None else round(self.left_s, 1), "slice_s": round(self.slice_s, 1),
                "gen_tps": round(self.gen_tps, 1), "prefill_tps": round(self.prefill_tps, 1),
                "one_s": round(self.one_s, 1), "fixed_s": round(self.fixed_s, 1), "count": self.count,
                "reason": self.reason}


def plan_budget(*, left_s: float | None, gen_tps: float | None, prefill_tps: float | None, prompt_tokens: int,
                test_s: float | None, baseline: bool, rewarm_tokens: int = 0, share: float = DEFAULT_SHARE,
                max_s: float = DEFAULT_MAX_S, max_count: int = DEFAULT_MAX) -> Budget:
    """How many candidates fit (count < 2: none is asked for). No writing speed known = none."""
    share = min(max(float(share or 0), 0.0), 0.9)
    cap = max(0.0, float(max_s or 0))
    slice_s = min(cap, max(0.0, left_s) * share) if left_s is not None else cap
    reading = float(prefill_tps) if prefill_tps and prefill_tps > 0 else DEFAULT_PREFILL_TPS
    test = float(test_s) if test_s and test_s > 0 else DEFAULT_TEST_S
    if not gen_tps or gen_tps <= 0:
        return Budget(left_s, slice_s, 0.0, reading, 0.0, 0.0, 0, "no measured writing speed")
    one = max(0, prompt_tokens) / reading + EXPECTED_PATCH_TOKENS / gen_tps + test + COPY_S
    fixed = (test + COPY_S if baseline else 0.0) + max(0, rewarm_tokens) / reading
    wanted = max(MIN_CANDIDATES, min(MAX_CANDIDATES, int(max_count or DEFAULT_MAX)))
    count = max(0, min(wanted, math.floor((slice_s - fixed) / one))) if one > 0 else 0
    reason = (f"{count} candidates fit {slice_s:.0f} s" if count >= MIN_CANDIDATES else
              f"only {count} candidate(s) fit {slice_s:.0f} s ({one:.0f} s each + {fixed:.0f} s): the normal loop")
    return Budget(left_s, slice_s, float(gen_tps), reading, one, fixed, count, reason)


def num_predict(seconds_left: float, budget: Budget, prompt_tokens: int, test_s: float | None) -> int:
    """The tokens one candidate may write with `seconds_left` of the slice (0 = no room for one more)."""
    test = float(test_s) if test_s and test_s > 0 else DEFAULT_TEST_S
    room = seconds_left - max(0, prompt_tokens) / budget.prefill_tps - test - COPY_S
    tokens = min(PATCH_TOKENS, int(max(0.0, room) * budget.gen_tps))
    return tokens if tokens >= MIN_PATCH_TOKENS else 0


def framing(number: int) -> tuple[float, str]:
    """Temperature and approach of candidate `number` (1-based)."""
    return FRAMINGS[(number - 1) % len(FRAMINGS)]


def hypothesis_of(answer: str) -> str:
    match = HYPOTHESIS_LINE.search(answer or "")
    return " ".join(match.group(1).split())[:HYPOTHESIS_CHARS] if match else ""


def same_hypothesis(first: str, second: str) -> bool:
    """Two hypotheses that say the same thing (most of their words in common)."""
    a, b = set(WORDS.findall(first.lower())), set(WORDS.findall(second.lower()))
    if not a or not b:
        return False
    return len(a & b) / len(a | b) >= 0.8


@dataclass
class Candidate:
    number: int
    temperature: float
    approach: str
    hypothesis: str = ""
    files: dict[str, str] = field(default_factory=dict)     # path -> new content
    diff: str = ""
    problem: str = ""                                       # why it was not validated or failed ("" = passed so far)
    twin_of: int = 0                                        # the earlier candidate with the same diff
    repro_ok: bool | None = None                            # None = no reproduction test
    named_ok: bool | None = None                            # None = no test named in the request
    introduced: list[str] = field(default_factory=list)     # related tests it breaks (names, or "N more failing")
    validated: bool = False                                 # ran in an isolated copy
    tokens: int = 0                                         # num_predict it was given
    seconds: float = 0.0
    via: str = ""                                           # "chat" (continuation of the turn's prompt) | "standalone"

    @property
    def passed(self) -> bool:
        return (self.validated and not self.problem and self.repro_ok is not False and self.named_ok is not False
                and not self.introduced and (self.repro_ok is True or self.named_ok is True))

    @property
    def diff_lines(self) -> int:
        return sum(1 for line in self.diff.splitlines() if line[:1] in "+-" and not line.startswith(("+++", "---")))

    def summary(self) -> str:
        """One line for the note and the record."""
        if self.passed:
            state = "passes the reproduction and the related tests"
        elif self.problem:
            state = self.problem
        else:
            parts = []
            if self.repro_ok is False:
                parts.append("the reproduction still fails")
            if self.named_ok is False:
                parts.append("a test named in the request still fails")
            if self.introduced:
                parts.append("breaks " + ", ".join(self.introduced[:3]))
            state = "; ".join(parts) or "not validated"
        what = f" ({self.hypothesis})" if self.hypothesis else ""
        return f"candidate {self.number}{what}: {state}"

    def as_dict(self) -> dict:
        return {"number": self.number, "temperature": self.temperature, "hypothesis": self.hypothesis,
                "files": sorted(self.files), "diff_lines": self.diff_lines, "problem": self.problem,
                "twin_of": self.twin_of, "repro_ok": self.repro_ok, "named_ok": self.named_ok,
                "introduced": self.introduced[:5], "validated": self.validated, "passed": self.passed,
                "tokens": self.tokens, "seconds": round(self.seconds, 1), "via": self.via}


def select(candidates: list[Candidate]) -> Candidate | None:
    """The candidate that passes everything with the smallest diff, then the fewest files, then the earliest."""
    passing = [c for c in candidates if c.passed]
    return min(passing, key=lambda c: (c.diff_lines, len(c.files), c.number)) if passing else None


def best_partial(candidates: list[Candidate]) -> Candidate | None:
    """The closest miss, shown as evidence when none passes: the reproduction passing first, then fewer tests broken."""
    tried = [c for c in candidates if c.validated and not c.problem]
    if not tried:
        return None
    return min(tried, key=lambda c: (c.repro_ok is False, c.named_ok is False, len(c.introduced), c.diff_lines,
                                     c.number))


# --------------------------------------------------------------------------- #
# The chosen candidate as edit_file calls (the loop's own tool path applies it)
# --------------------------------------------------------------------------- #

MIN_OLD_LINES = 3                  # non-blank lines of an old_text that stands for a read (edit_match.KNOWN_MIN_LINES)


def edit_hunks(before: str, after: str) -> tuple[str, str] | None:
    """
    (old_text, new_text) of ONE edit that turns `before` into `after`: the changed lines between the common head and
    tail, widened by whole lines until old_text occurs exactly once and holds MIN_OLD_LINES non-blank lines.
    None when there is nothing to change.
    """
    if before == after:
        return None
    old_lines, new_lines = before.split("\n"), after.split("\n")
    head = 0
    while head < min(len(old_lines), len(new_lines)) and old_lines[head] == new_lines[head]:
        head += 1
    tail = 0
    while (tail < min(len(old_lines), len(new_lines)) - head
           and old_lines[len(old_lines) - 1 - tail] == new_lines[len(new_lines) - 1 - tail]):
        tail += 1
    start, old_end, new_end = head, len(old_lines) - tail, len(new_lines) - tail
    while True:
        old = "\n".join(old_lines[start:old_end])
        enough = sum(1 for line in old_lines[start:old_end] if line.strip()) >= MIN_OLD_LINES
        if old and enough and before.count(old) == 1:
            return old, "\n".join(new_lines[start:new_end])
        if start == 0 and old_end == len(old_lines):
            return before, after                               # the whole file: unique by definition
        if start > 0:
            start -= 1
        if old_end < len(old_lines):
            old_end += 1
            new_end += 1


def edit_arguments(root, before: dict[str, str], after: dict[str, str]) -> list[dict]:
    """edit_file arguments (path, old_text, new_text) for every changed file, in path order."""
    from pathlib import Path

    found = []
    for path in sorted(after):
        hunk = edit_hunks(before.get(path, ""), after[path])
        if hunk is not None:
            found.append({"path": str(Path(root) / path), "old_text": hunk[0], "new_text": hunk[1]})
    return found


__all__ = ["Budget", "Candidate", "DEFAULT_MAX", "DEFAULT_MAX_S", "DEFAULT_SHARE", "EXPECTED_PATCH_TOKENS",
           "FRAMINGS", "MAX_CANDIDATES", "MIN_CANDIDATES", "MODE_AUTO", "MODE_OFF", "MODE_ON", "PATCH_TOKENS",
           "best_partial", "edit_arguments", "edit_hunks", "framing", "hypothesis_of", "num_predict", "plan_budget",
           "same_hypothesis", "select"]
