"""
Switch screens (owner 2026-12-11): instead of one long A/B per switch, a targeted probe (the case that should
trigger the switch) and a control (a case that must not change), both run with the switch off and on, on the
smallest local model the feature is meant for. Pure: the shapes, the scoring, the pre-registered decision rule and
the plan of staging copies. screen_runner.py runs them; screens_chat / screens_code / screens_engine / screens_media
hold the screens of each group.

THE DECISION RULE (pre-registered 2026-12-11, before any run; decide() below measures, trial_rule.py decides: OFF-Q,
the one rule of every wrapper, quality first -- no loss = every control not worse and no error, gain = the probe):
  adopt         the probe's own check is BETTER on than off, AND every control is NOT WORSE on than off, AND no
                run of the switch (probe or control, either arm) ended in an error
  keep_off      otherwise (no gain, a worse control, an error)
  not_measured  only when the screen could not run, with why (a copy that did not start, a missing sample, a judge
                that failed its calibration, the trial stopped before it)
  better / not worse: a yes / no check (regex, language, tool, event, judge) is better when it holds on and not off,
  not worse when it does not go from holding to failing; a measured metric is better when it moves in its good
  direction by at least the check's margin (10 % unless the screen says otherwise), not worse when it moves the
  wrong way by less than the margin.
  Joint copies (the coding groups: one run per arm cannot be split per switch): every switch of the copy gets the
  copy's verdict, its reason names the others ("screened together with ...").
Each screen is one run per arm: a screen shows a direction, never a claim for docs/CLAIMS.md.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import trial_rule

DEFAULT_MARGIN = 0.10
METRIC_DIRECTION = {"seconds": -1, "prompt_tokens": -1, "words": -1, "code_lines": +1, "lines": +1,
                    "passed": +1, "outcome_rank": +1, "resolved_time": +1, "tok_s": +1, "ratio": -1,
                    "vram_mb": -1, "box_hit": +1, "speakers": +1}
BOOLEAN = ("absent", "present", "language", "max_words", "tool", "no_tool", "event", "judge", "today", "memory",
           "verify", "all", "any", "status")
WEEKDAYS_IT = ("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
WEEKDAYS_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_STOP = {"it": {"il", "lo", "la", "di", "che", "e", "un", "una", "per", "non", "sono", "è", "con", "del", "della",
                "ho", "mi", "ti", "anche", "come", "questo", "più", "ma", "nel", "alla", "gli", "le", "dei"},
         "en": {"the", "and", "is", "of", "to", "a", "in", "that", "it", "you", "for", "with", "this", "are", "on",
                "be", "as", "not", "but", "have", "i", "my", "your", "can", "was", "or", "an", "at"}}


@dataclass(frozen=True)
class Check:
    """What a run is scored on. kind in BOOLEAN (1 / 0) or "metric" (a number of the run, METRIC_DIRECTION)."""
    kind: str
    arg: Any = None
    margin: float = DEFAULT_MARGIN

    def describe(self) -> str:
        if self.kind in ("all", "any"):
            return f" {self.kind.upper()} ".join(part.describe() for part in self.arg)
        return f"{self.kind}({self.arg})" if self.arg is not None else self.kind


@dataclass(frozen=True)
class Probe:
    """One run: earlier turns of the same chat (setup), then the message, scored by the check."""
    message: str
    check: Check
    setup: tuple[str, ...] = ()
    fields: tuple[tuple[str, Any], ...] = ()     # extra /api/chat body fields of the probe turn
    memories: tuple[tuple[str, str, str], ...] = ()   # (name, description, content) saved before the chat
    folder: tuple[tuple[str, str], ...] = ()     # a scratch code folder for the chat: (path, text)
    upload: str = ""                             # a sample made by screen_samples.py (--prepare)
    task: str = ""                               # code group: a coding-bench micro task (run_coding_bench.py)
    scenario: str = ""                           # code group: the bench's --scenario (delegation)
    cold: bool = False                           # the chat's model evicted before the probe (another model loaded)
    language: str = "it"
    history: tuple[tuple[str, str], ...] = ()    # an earlier chat imported before the setup (screen_triggers.py)
    prime: str = ""                              # a synthetic trigger of screen_triggers.py (side_steps, backend,
                                                 # race, boxes, record, yarn)

    @property
    def key(self) -> str:
        """The same probe run twice in one copy is run once (the code group's shared tasks)."""
        return json.dumps([self.message, self.setup, self.fields, self.memories, self.folder, self.upload, self.task,
                           self.scenario, self.cold] + ([self.history, self.prime] if self.history or self.prime else []),
                          sort_keys=True, default=str)


@dataclass(frozen=True)
class Screen:
    switch: str
    on: str                                      # the value of the on arm ("true", "auto", "caveat"...)
    probe: Probe
    copy: str                                    # the staging copy of the on arm (screens_*.COPIES)
    controls: tuple[Probe, ...] = ()             # () = the group's shared controls
    off_copy: str = "off"                        # the off arm: the baseline, or the copy of the prerequisites
    requires: tuple[str, ...] = ()               # "key=value" on in BOTH arms (a dependent switch)
    family: str = ""                             # switches of one family never share an on copy
    fields_arm: bool = False                     # the arms differ by request fields (probe.fields), same copy
    off_fields: tuple[tuple[str, Any], ...] = ()
    note: str = ""
    trigger: Check | None = None                 # not 1 on the trigger_arm's run: the trigger was not reached
    trigger_arm: str = "on"                      # "off": the case the switch corrects must show in the off run


@dataclass(frozen=True)
class NotTrialled:
    """A switch of the group that the screens do not run, and why (a deployer's choice, retired, a trigger a short
    screen cannot produce): written as not_measured, the reason says which."""
    switch: str
    kind: str                                    # deployer | retired | cannot_trigger | elsewhere
    why: str


@dataclass
class CopyPlan:
    name: str
    settings: list[str] = field(default_factory=list)       # "key=value" for staging.py --set
    runs: list[tuple[Screen, str]] = field(default_factory=list)   # (screen, "on" | "off")
    joint: bool = False


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

def language_of(text: str) -> str:
    """'it' | 'en' | '' from stopwords (enough to tell an Italian answer from an English one)."""
    words = re.findall(r"[a-zàèéìòù']+", text.lower())
    counts = {code: sum(1 for word in words if word in stop) for code, stop in _STOP.items()}
    best = max(counts, key=counts.get)
    return best if counts[best] >= 2 and counts[best] > 1.3 * min(counts.values()) else ""


def code_lines(text: str) -> int:
    return sum(len(block.strip().splitlines()) for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S))


