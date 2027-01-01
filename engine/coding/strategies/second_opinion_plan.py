"""
Pure parts of the second opinion (agent.second_opinion, second_opinion.py): the time budget, the code shown, the
prompt, the answer and the notes. No I/O here.

Budget (the arithmetic of step_output_cap.py / candidate_fixes_plan.py, for ONE call of another model):

    slice   = min(seconds left x agent.second_opinion_time_share, agent.second_opinion_max_s)
              (no deadline: agent.second_opinion_max_s)
    fixed   = load (0 when the model is loaded; its measured load time, else LOAD_S_PER_GB x its size)
              + prompt tokens / its reading speed + SAFETY_S
              + with placement "gpu" the chat model's reload and the re-read of the chat prompt (its cache is lost)
    tokens  = min(agent.second_opinion_tokens, (slice - fixed) x its writing speed)

tokens < MIN_ANSWER_TOKENS = no call at all: the turn goes on exactly as without the setting. The slice is also the
call's hard wall time: an answer still running at its end is cut and the turn goes on (a DIAGNOSIS line already
written is kept). The speeds are the second model's own on this machine and placement (the speed store, identity
"<model>~cpu" for the CPU placement), else the conservative DEFAULT_* below until its first call measured them.
A prompt that does not fit is built again once with half the code, failure and diff (SLIM): a shorter question is
better than none.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

MODE_OFF = "off"
PLACEMENT_CPU, PLACEMENT_GPU = "cpu", "gpu"
DEFAULT_PER_TURN = 1               # agent.second_opinion_per_turn
DEFAULT_SHARE = 0.6                # agent.second_opinion_time_share: of the seconds left (step_output_cap's share)
DEFAULT_MAX_S = 180.0              # agent.second_opinion_max_s
DEFAULT_TOKENS = 600               # agent.second_opinion_tokens: the answer at most
MIN_ANSWER_TOKENS = 150            # below this nothing is asked (a diagnosis and one small block)
SAFETY_S = 3.0                     # the request, the stream, the parsing
LOAD_S_PER_GB = 1.2                # an unmeasured load (weights from the page cache or an NVMe disk)
# Unmeasured speeds: low on purpose (a 30-35B MoE with 3B active, IQ4/Q4, a laptop CPU and DDR4: about 60-150 tokens/s
# reading, 8-15 writing; split across an 8 GB GPU and the CPU: 300-600 reading, 15-25 writing). The first call measures.
DEFAULT_SPEEDS = {PLACEMENT_CPU: (60.0, 8.0), PLACEMENT_GPU: (300.0, 15.0)}     # (reading, writing) tokens/s
DEFAULT_CHAT_PREFILL_TPS = 800.0
SECOND_NUM_CTX = 8192              # one context for every call: the loaded model is never reloaded for a resize

# What the prompt shows (characters), full and SLIM
FULL = {"request": 1000, "failure": 1400, "code": 4500, "diff": 1400, "thoughts": 700}
SLIM = {"request": 600, "failure": 800, "code": 2200, "diff": 700, "thoughts": 350}
WHOLE_FILE_CHARS = 2500            # a file this short is shown whole
SPAN_MARGIN = 12                   # lines around a localized range, a traceback line or a changed hunk
MAX_SPANS = 6

PROMPT = """You give a second opinion on ONE stuck step of a coding task. A smaller model has been working on it and \
is stuck: {reason}. Do not redo the task. Find the cause of the failure below and, if you can, the smallest edit \
that fixes it.

