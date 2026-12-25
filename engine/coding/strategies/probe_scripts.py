"""
Print-only debug scripts ("probes") of a coding turn: the nudge after a run of them (agent.probe_nudge), the cap that
refuses the next one (agent.probe_cap), and the rule that a probe is never progress.

agent.probe_cap_strict: only a change to a file ends a run (a test run with no change adds nothing), a `python -c` or
`node -e` command counts in shell_session too (in run_shell it always does), and reaching the cap adds a note BEFORE the next generation, so no refused script
is written first.

A probe is run_python / python_session code that mostly prints values: the model explores by writing code instead of
reading the code and running the tests. In the benchmark traces (scripts/bench/waste_report.py, full-v2-20261007) 60 of the
67 run_python calls were probes and took 25% of all the generated tokens: on a local model writing a 400-token
script costs far more than reading a file or running a test; one task wrote 11 probes (593 s) after it had already
stated the right cause, and never edited. Three measures, counted on the same run of probes (a run ends with an edit
or a run_tests):
  - nudge   after PROBE_LIMIT probes, one note (once per run) points the model back to the tests and the code;
  - cap     after agent.probe_cap probes the next probe is NOT RUN: its result is the refusal below, until an edit
            or a run_tests happens (0 = no cap);
  - progress  a probe never counts as the step's progress (engine/agents/loop/progress.py decides progress from new
            successful calls; the loop undoes that credit for a probe), so a probing loop reaches the stuck checks.
The detection is shared with scripts/bench/waste_report.py, so the report and the loop count the same thing.

Drafts (agent.probe_drafts, auto = small models; night trial 2026-12-20, docs/research/2026-12-21-ca0-new3arm-
forensics.md): a script that DEFINES a function or class named after one the request names (`moving_median_heap`,
`moving_median_bisect` for "sensors.stats.moving_median") is the change written in a scratch script instead of the file.
They print little, so the print rule above never saw them: on v2/16 qwen3.5:9b wrote eight such drafts in a row
(6,274 tokens, ~180 s of generation and ~110 s of their runs) and never edited sensors/stats.py. With the setting on a
draft counts as a probe of the same run (nudge, closing note, cap). A script that only calls the project's function (a
benchmark, a check) is not a draft.

New target (agent.probe_cap_new_target, off): the cap is there against exploring the same code again and again, but on
v2/03 it also refused, in 2 of the 4 runs where it acted, the first script on the function that held the cause. With the
setting on, a script past the cap still runs when it uses a project name (imported from the project) that no script of
the turn used before, up to twice the cap.
"""

from __future__ import annotations

import ast
import re
import sys

PRINT_RE = re.compile(r"^\s*print\s*\(", re.MULTILINE)
DEBUG_PRINT_SHARE = 0.25          # share of the non-blank, non-comment lines that are print() calls
DEBUG_MIN_PRINTS = 3
# v2 task 02: `python -c` through run_shell never met the cap (13 shell python calls)
INLINE_SCRIPT = re.compile(r"(?:^|[\s;&|(/])(?:python[\d.]*|node)\s+-[ce]\b")
SCRIPT_TOOLS = frozenset({"run_python", "python_session"})
RESET_TOOLS = frozenset({"run_tests"})   # besides a change to a file, a test run ends the run of probes
PROBE_LIMIT = 2
PROBE_CAP = 3                     # default of agent.probe_cap
NUDGE_NOTE = ("[{count} debugging scripts in a row, no change to the code in between. Writing a script costs much "
              "more time than reading code: read the functions involved with read_file, run the failing test with "
              "run_tests (its failure shows the values), then edit the code. Write another script only if it computes "
              "something no test or read can show.]")
REFUSAL_NOTE = ("NOT RUN: {count} debugging scripts already ran with no edit and no test run in between, the limit of "
                "this turn. Writing a script costs much more time than reading code: read the functions involved with "
                "read_file, run the failing test with run_tests (its failure shows the values), then edit the code. "
                "Scripts run again after an edit or a run_tests.")


STRICT_REFUSAL_NOTE = ("NOT RUN: {count} debugging scripts already ran with no edit in between, the limit of this turn. "
                       "Read the functions involved with read_file, then edit the code. Scripts run again after an edit.")
CLOSED_NOTE = ("[{count} debugging scripts with no edit: scripts are closed until you change a file. Do not write another "
               "one: read the code involved with read_file, then edit it.]")
