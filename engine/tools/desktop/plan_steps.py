"""
DESK-11: the step format of the streaming desktop planner, and its incremental reader. Pure: no I/O, no desktop, no
model. Imported only by plan_run.py / plan_turn.py while desktop_agent.streaming_planner is on; never at start-up.

The chat model writes its plan INSIDE its reply, in one fenced block, one typed step per line (no tool schema grows:
the five desktop tools stay as they are). Each line is a step as soon as its newline arrives, so CarlEgid validates and
runs it while the model is still writing the next one:

    ```desk
    click "Nuovo messaggio"
    type "mario@example.org" into "A"
    click "Invia" -> "Messaggio inviato"
    expect "Inviati (1)"
    done
    ```

  click "Label" [in "Window"]      the element so named (accessibility), found again right before the input
  click X Y                        a pixel (double_click, right_click: the same shapes)
  type "text" [into "Label"]       at the focus, or into the field so named
  key ctrl+s                       one key combination
  open https://... | /a/path       a web address, a folder or a file in its default program
  wait "Label" [seconds]           until it is shown (at most MAX_WAIT_S)
  expect "Label" [= "text"]        the final state the task should leave: CarlEgid checks it, never the model
  done                             the planner's claim that the task is complete (it counts only with evidence)
  ... -> "text"                    after an acting step: the visible change it should bring (measured, and the
                                   evidence a send-like step is checked against)

A line that does not parse is a BadStep (the plan stops there: re-plan); lines outside the fence are the model's
words and are never steps.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

FENCES = ("```desk", "```desktop")
CLOSE = "```"
ACTING = ("click", "double_click", "right_click", "type", "key", "open")
VERBS = ACTING + ("wait", "expect", "done")
MAX_TEXT = 2000
MAX_LABEL = 200
MAX_WAIT_S = 15.0
MAX_LINE = 2400
MAX_STEPS = 40                             # steps in one plan at most: the rest is never run
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|->|=|[^\s"=]+')
KEYS = re.compile(r"^[A-Za-z0-9_]+(\+[A-Za-z0-9_]+)*$")


class BadStep(ValueError):
    """A line of the plan that is not one step: the plan stops there."""


@dataclass(frozen=True)
class Step:
    index: int                             # its place in the plan (0-based)
    verb: str                              # one of VERBS
    label: str = ""                        # the element's name (click, type into, wait, expect)
    window: str = ""                       # click ... in "Window"
    x: int | None = None
    y: int | None = None
    text: str = ""                         # type: the text; expect: the value it should hold
    keys: str = ""
    target: str = ""                       # open: the address or the path
    seconds: float = 0.0                   # wait
    consequence: str = ""                  # -> "text": the visible change it should bring
    line: str = ""                         # the line as written (journal: never the typed text)

    @property
    def acting(self) -> bool:
        return self.verb in ACTING

    def words(self) -> str:
        """What the step is, in a few words (the typed text never: it may be private)."""
        if self.verb in ("click", "double_click", "right_click"):
            where = f"\"{self.label}\"" if self.label else f"({self.x}, {self.y})"
            return f"{self.verb.replace('_', ' ')} {where}"
        if self.verb == "type":
            return f"type {len(self.text)} characters" + (f" into \"{self.label}\"" if self.label else "")
        if self.verb == "key":
            return f"key {self.keys}"
        if self.verb == "open":
            return f"open {self.target[:120]}"
        if self.verb in ("wait", "expect"):
            return f"{self.verb} \"{self.label}\"" + (f" = \"{self.text[:60]}\"" if self.text else "")
        return self.verb


def _string(token: str, what: str, limit: int) -> str:
    if not (token.startswith('"') and token.endswith('"') and len(token) >= 2):
        raise BadStep(f"{what} must be written in double quotes")
    try:
        value = json.loads(token)
    except ValueError:
        raise BadStep(f"{what}: a string that does not parse") from None
    value = " ".join(str(value).split()) if what != "the text" else str(value)
    if not value.strip():
        raise BadStep(f"{what} is empty")
    if len(value) > limit:
        raise BadStep(f"{what} is longer than {limit} characters")
    return value


def _tail(tokens: list[str]) -> tuple[list[str], str]:
    """Splits off a trailing -> "consequence"."""
    if "->" not in tokens:
        return tokens, ""
    at = tokens.index("->")
    rest = tokens[at + 1:]
    if len(rest) != 1:
        raise BadStep("-> takes one quoted text: the change the step should show")
    return tokens[:at], _string(rest[0], "the expected change", MAX_LABEL)


def _int(token: str) -> int:
    try:
        value = int(token)
    except ValueError:
        raise BadStep(f"{token!r} is not a pixel coordinate") from None
    if not 0 <= value <= 100000:
        raise BadStep(f"{token!r} is not a pixel coordinate")
    return value


def _click(verb: str, args: list[str], index: int, consequence: str, line: str) -> Step:
    if len(args) == 2 and not args[0].startswith('"'):
        return Step(index, verb, x=_int(args[0]), y=_int(args[1]), consequence=consequence, line=line)
    if len(args) in (1, 3) and args[0].startswith('"'):
        window = ""
        if len(args) == 3:
            if args[1].lower() != "in":
                raise BadStep(f"{verb} \"Label\" in \"Window\"")
            window = _string(args[2], "the window", MAX_LABEL)
        return Step(index, verb, label=_string(args[0], "the label", MAX_LABEL), window=window,
                    consequence=consequence, line=line)
    raise BadStep(f"{verb} \"Label\" [in \"Window\"] or {verb} X Y")


def parse_line(line: str, index: int = 0) -> Step:
    """One line of the block -> one Step (BadStep when it is not one)."""
    raw = line.strip()
    raw = re.sub(r"^(?:[-*•]\s+|\d{1,2}[.)]\s+)", "", raw)          # "- click ..." / "1. click ..."
    if len(raw) > MAX_LINE:
        raise BadStep("the line is too long")
    tokens = TOKEN.findall(raw)
    if not tokens:
        raise BadStep("an empty step")
    verb = tokens[0].lower().replace("-", "_")
    verb = {"doubleclick": "double_click", "rightclick": "right_click", "press": "key"}.get(verb, verb)
    if verb not in VERBS:
        raise BadStep(f"unknown step {tokens[0]!r}: one of {', '.join(VERBS)}")
    args, consequence = _tail(tokens[1:])
    if consequence and verb not in ACTING:
        raise BadStep(f"-> follows an acting step only, not {verb}")
    shown = raw if verb != "type" else re.sub(r'^(\S+\s+)"(?:[^"\\]|\\.)*"', r'\1"…"', raw)   # never the text
    if verb in ("click", "double_click", "right_click"):
        return _click(verb, args, index, consequence, shown)
    if verb == "type":
        if len(args) not in (1, 3) or (len(args) == 3 and args[1].lower() != "into"):
            raise BadStep("type \"text\" [into \"Label\"]")
        label = _string(args[2], "the label", MAX_LABEL) if len(args) == 3 else ""
        return Step(index, verb, label=label, text=_string(args[0], "the text", MAX_TEXT), consequence=consequence,
                    line=shown)
    if verb == "key":
        if len(args) != 1 or not KEYS.match(args[0]):
            raise BadStep("key takes one combination, e.g. key ctrl+s")
        return Step(index, verb, keys=args[0], consequence=consequence, line=shown)
    if verb == "open":
        rest = re.sub(r'\s*->\s*"(?:[^"\\]|\\.)*"\s*$', "", raw.split(None, 1)[1] if " " in raw else "").strip()
        if not rest or (not rest.startswith('"') and " " in rest):
            raise BadStep("open takes one address or path")
        target = _string(rest, "the address or path", MAX_TEXT) if rest.startswith('"') else rest
        if not (target.startswith(("http://", "https://", "/", "~"))):
            raise BadStep("open takes an http(s) address or an absolute path")
        return Step(index, verb, target=target, consequence=consequence, line=shown)
    if verb == "wait":
        if len(args) not in (1, 2):
            raise BadStep("wait \"Label\" [seconds]")
        seconds = 5.0
        if len(args) == 2:
            try:
                seconds = float(args[1])
            except ValueError:
                raise BadStep("wait \"Label\" [seconds]") from None
        return Step(index, verb, label=_string(args[0], "the label", MAX_LABEL),
                    seconds=min(MAX_WAIT_S, max(0.1, seconds)), line=shown)
    if verb == "expect":
        if len(args) == 1:
            return Step(index, verb, label=_string(args[0], "the label", MAX_LABEL), line=shown)
        if len(args) == 3 and args[1] == "=":
            return Step(index, verb, label=_string(args[0], "the label", MAX_LABEL),
                        text=_string(args[2], "the value", MAX_LABEL), line=shown)
        raise BadStep("expect \"Label\" [= \"text\"]")
    if args:
        raise BadStep("done takes nothing after it")
    return Step(index, "done", line=shown)


class LineReader:
    """The model's streamed text -> the complete lines of its ```desk block, as soon as each newline arrives."""

    def __init__(self):
        self.buffer = ""
        self.inside = False
        self.opened = False                # a block was opened in this reply
        self.closed = False                # ... and closed: anything after it is the model's words
        self.count = 0

    def feed(self, text: str) -> list[str]:
        self.buffer += text
        lines = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            kept = self._line(line)
            if kept is not None:
                lines.append(kept)
        if len(self.buffer) > MAX_LINE * 2:                 # a runaway line: kept short, it will not parse
            self.buffer = self.buffer[:MAX_LINE * 2]
        return lines

    def end(self, complete: bool) -> list[str]:
        """The stream ended: its last line counts only when the reply ended normally (not cut by a length limit)."""
        rest, self.buffer = self.buffer, ""
        if not complete or not rest.strip():
            return []
        kept = self._line(rest)
        return [kept] if kept is not None else []

    def _line(self, line: str) -> str | None:
        stripped = line.strip()
        if not self.inside:
            if not self.closed and stripped.lower() in FENCES:
                self.inside = self.opened = True
            return None
        if stripped.startswith(CLOSE):
            self.inside, self.closed = False, True
            return None
        if not stripped or stripped.startswith("#"):
            return None
        self.count += 1
        return stripped


__all__ = ["ACTING", "BadStep", "LineReader", "MAX_STEPS", "Step", "VERBS", "parse_line"]
