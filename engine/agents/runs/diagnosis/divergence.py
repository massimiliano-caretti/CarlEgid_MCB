"""
The boring comparisons of a diagnosis, done by code (no model): each finding is one line with its evidence.

  asked_vs_told()   what the request names (a length, a resolution, a frame rate; multilingual user-input data: it,
                    en, fr, es, pt, de, ru, zh, ja) against what each call was told: a different value, or the property
                    left out so the tool's default was used; and against the measured length of the files it made
  refusals()        a failed or denied call, and the later call of the same tool that succeeded with what changed
                    ("seconds: 30 -> 10"), or "not fixed"
  degradations()    lines of the tool results, the log and the notes that say something was lowered, cut short, not
                    loaded / missing, replaced by a fallback, refused, not looked at (the engine writes them in
                    English)
  checks()          the visual check's verdicts (SG-1), receipts of the effects (SG-2: any event named receipt / effect,
                    nothing when absent), a cut or overfull model call, the loop's problem events, errors, a turn that
                    did not finish
findings(turn, facts, log, tool_lookup) runs them all, in that order, bounded.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from engine.agents.loop.media_duration import asked_seconds
from engine.agents.runs.diagnosis.turn_record import FINISHED, Call, Turn

MAX_FINDINGS = 16
MAX_PER_KIND = 3
LINE_CHARS = 220


@dataclass(frozen=True)
class Finding:
    kind: str
    text: str

    def line(self) -> str:
        return f"- {self.kind}: {self.text}"


# ---------------------------------------------------------------- asked vs told

_N = r"(\d+(?:[.,]\d+)?)"
SECONDS_WORDS = re.compile(rf"{_N}\s*(?:secondes?|segundos?|sekunden?|секунд\w*|秒)", re.IGNORECASE)
MINUTES_WORDS = re.compile(rf"{_N}\s*(?:minutes?|minutos?|minuten?|минут\w*|分钟?|分間)", re.IGNORECASE)
FPS_ASKED = re.compile(r"(\d{1,3})\s*(?:fps|frame(?:s)? per second|fotogrammi al secondo|images par seconde|"
                       r"cuadros por segundo|quadros por segundo|bilder pro sekunde|кадр\w* в секунду|帧每秒|フレーム毎秒)",
                       re.IGNORECASE)
HEIGHT_ASKED = re.compile(r"\b(240|360|480|540|576|720|1080|1440|2160|4320)p\b|\b([48])k\b|\bfull ?hd\b|"
                          r"\b(\d{3,4})\s*[x×]\s*(\d{3,4})\b", re.IGNORECASE)
SECONDS_KEY = re.compile(r"(?:^|[._])(?:seconds|secs|duration|duration_s|duration_seconds|length_s|length_seconds|"
                         r"length)$")
FRAMES_KEY = re.compile(r"(?:^|[._])(?:frames|length_frames|num_frames|frame_count)$")
FPS_KEY = re.compile(r"(?:^|[._])(?:fps|frame_rate|framerate)$")
HEIGHT_KEY = re.compile(r"(?:^|[._])(?:height|resolution)$")


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def asked_length(request: str) -> float | None:
    """The longest length the request names, in seconds (Italian / English words, the other languages' units)."""
    found = [value for value in (asked_seconds(request),) if value]
    found += [float(n.replace(",", ".")) for n in SECONDS_WORDS.findall(request)]
    found += [60 * float(n.replace(",", ".")) for n in MINUTES_WORDS.findall(request)]
    return max(found) if found else None


def asked_height(request: str) -> int | None:
    match = HEIGHT_ASKED.search(request)
    if not match:
        return None
    if match.group(1):
        return int(match.group(1))
    if match.group(2):
        return 2160 if match.group(2) == "4" else 4320
    if match.group(4):
        return int(match.group(4))
    return 1080


def leaves(arguments: Any, prefix: str = "", depth: int = 0) -> dict[str, Any]:
    """{"a.b": value} of an arguments object (3 levels; lists of objects by index)."""
    out: dict[str, Any] = {}
    if isinstance(arguments, dict) and depth < 4:
        for key, value in arguments.items():
            out.update(leaves(value, f"{prefix}.{key}" if prefix else str(key), depth + 1))
    elif isinstance(arguments, list) and depth < 4 and any(isinstance(item, (dict, list)) for item in arguments):
        for index, item in enumerate(arguments[:20]):
            out.update(leaves(item, f"{prefix}[{index}]", depth + 1))
    else:
        out[prefix] = arguments
    return out


def _height_of(value: Any) -> float | None:
    text = str(value or "")
    match = re.search(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", text) or re.search(r"(\d{3,4})p\b", text)
    if match:
        return float(match.group(match.lastindex))
    return _number(value)


def _schema_property(tool: Any, key: re.Pattern) -> tuple[str, Any] | None:
    properties = ((getattr(tool, "input_schema", None) or {}).get("properties") or {}) if tool is not None else {}
    for name, spec in properties.items():
        if key.search(name) and isinstance(spec, dict):
            return name, spec.get("default")
    return None


def _told(call: Call, tool: Any, asked: float, key: re.Pattern, unit: str, label: str,
          value_of: Callable[[Any], float | None] = _number, derived: dict[str, float] | None = None) -> Finding | None:
    """One call against an asked value: the value it was told, or the property it left out."""
    told = {path: value_of(value) for path, value in leaves(call.arguments).items() if key.search(path)}
    told = {path: value for path, value in {**told, **(derived or {})}.items() if value is not None}
    where = f"{call.name} call {call.number}"
    for path, value in told.items():
        if abs(value - asked) > max(0.6, 0.08 * asked):
            return Finding(label, f"asked {asked:g}{unit}; {where} was told {path}={value:g}")
        return None
    left = _schema_property(tool, key)
    if left is not None:
        name, default = left
        known = f" (its default {default})" if default is not None else ""
        return Finding(label, f"asked {asked:g}{unit}; {where} got no {name}: left out, the tool's default used{known}")
    return None


def asked_vs_told(turn: Turn, facts: list[dict], tool_lookup: Callable[[str], Any] | None) -> list[Finding]:
    request = turn.request
    found: list[Finding] = []
    seconds, height = asked_length(request), asked_height(request)
    fps_match = FPS_ASKED.search(request)
    fps = float(fps_match.group(1)) if fps_match else None
    for call in turn.calls:
        tool = tool_lookup(call.name) if tool_lookup is not None else None
        if seconds:
            values = leaves(call.arguments)
            frames = next((_number(v) for p, v in values.items() if FRAMES_KEY.search(p) and _number(v)), None)
            rate = next((_number(v) for p, v in values.items() if FPS_KEY.search(p) and _number(v)), None)
            derived = {"frames/fps": frames / rate} if frames and rate else None
            finding = _told(call, tool, seconds, SECONDS_KEY, " s", "length", derived=derived)
            found += [finding] if finding is not None else []
        if height:
            finding = _told(call, tool, float(height), HEIGHT_KEY, "p", "resolution", value_of=_height_of)
            found += [finding] if finding is not None else []
        if fps:
            finding = _told(call, tool, fps, FPS_KEY, " fps", "frame rate")
            found += [finding] if finding is not None else []
    if seconds:
        for fact in facts:
            measured = fact.get("seconds")
            if measured and abs(measured - seconds) > max(0.6, 0.08 * seconds):
                found.append(Finding("length", f"asked {seconds:g} s; {fact['name']} lasts {measured:.1f} s"))
            elif measured:                            # the tool corrected a value it was told: say so
                found = [f if f.kind != "length" else Finding("length", f"{f.text} (the file lasts {measured:.1f} s: "
                                                                        "corrected later)") for f in found]
    return found


# ---------------------------------------------------------------- refusals

def first_line(text: str, limit: int = LINE_CHARS) -> str:
    for line in str(text or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= limit else line[:limit - 1] + "…"
    return ""


def _short(value: Any) -> str:
    text = "(none)" if value is None else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 40 else text[:39] + "…"


def arg_changes(before: dict, after: dict, limit: int = 5) -> str:
    old, new = leaves(before), leaves(after)
    changes = [f"{key}: {_short(old.get(key))} -> {_short(new.get(key))}"
               for key in dict.fromkeys([*old, *new]) if old.get(key) != new.get(key)]
    more = f" (+{len(changes) - limit} more)" if len(changes) > limit else ""
    return ("; ".join(changes[:limit]) + more) if changes else "the same arguments"


def refusals(turn: Turn) -> list[Finding]:
    found: list[Finding] = []
    for position, call in enumerate(turn.calls):
        where = f"{call.name} call {call.number}"
        if call.denied:
            found.append(Finding("denied", f"{where}: the permission was refused"))
            continue
        if call.ok is not False:
            continue
        reason = first_line(call.output) or "no message"
        later = next((c for c in turn.calls[position + 1:] if c.name == call.name and c.ok), None)
        if later is not None:
            found.append(Finding("refused, fixed on retry", f"{where} failed: \"{reason}\" -> call {later.number} "
                                                            f"succeeded with {arg_changes(call.arguments, later.arguments)}"))
        else:
            found.append(Finding("failed, not fixed", f"{where}: \"{reason}\""))
    return found


# ---------------------------------------------------------------- degradations

MARKERS = (
    ("quality lowered", re.compile(r"quality\b[^.\n]{0,24}\blower|\blowered\b|\bcheaper\b|downscal|fewer samples|"
                                   r"smaller render|reduced (?:quality|resolution|samples)|\bon twos\b", re.IGNORECASE)),
    ("cut short", re.compile(r"\bshorter\b|time ran out|out of time|cut (?:short|to)|truncat", re.IGNORECASE)),
    ("not loaded / missing", re.compile(r"not loaded|not found|\bmissing\b|left out|not installed|not available|"
                                        r"unavailable|could not (?:load|find|download|open)|placeholder", re.IGNORECASE)),
    ("fallback", re.compile(r"fell back|falls? back|fallback|instead of|replaced (?:by|with)|substitut", re.IGNORECASE)),
    ("refused", re.compile(r"\brefused\b|not rendered|\bNOT made\b|\bblocked\b|not confirmed", re.IGNORECASE)),
    ("not looked at", re.compile(r"not looked at|no look\b|not seen by", re.IGNORECASE)),
)
SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")


def _sentences(text: str) -> list[str]:
    return [part.strip(" -•*") for part in SENTENCE.split(str(text or "")) if part.strip(" -•*")]


def degradations(turn: Turn, log: list[str]) -> list[Finding]:
    sources = [(f"{c.name} call {c.number} result", c.output, c.ok is False) for c in turn.calls]
    sources += [("note to the model", note, False) for note in turn.notes]
    found, seen = [], set()
    for source, text, failed in sources:
        for sentence in _sentences(text)[:200]:
            for kind, pattern in MARKERS:
                if (failed and kind == "refused") or not pattern.search(sentence) or sentence in seen:
                    continue
                seen.add(sentence)
                found.append(Finding(kind, f"{source}: \"{_cut(sentence)}\""))
                break
    for line in log:                                  # a log line is one record: marked, else an error is an error
        kind = next((kind for kind, pattern in MARKERS if pattern.search(line)), None)
        if kind is None and re.match(r"^\S+ (?:ERROR|CRITICAL) ", line):
            kind = "error"
        if kind is not None and line not in seen:
            seen.add(line)
            found.append(Finding(kind, f"log: \"{_cut(line)}\""))
    return found


def _cut(text: str) -> str:
    return text if len(text) <= LINE_CHARS else text[:LINE_CHARS - 1] + "…"


# ---------------------------------------------------------------- other checks

LOOP_PROBLEMS = frozenset({"truncated_tool_calls", "context_almost_full", "tool_call_unrecovered", "model_stalled",
                           "backend_interrupted", "compaction_failed", "harness_announced", "edit_claim", "agent_claim",
                           "repetition", "impasse_stop", "same_failure"})
RECEIPT = re.compile(r"receipt|effect", re.IGNORECASE)
BAD_ENDS = frozenset({"step_limit", "user_stop", "stuck", "strategy_stop", "error", "crash", "interrupted"})


def checks(turn: Turn) -> list[Finding]:
    found: list[Finding] = []
    for event in turn.events:
        kind, text = event["kind"], first_line(event["text"])
        if kind == "visual_check":
            score = (event.get("data") or {}).get("score")
            low = isinstance(score, (int, float)) and score < 4
            state = "a problem" if event.get("problem") or low or "disagree" in text else "passed"
            found.append(Finding("visual check", f"{text} ({state})"))
        elif RECEIPT.search(kind):
            found.append(Finding("receipt", f"{kind}: {text}"))
        elif kind == "error":
            found.append(Finding("error", text))
        elif kind in LOOP_PROBLEMS:
            found.append(Finding("loop", f"{kind}: {text}"))
    for number, call in enumerate(turn.model_calls, 1):
        if call.get("done_reason") == "length":
            found.append(Finding("model", f"model call {number} was cut at its output limit"))
        prompt, window = call.get("prompt_tokens") or 0, call.get("num_ctx") or 0
        if window and prompt >= 0.95 * window:
            found.append(Finding("model", f"model call {number}: prompt {prompt} of a {window}-token window (almost "
                                          "full: the start of the conversation may have been cut)"))
        if call.get("error"):
            found.append(Finding("model", f"model call {number} error: {first_line(call['error'])}"))
    if turn.status in BAD_ENDS:
        detail = f": {first_line(turn.stop_detail)}" if turn.stop_detail else ""
        found.append(Finding("turn end", f"the turn ended as {turn.status}{detail}"))
    elif not turn.answer and turn.status != FINISHED:
        found.append(Finding("turn end", "no answer was saved for this turn"))
    return found


def findings(turn: Turn, facts: list[dict], log: list[str],
             tool_lookup: Callable[[str], Any] | None = None) -> list[Finding]:
    """Every finding, each kind at most MAX_PER_KIND times, MAX_FINDINGS in all."""
    kept: list[Finding] = []
    counts: dict[str, int] = {}
    for finding in [*asked_vs_told(turn, facts, tool_lookup), *refusals(turn), *degradations(turn, log), *checks(turn)]:
        if counts.get(finding.kind, 0) >= MAX_PER_KIND or finding in kept:
            continue
        counts[finding.kind] = counts.get(finding.kind, 0) + 1
        kept.append(finding)
    return kept[:MAX_FINDINGS]