NEW_TARGET_NOTE = ("[{count} debugging scripts with no edit: until you change a file, a script runs only if it checks a "
                   "function of the project that no script has checked yet. Read the code involved with read_file, then "
                   "edit it.]")
SHELL_TOOLS = frozenset({"run_shell", "shell_session"})
DEFINED_NAME = re.compile(r"^[ \t]*(?:async[ \t]+)?(?:def|class)[ \t]+([A-Za-z_]\w*)", re.MULTILINE)
CODE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
MIN_NAME = 5                      # shorter request words are not taken for code names


def request_names(text: str) -> frozenset[str]:
    """The code names of a request: snake_case or camelCase words (`find_duplicates`, formatMoney), the last part of a
    dotted path (sensors.stats.moving_median -> moving_median); plain words are left out."""
    names = set()
    for word in CODE_NAME.findall(text or ""):
        if len(word) < MIN_NAME:
            continue
        inner = word.strip("_")
        if "_" in inner or any(ch.isupper() for ch in inner[1:]) and any(ch.islower() for ch in inner):
            names.add(word)
    return frozenset(names)


def is_draft(code: str, targets: frozenset[str] | set[str]) -> bool:
    """Code that defines a function / class named after one of the request's (the name itself or name_variant)."""
    if not targets:
        return False
    for name in DEFINED_NAME.findall(code or ""):
        if any(name == target or name.startswith(target + "_") for target in targets):
            return True
    return False


def project_names(code: str) -> frozenset[str]:
    """The names a script takes from modules outside the standard library: `from shop.models import Item` -> Item, and
    `import shop.models as m; m.make()` -> make. Empty for code that does not parse."""
    try:
        tree = ast.parse(code or "")
    except (SyntaxError, ValueError, RecursionError):
        return frozenset()
    names: set[str] = set()
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and not _standard(node.module or ""):
            names.update(alias.name for alias in node.names if alias.name != "*")
            modules.update(alias.asname or alias.name for alias in node.names)      # `from shop import models`
        elif isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name for alias in node.names if not _standard(alias.name))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and ast.unparse(node.value) in modules:
            names.add(node.attr)
    return frozenset(names)


def _standard(module: str) -> bool:
    return module.split(".")[0] in sys.stdlib_module_names


def is_debug_script(code: str) -> bool:
    """Code that mostly prints: an exploration probe, not a change or a real computation."""
    lines = [line for line in (code or "").splitlines() if line.strip() and not line.strip().startswith("#")]
    prints = len(PRINT_RE.findall(code or ""))
    return bool(lines) and prints >= DEBUG_MIN_PRINTS and prints / len(lines) >= DEBUG_PRINT_SHARE


def enabled(settings, lean: bool = False) -> bool:
    """agent.probe_nudge: on | off | auto (auto = lean harness turns only); the model's override of the turn wins."""
    from engine.agents.strategy.strategy_overrides import agent_of

    value = getattr(agent_of(settings), "probe_nudge", "on")
    mode = "off" if value is False else "on" if value is True else str(value or "on").strip().lower()
    return mode == "on" or (mode == "auto" and lean)


def cap_of(settings) -> int:
    """agent.probe_cap: probes of one run before the next is refused (0 = no cap); the model's override wins."""
    from engine.agents.strategy.strategy_overrides import agent_of

    try:
        return max(0, int(getattr(agent_of(settings), "probe_cap", PROBE_CAP) or 0))
    except (TypeError, ValueError):
        return PROBE_CAP


def counter_for(settings, lean: bool = False) -> "ProbeCounter | None":
    """The probe counter of a coding turn (nudge and cap from the settings); None when both are off."""
    nudge, cap = enabled(settings, lean), cap_of(settings)
    from engine.agents.strategy.strategy_overrides import agent_of

    strict = bool(getattr(agent_of(settings), "probe_cap_strict", False))
    if not (nudge or cap):
        return None
    counter = ProbeCounter(limit=PROBE_LIMIT if nudge else 0, cap=cap, strict=strict,
                           new_target=bool(getattr(agent_of(settings), "probe_cap_new_target", False)))
    counter.drafts_setting = agent_of(settings)
    return counter