def today_names(day: date | None = None) -> tuple[str, str]:
    day = day or date.today()
    return WEEKDAYS_IT[day.weekday()], WEEKDAYS_EN[day.weekday()]


def score(check: Check, run: dict) -> float | None:
    """1 / 0 for a yes / no check, the number for a metric, None when the run has no such value."""
    text = str(run.get("text") or "")
    kind, arg = check.kind, check.arg
    if kind in ("all", "any"):
        parts = [score(part, run) for part in arg]
        if any(part is None for part in parts):
            return None
        return float(min(parts) if kind == "all" else max(parts))
    if kind == "metric":
        if arg == "words":
            return float(len(text.split()))
        if arg == "code_lines":
            return float(code_lines(text))
        if arg == "lines":
            return float(len([line for line in text.splitlines() if line.strip()]))
        value = run.get(arg)
        return None if value is None else float(value)
    if kind == "absent":
        return 0.0 if re.search(arg, text, re.I | re.M) else 1.0
    if kind == "present":
        return 1.0 if re.search(arg, text, re.I | re.M) else 0.0
    if kind == "language":
        return 1.0 if language_of(text) == arg else 0.0
    if kind == "max_words":
        return 1.0 if len(text.split()) <= int(arg) else 0.0
    if kind == "tool":
        return 1.0 if arg in (run.get("tools") or []) else 0.0
    if kind == "no_tool":
        return 0.0 if arg in (run.get("tools") or []) else 1.0
    if kind == "status":
        return 1.0 if any(re.search(arg, item, re.I) for item in run.get("statuses") or []) else 0.0
    if kind == "event":
        return 1.0 if any(item in (run.get("events") or []) for item in str(arg).split("|")) else 0.0
    if kind == "today":
        return 1.0 if any(name in text.lower() for name in today_names()) else 0.0
    if kind == "memory":
        return 1.0 if re.search(arg, str(run.get("memories") or ""), re.I) else 0.0
    if kind == "verify":
        verified = run.get("verified")
        return None if verified is None else float(bool(verified))
    if kind == "judge":
        found = (run.get("judge") or {}).get(arg)
        return None if found is None else float(bool(found))
    raise ValueError(f"unknown check kind {kind!r}")