TASK (the user's request):
{request}

FAILING NOW ({target}):
{failure}

WHAT THE SMALLER MODEL THOUGHT AND TRIED:
{thoughts}

ITS CHANGES SO FAR (diff):
{diff}

CODE (current; copy SEARCH text exactly from here, a few whole lines):
{code}

Answer in this format and nothing else:
DIAGNOSIS: <the cause in one or two sentences: the file, the function and what is wrong>
CONFIDENCE: high | medium | low
then, only when you are sure of the fix, SEARCH/REPLACE blocks (never a test file):
path/of/the/file.ext
<<<<<<< SEARCH
lines to replace
=======
new lines
>>>>>>> REPLACE"""

DIAGNOSIS_LINE = re.compile(r"^\W*(?:DIAGNOSIS|DIAGNOSI|CAUSE)\W*:?\s*(.+)$", re.IGNORECASE | re.MULTILINE)
CONFIDENCE_LINE = re.compile(r"^\W*CONFIDENCE\W*:?\s*\**\s*(high|medium|low)\b", re.IGNORECASE | re.MULTILINE)
TRACE_LINE = re.compile(r'(?:File "([^"]+)", line (\d+))|(?:^|\s)([\w./-]+\.(?:py|js|mjs|cjs|ts|go)):(\d+)', re.MULTILINE)
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
DIAGNOSIS_CHARS = 400

HEAD = "[Second opinion: {model}, a larger local model, was asked because {reason}]\nDiagnosis: {diagnosis}{confidence}\n"
SUGGESTED = ("{head}{edit}Weigh it against the evidence you have: if it fits, act on it (edit, then run {target}); if "
             "it does not, say in one line why and go on with your own plan.")
EDIT = "Its suggested edit (NOT applied):\n```diff\n{diff}\n```\n"
APPLIED = ("{head}Its edit was checked in an isolated copy: {target} passes there and the related tests still pass, so "
           "CarlEgid applied it with the edit above. Run {target} once in the project to confirm, then report the "
           "cause and the fix.")
REJECTED = ("{head}Its edit was checked in an isolated copy and did NOT pass ({state}); the project was not changed. Its "
            "diff, as evidence only:\n```diff\n{diff}\n```\nUse what is right in the diagnosis; find the fix yourself "
            "and run {target}.")
NOTE_DIFF_CHARS = 2000


# --------------------------------------------------------------------------- #
# Budget
# --------------------------------------------------------------------------- #

@dataclass
class Budget:
    left_s: float | None
    slice_s: float
    gen_tps: float
    prefill_tps: float
    load_s: float
    read_s: float
    rewarm_s: float
    tokens: int
    measured: bool                  # the speeds come from the second model's own calls on this machine
    reason: str

    @property
    def fits(self) -> bool:
        return self.tokens >= MIN_ANSWER_TOKENS

    def as_dict(self) -> dict:
        return {"left_s": None if self.left_s is None else round(self.left_s, 1), "slice_s": round(self.slice_s, 1),
                "gen_tps": round(self.gen_tps, 1), "prefill_tps": round(self.prefill_tps, 1),
                "load_s": round(self.load_s, 1), "read_s": round(self.read_s, 1), "rewarm_s": round(self.rewarm_s, 1),
                "tokens": self.tokens, "measured": self.measured, "reason": self.reason}


def plan_budget(*, left_s: float | None, prompt_tokens: int, placement: str = PLACEMENT_CPU,
                gen_tps: float | None = None, prefill_tps: float | None = None, load_s: float | None = None,
                loaded: bool = False, size_gb: float = 0.0, chat_rewarm_tokens: int = 0,
                chat_prefill_tps: float | None = None, chat_load_s: float = 0.0, share: float = DEFAULT_SHARE,
                max_s: float = DEFAULT_MAX_S, max_tokens: int = DEFAULT_TOKENS) -> Budget:
    """Whether the second opinion fits the time left, and the tokens its answer may write (module docstring)."""
    share = min(max(float(share or 0), 0.0), 0.9)
    cap = max(0.0, float(max_s or 0))
    slice_s = min(cap, max(0.0, left_s) * share) if left_s is not None else cap
    default_read, default_write = DEFAULT_SPEEDS.get(placement, DEFAULT_SPEEDS[PLACEMENT_CPU])
    measured = bool(gen_tps and gen_tps > 0 and prefill_tps and prefill_tps > 0)
    reading = float(prefill_tps) if prefill_tps and prefill_tps > 0 else default_read
    writing = float(gen_tps) if gen_tps and gen_tps > 0 else default_write
    load = 0.0 if loaded else (float(load_s) if load_s is not None and load_s >= 0 else LOAD_S_PER_GB * max(0.0, size_gb))
    read = max(0, prompt_tokens) / reading
    rewarm = 0.0
    if placement == PLACEMENT_GPU:                   # the chat's model is swapped out: reloaded, its prompt read again
        rewarm = max(0.0, chat_load_s) + max(0, chat_rewarm_tokens) / (chat_prefill_tps or DEFAULT_CHAT_PREFILL_TPS)
    room = slice_s - load - read - rewarm - SAFETY_S
    tokens = max(0, min(int(max_tokens or DEFAULT_TOKENS), math.floor(room * writing))) if room > 0 else 0
    if tokens >= MIN_ANSWER_TOKENS:
        reason = f"fits {slice_s:.0f} s: {tokens} tokens to answer"
    else:
        reason = (f"does not fit {slice_s:.0f} s (load {load:.0f} s + reading {read:.0f} s"
                  f"{f' + chat reload {rewarm:.0f} s' if rewarm else ''}, {MIN_ANSWER_TOKENS} tokens at "
                  f"{writing:.0f}/s): the turn as before")
    return Budget(left_s, slice_s, writing, reading, load, read, rewarm, tokens if tokens >= MIN_ANSWER_TOKENS else 0,
                  measured, reason)


# --------------------------------------------------------------------------- #
# What the larger model reads
# --------------------------------------------------------------------------- #

def cut_tail(text: str, limit: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else "[...]\n" + text[-limit:].split("\n", 1)[-1]


def cut_head(text: str, limit: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[:limit].rsplit("\n", 1)[0] + "\n[...]"


def spans_of(path: str, ranges: list[tuple[int, int]], failure: str, diff: str) -> list[tuple[int, int]]:
    """Line spans of one file worth showing: the localized ranges, the failure's lines in it, the changed hunks."""
    found = [(max(1, a - SPAN_MARGIN), b + SPAN_MARGIN) for a, b in ranges]
    for match in TRACE_LINE.finditer(failure or ""):
        name, line = (match.group(1), match.group(2)) if match.group(1) else (match.group(3), match.group(4))
        if name and (name == path or name.endswith("/" + path) or path.endswith("/" + name.lstrip("./"))):
            number = int(line)
            found.append((max(1, number - SPAN_MARGIN), number + SPAN_MARGIN))
    section = ""
    for part in re.split(r"(?m)^(?=--- )", diff or ""):
        if re.search(rf"^\+\+\+ (?:b/)?{re.escape(path)}\s*$", part, re.MULTILINE):
            section += part
    for match in HUNK.finditer(section):
        start, length = int(match.group(1)), int(match.group(2) or 1)
        found.append((max(1, start - 4), start + length + 4))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(found):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged[:MAX_SPANS]


def code_view(contents: dict[str, str], ranges: dict[str, list[tuple[int, int]]], failure: str, diff: str,
              limit: int) -> str:
    """The localized functions as text: short files whole, the others by their spans; at most `limit` characters."""
    blocks: list[str] = []
    used = 0
    for path, text in contents.items():
        if len(text) <= WHOLE_FILE_CHARS:
            shown = text.rstrip("\n")
        else:
            lines = text.splitlines()
            spans = spans_of(path, ranges.get(path, []), failure, diff) or [(1, 2 * SPAN_MARGIN)]
            parts, previous = [], 0
            for start, end in spans:
                if previous and start > previous + 1 or (not previous and start > 1):
                    parts.append("...")
                parts += lines[start - 1:min(len(lines), end)]
                previous = min(len(lines), end)
            shown = "\n".join(parts)
        block = f"{path}\n```\n{shown}\n```"
        if used + len(block) > limit:
            room = limit - used - len(path) - 12
            if room < 400:
                break
            block = f"{path}\n```\n{cut_head(shown, room)}\n```"
        blocks.append(block)
        used += len(block) + 2
    return "\n\n".join(blocks)


@dataclass
class Facts:
    """What the turn knows at the stuck step (read from the loop by second_opinion.facts_of)."""
    request: str
    reason: str
    target: str
    failure: str
    diff: str
    thoughts: list[str] = field(default_factory=list)          # hypotheses and failed attempts, one per line
    contents: dict[str, str] = field(default_factory=dict)     # the files the answer may change (path -> text)
    ranges: dict[str, list[tuple[int, int]]] = field(default_factory=dict)


def build_prompt(facts: Facts, slim: bool = False) -> str:
    caps = SLIM if slim else FULL
    thoughts = cut_head("\n".join(f"- {t}" for t in facts.thoughts), caps["thoughts"]) or "- nothing recorded"
    return PROMPT.format(reason=facts.reason, request=cut_head(facts.request, caps["request"]),
                         target=facts.target or "the failing run",
                         failure=cut_tail(facts.failure, caps["failure"]) or "(not recorded)",
                         thoughts=thoughts, diff=cut_tail(facts.diff, caps["diff"]) or "(no change yet)",
                         code=code_view(facts.contents, facts.ranges, facts.failure, facts.diff, caps["code"])
                         or "(no file localized)")


# --------------------------------------------------------------------------- #
# The answer and the notes
# --------------------------------------------------------------------------- #

@dataclass
class Answer:
    text: str = ""
    diagnosis: str = ""
    confidence: str = ""
    complete: bool = True           # False: cut by the time slice (a diagnosis line already written is kept)
    error: str = ""                 # why the call ended early (the slice, a refusal of the backend)


def parse_answer(text: str, complete: bool = True) -> Answer:
    """The DIAGNOSIS and CONFIDENCE lines (a cut answer keeps a diagnosis line only once it ended)."""
    text = text or ""
    usable = text if complete else text[:text.rfind("\n") + 1]
    match = DIAGNOSIS_LINE.search(usable)
    diagnosis = " ".join(match.group(1).split())[:DIAGNOSIS_CHARS] if match else ""
    level = CONFIDENCE_LINE.search(usable)
    return Answer(text, diagnosis, level.group(1).lower() if level else "", complete)


def _head(model: str, reason: str, answer: Answer) -> str:
    return HEAD.format(model=model, reason=reason, diagnosis=answer.diagnosis,
                       confidence=f" (confidence: {answer.confidence})" if answer.confidence else "")


def _diff(text: str) -> str:
    return text if len(text) <= NOTE_DIFF_CHARS else text[:NOTE_DIFF_CHARS] + "\n... (diff truncated)"


def suggested_note(model: str, reason: str, answer: Answer, target: str, diff: str = "") -> str:
    return SUGGESTED.format(head=_head(model, reason, answer), edit=EDIT.format(diff=_diff(diff)) if diff else "",
                            target=target or "the failing test")


def applied_note(model: str, reason: str, answer: Answer, target: str) -> str:
    return APPLIED.format(head=_head(model, reason, answer), target=target)


def rejected_note(model: str, reason: str, answer: Answer, target: str, state: str, diff: str) -> str:
    return REJECTED.format(head=_head(model, reason, answer), target=target, state=state, diff=_diff(diff))


__all__ = ["Answer", "Budget", "DEFAULT_MAX_S", "DEFAULT_PER_TURN", "DEFAULT_SHARE", "DEFAULT_TOKENS", "Facts",
           "MIN_ANSWER_TOKENS", "MODE_OFF", "PLACEMENT_CPU", "PLACEMENT_GPU", "SECOND_NUM_CTX", "applied_note",
           "build_prompt", "code_view", "parse_answer", "plan_budget", "rejected_note", "spans_of", "suggested_note"]