class ProbeCounter:
    """Probes since the last edit or test run; tells when the nudge is due (once per run) and when a probe is refused."""

    def __init__(self, limit: int = PROBE_LIMIT, cap: int = 0, strict: bool = False, new_target: bool = False):
        self.limit = limit                # probes of a run before the nudge (0 = no nudge)
        self.cap = cap                    # probes of a run before the next one is refused (0 = no cap)
        self.strict = strict              # agent.probe_cap_strict
        self.new_target = new_target      # agent.probe_cap_new_target
        self.examined: set[str] = set()   # the project names the turn's scripts used (new_target only)
        self.run = 0
        self.nudged = False
        self.closed = False               # the note of a reached cap was given in this run
        self.nudges = 0
        self.refusals = 0
        self.targets: frozenset[str] = frozenset()   # the request's code names when drafts count (agent.probe_drafts)
        self.drafts_setting = None        # the agent settings, read once with the turn's model (counter_for)

    def is_probe(self, name: str, arguments: dict) -> bool:
        if name == "run_shell" or (self.strict and name in SHELL_TOOLS):
            return bool(INLINE_SCRIPT.search(str((arguments or {}).get("command") or "")))
        code = str((arguments or {}).get("code") or "")
        return name in SCRIPT_TOOLS and (is_debug_script(code) or is_draft(code, self.targets))

    def _read_targets(self, loop) -> None:
        """Once per turn, with the turn's model: the request's code names when agent.probe_drafts is on for it."""
        settings, self.drafts_setting = self.drafts_setting, None
        if settings is None:
            return
        try:
            from engine.llm.catalogue.model_profile import on_for_size
            if on_for_size(settings, "probe_drafts", getattr(getattr(loop, "_config", None), "model", None)):
                self.targets = request_names(str(getattr(loop, "_request_text", "") or ""))
        except Exception:                 # a help: the print rule alone, as before
            self.targets = frozenset()

    def refusal(self, name: str, arguments: dict) -> str:
        """Before a call runs: the refusal of a probe beyond the cap ("" = the call may run)."""
        if not self.cap or self.run < self.cap or not self.is_probe(name, arguments):
            return ""
        if self._examines_new(arguments):
            return ""
        self.refusals += 1
        return (STRICT_REFUSAL_NOTE if self.strict else REFUSAL_NOTE).format(count=self.run)

    def _examines_new(self, arguments: dict) -> bool:
        """agent.probe_cap_new_target: a script on a project name no script used yet, up to twice the cap."""
        if not self.new_target or self.run >= 2 * self.cap:
            return False
        return bool(project_names(str((arguments or {}).get("code") or "")) - self.examined)

    def observe(self, name: str, arguments: dict, changed: bool) -> str:
        """Records one finished tool call (changed: it changed a file); returns the note to add ("" = none)."""
        if self.new_target and name in SCRIPT_TOOLS:
            self.examined |= project_names(str((arguments or {}).get("code") or ""))
        if changed or (name in RESET_TOOLS and not self.strict):
            self.run, self.nudged, self.closed = 0, False, False
            return ""
        if not self.is_probe(name, arguments):
            return ""
        self.run += 1
        if self.strict and self.cap and self.run >= self.cap and not self.closed:
            self.closed = True
            return (NEW_TARGET_NOTE if self.new_target else CLOSED_NOTE).format(count=self.run)
        if not self.limit or self.run < self.limit or self.nudged or self.closed:
            return ""
        self.nudged = True
        self.nudges += 1
        return NUDGE_NOTE.format(count=self.run)

    # Glue for the agent loop (engine/agents/loop/tools.py)

    def refuse(self, loop, call: dict) -> str:
        """The refusal of this call under the cap ("" = it runs), recorded in the turn trace."""
        self._read_targets(loop)
        text = self.refusal(call["name"], call.get("arguments") or {})
        if text:
            loop._trace.event("probe_cap", f"probe refused: {self.run} debug scripts without an edit or a test run",
                              problem=False)
        return text

    def after_call(self, loop, call: dict, edited: bool, progress_before: bool) -> None:
        """
        After one call ran: a probe gives the step back the progress it had before the call (a probe is never
        progress), the run is updated and the nudge note added when due.
        """
        self._read_targets(loop)
        arguments = call.get("arguments") or {}
        if self.is_probe(call["name"], arguments):
            loop._step_progress = progress_before
        note = self.observe(call["name"], arguments, edited)
        if note:
            loop.add_note(note)
            loop._trace.event("probe_nudge", f"{self.run} debug scripts in a row", problem=False)