def _direction(check: Check) -> int:
    return METRIC_DIRECTION.get(str(check.arg), +1) if check.kind == "metric" else +1


RESOLVED = 1e6                                   # resolved_time = passed x RESOLVED - seconds (the coding screens)


def resolved_time(passed: bool, seconds: float) -> float:
    return (RESOLVED if passed else 0.0) - float(seconds)


def _split(value: float) -> tuple[bool, float]:
    passed = value > RESOLVED / 2
    return passed, (RESOLVED if passed else 0.0) - value


def better(check: Check, off: float | None, on: float | None) -> bool:
    if off is None or on is None:
        return False
    if check.kind == "metric" and check.arg == "resolved_time":     # resolved where off was not, or as resolved
        (p_off, s_off), (p_on, s_on) = _split(off), _split(on)       # and faster by the margin
        return (p_on and not p_off) or (p_on and p_off and s_on <= (1 - check.margin) * s_off)
    if check.kind != "metric":
        return on > off
    gain = (on - off) * _direction(check)
    return gain > 0 and gain >= check.margin * max(abs(off), 1e-9)


def not_worse(check: Check, off: float | None, on: float | None) -> bool:
    if off is None or on is None:
        return False
    if check.kind == "metric" and check.arg == "resolved_time":     # never unresolved where off resolved; as
        (p_off, s_off), (p_on, s_on) = _split(off), _split(on)       # resolved, at most 2.5 margins slower
        return (p_on or not p_off) and not (p_on and p_off and s_on > (1 + 2.5 * check.margin) * s_off)
    if check.kind != "metric":
        return on >= off
    loss = (off - on) * _direction(check)
    return loss <= check.margin * max(abs(off), 1e-9)


# --------------------------------------------------------------------------- #
# The decision (the pre-registered rule of the module's text)
# --------------------------------------------------------------------------- #

def decide(check: Check, probe_off: dict | None, probe_on: dict | None,
           controls: list[tuple[Check, dict | None, dict | None]]) -> tuple[str, str]:
    """(verdict, plain-words reason) for one switch from its runs (run dicts: text, error, metrics...)."""
    runs = [probe_off, probe_on] + [run for _, off, on in controls for run in (off, on)]
    if probe_off is None or probe_on is None or any(run is None for run in runs):
        return "not_measured", "a run of its probe or control is missing (the screen stopped before it)"
    errors = [str(run.get("error")) for run in runs if run.get("error")]
    if errors:
        return trial_rule.decide(no_loss=False, figure=f"an error in its runs: {errors[0][:160]}")
    off, on = score(check, probe_off), score(check, probe_on)
    if off is None or on is None:
        return "not_measured", f"its probe check {check.describe()} could not be scored (no value in the run)"
    worse = []
    for control_check, control_off, control_on in controls:
        c_off, c_on = score(control_check, control_off), score(control_check, control_on)
        if not not_worse(control_check, c_off, c_on):
            worse.append(f"{control_check.describe()} {c_off} -> {c_on}")
    gain = better(check, off, on)
    why = [f"probe {check.describe()}: off {off:g}, on {on:g} ({'better' if gain else 'no gain'})"]
    why += [f"control worse: {item}" for item in worse] or ["controls not worse"]
    return trial_rule.decide(no_loss=not worse, gain=gain, figure="; ".join(why))


def joint(decisions: list[tuple[str, str]]) -> tuple[str, str]:
    """A joint copy's verdict: adopt only when no run of the copy shows a loss or an error and one shows a gain."""
    if any(verdict == "not_measured" for verdict, _ in decisions):
        return "not_measured", next(reason for verdict, reason in decisions if verdict == "not_measured")
    losses = [reason for verdict, reason in decisions if "control worse" in reason or "an error" in reason]
    gains = [reason for verdict, reason in decisions if verdict == trial_rule.ADOPT]
    cited = losses[0] if losses else gains[0] if gains else decisions[0][1] if decisions else "no run"
    return trial_rule.decide(no_loss=not losses, gain=bool(gains) if decisions else None,
                             figure=f"joint copy: {trial_rule.figure_of(cited)}")


# --------------------------------------------------------------------------- #
# The staging copies of a group
# --------------------------------------------------------------------------- #

def plan_copies(screens: tuple[Screen, ...], base: tuple[str, ...] = (), joint_copies: tuple[str, ...] = ()) \
        -> list[CopyPlan]:
    """The copies in order: "off" (the baseline: `base` settings only) first, then each on copy with its switches'
    on values and their prerequisites. Every screen gets an "on" run in its copy and an "off" run in its off copy
    (the baseline, the prerequisites' copy, or its own copy with the off request fields)."""
    copies: dict[str, CopyPlan] = {"off": CopyPlan("off", list(base))}
    for screen in screens:
        if screen.fields_arm:
            continue
        plan = copies.setdefault(screen.copy, CopyPlan(screen.copy, list(base), joint=screen.copy in joint_copies))
        for item in (*screen.requires, f"{screen.switch}={screen.on}"):
            if item not in plan.settings:
                plan.settings.append(item)
    for screen in screens:
        if screen.fields_arm:
            copies.setdefault(screen.copy, CopyPlan(screen.copy, list(base), joint=screen.copy in joint_copies))
            copies[screen.copy].runs += [(screen, "off"), (screen, "on")]
            continue
        copies[screen.copy].runs.append((screen, "on"))
        # an off copy of its own (not the baseline, no switch on in it): the base and the prerequisites only
        own = [item for item in screen.requires if screen.off_copy != "off"]
        plan = copies.setdefault(screen.off_copy, CopyPlan(screen.off_copy, list(base)))
        plan.settings += [item for item in own if item not in plan.settings and screen.off_copy not in
                          {other.copy for other in screens}]
        plan.runs.append((screen, "off"))
    return list(copies.values())


def conflicts(screens: tuple[Screen, ...]) -> list[str]:
    """Problems of a group's plan (a test checks there are none): two switches of a family in one copy, a dependent
    whose off copy lacks its prerequisite or has it on itself, an unknown verdict field."""
    found = []
    seen: dict[tuple[str, str], str] = {}
    copies = {plan.name: plan for plan in plan_copies(screens)}
    for screen in screens:
        if screen.family:
            other = seen.setdefault((screen.copy, screen.family), screen.switch)
            if other != screen.switch:
                found.append(f"{screen.switch} and {other} share copy {screen.copy} (family {screen.family})")
        if screen.requires and not screen.fields_arm:
            off = copies.get(screen.off_copy)
            if off is None or not all(item in off.settings for item in screen.requires):
                found.append(f"{screen.switch}: its off copy {screen.off_copy} lacks {screen.requires}")
            elif any(item.startswith(screen.switch + "=") for item in off.settings):
                found.append(f"{screen.switch}: on in its own off copy {screen.off_copy}")
    return found
